import asyncio

from mcp.client.session import ClientSession
from mcp.client.stdio import stdio_client

from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, SpatialGraph
from uep.project import UEPProject, sha256_file
from uep.synthetic import create_synthetic_video
from test_mcp_server import _server_parameters


def test_mcp_plan_review_and_render_selected_shot(tmp_path):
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
        source_asset_hash=sha256_file(source),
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
                follow_id = next(
                    candidate["plan"]["shot_id"]
                    for candidate in planned.structuredContent["candidates"]
                    if candidate["plan"]["camera_action"] == "Follow"
                )
                reviewed = await session.call_tool(
                    "review_shot_plans",
                    {"project_path": str(project.path), "decisions": {follow_id: "SELECTED"}},
                )
                assert reviewed.structuredContent["selected_shot_ids"] == [follow_id]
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

    asyncio.run(run())
