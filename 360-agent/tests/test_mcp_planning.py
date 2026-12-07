import asyncio
import json
from pathlib import Path

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import stdio_client

from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, SpatialGraph
from agent360.spatial.planning import ShotCandidatePlan, compile_camera_trajectory
from agent360.spatial.render import build_render_recipe_for_plan
from uep.media import EquirectangularSphericalStream
from uep.project import UEPProject, sha256_file
from uep.synthetic import create_synthetic_video
from test_mcp_server import _server_parameters


@pytest.mark.parametrize("derivative_media", [False, True], ids=["original-media", "derivative-media"])
def test_mcp_plan_review_and_render_selected_shot(tmp_path, derivative_media):
    original_source = tmp_path / "original.osv"
    original_source.write_bytes(b"original OSV fixture")
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    observations = [
        Observation(
            observation_id=f"obs_{index}",
            media_time_ns=index * 400_000_000,
            direction_xyz=[0, 0, 1],
            observation_type="DETECTION",
            status="OBSERVED",
            provenance={"source": "fixture", "analysis_recipe_version": "v1"},
        )
        for index in range(2)
    ]
    graph = SpatialGraph(
        graph_id="graph_001",
        graph_revision=1,
        asset_id="asset_001",
        source_asset_hash=sha256_file(original_source if derivative_media else source),
        source_uri=source.as_uri(),
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
        objects=[ObjectNode(object_id="person_001", tracks=[ObjectTrack(track_id="track_001", observations=observations)])],
    )
    project = UEPProject.create(tmp_path / "planning.uep", "Planning")
    project.save_extension("org.ovolab.vidovo", "spatial_graph_r1", graph.model_dump(mode="json", by_alias=True))

    async def run():
        async with stdio_client(_server_parameters(tmp_path / "runtime")) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                planned = await session.call_tool(
                    "plan_shots",
                    {
                        "project_path": str(project.path),
                        "graph_document_id": "spatial_graph_r1",
                        "target_subject": "person_001",
                        "aspect_ratio": "16:9",
                    },
                )
                assert planned.isError is False
                assert len(planned.structuredContent["candidates"]) == 3
                assert Path(planned.structuredContent["review_path"]).is_file()
                follow_id = next(
                    candidate["plan"]["shot_id"]
                    for candidate in planned.structuredContent["candidates"]
                    if candidate["plan"]["camera_action"] == "Follow"
                )
                reviewed = await session.call_tool(
                    "review_shot_plans",
                    {
                        "project_path": str(project.path),
                        "decisions": {follow_id: "SELECTED"},
                        "modifications": {follow_id: {"aspect_ratio": "9:16"}},
                    },
                )
                assert reviewed.isError is False
                assert reviewed.structuredContent["selected_shot_ids"] == [follow_id]
                assert reviewed.structuredContent["review_path"] == str(project.path / "shot-plan-review.html")
                reviewed_candidates = reviewed.structuredContent["candidates"]
                follow = next(
                    candidate for candidate in reviewed_candidates
                    if candidate["plan"]["shot_id"] == follow_id
                )
                assert follow["plan"]["aspect_ratio"] == "9:16"
                assert follow["plan"]["plan_revision"] == 2
                assert all(
                    candidate["plan"]["plan_revision"] == 1
                    for candidate in reviewed_candidates
                    if candidate["plan"]["shot_id"] != follow_id
                )
                review_html = Path(reviewed.structuredContent["review_path"]).read_text(encoding="utf-8")
                follow_card = review_html.split(f"data-shot-id='{follow_id}'", 1)[1].split("</article>", 1)[0]
                assert "画幅：9:16" in follow_card
                assert "16:9" not in follow_card
                rendered = await session.call_tool(
                    "render_selected_shots",
                    {
                        "project_path": str(project.path),
                        "output_directory": str(tmp_path / "renders"),
                    },
                )
                assert rendered.isError is False
                assert rendered.structuredContent["status"] == "DELIVERED"
                assert len(rendered.structuredContent["shots"]) == 1
                assert rendered.structuredContent["shots"][0]["quality"]["status"] == "PASS"
                follow_plan = ShotCandidatePlan.model_validate(follow).plan
                camera = compile_camera_trajectory(follow_plan, graph)
                with EquirectangularSphericalStream(source) as stream:
                    expected_recipe = build_render_recipe_for_plan(
                        follow_plan,
                        camera,
                        source,
                        sha256_file(source),
                        stream.duration_ns,
                        stream.frame_rate,
                    )
                assert expected_recipe.asset_sha256 == sha256_file(source)
                output = Path(rendered.structuredContent["shots"][0]["output"])
                sidecar = json.loads(output.with_suffix(output.suffix + ".json").read_text(encoding="utf-8"))
                assert sidecar["render_recipe_sha256"] == expected_recipe.content_sha256()
                assert project.read_extension(
                    "org.ovolab.vidovo", "spatial_graph_r1"
                ) == graph.model_dump(mode="json", by_alias=True)

    asyncio.run(run())
