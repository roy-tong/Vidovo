import asyncio
import json
import os
import sys
from fractions import Fraction
from pathlib import Path

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from agent360.jobs import ArtifactRef
from agent360.runtime import JobService
from uep.delivery import export_project
from uep.editing import build_shot_plan, render_shot
from uep.project_delivery import create_project_from_shots
from uep.spatial import VirtualCamera, VirtualCameraKeyframe
from uep.synthetic import create_synthetic_video


pytestmark = pytest.mark.skipif(
    not Path("samples/camera_raw").is_dir(),
    reason="local camera sample is required for the stdio MCP integration test",
)


def _server_parameters(runtime: Path) -> StdioServerParameters:
    env = os.environ.copy()
    env["AGENT360_RUNTIME_DIR"] = str(runtime)
    return StdioServerParameters(
        command=sys.executable,
        args=["-c", "from agent360.mcp_server import run; run()"],
        env=env,
    )


def test_mcp_inspect_media_over_stdio(tmp_path):
    async def run():
        async with stdio_client(_server_parameters(tmp_path / "runtime")) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(
                    "inspect_media",
                    {"source_directory": "samples/camera_raw"},
                )
                assert result.isError is False
                assert result.structuredContent
                assets = result.structuredContent["result"]
                assert {asset["brand"] for asset in assets} == {"dji", "insta360"}

    asyncio.run(run())


def test_mcp_job_tools_over_stdio(tmp_path):
    runtime = tmp_path / "runtime"

    def executor(job, workspace, cancelled, report):
        pool = workspace / "candidate_pool.json"
        pool.write_text(json.dumps({
            "schema": "uep.candidate-pool/1",
            "candidates": [{"candidate_id": "candidate_0001", "status": "UNVERIFIED"}],
            "selected_highlights": [],
        }))
        reel = workspace / "highlight_reel.mp4"
        reel.write_bytes(b"protocol-fixture")
        return {
            "status": "DELIVERED",
            "artifacts": [
                ArtifactRef(artifact_id="dji_pool", kind="candidate_pool", uri=str(pool), status="AVAILABLE"),
                ArtifactRef(artifact_id="highlight_reel", kind="mp4", uri=str(reel), status="AVAILABLE"),
            ],
        }

    service = JobService(runtime, executor)
    delivered = service.submit("/tmp/source", "prepare fixture", mode="discovery")
    service.close()

    async def run():
        async with stdio_client(_server_parameters(runtime)) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool("get_job", {"job_id": delivered.job_id})
                assert result.isError is False
                assert result.structuredContent["status"] == "DELIVERED"
                assert result.structuredContent["progress"] == 1

                artifact = await session.call_tool(
                    "get_artifact",
                    {"job_id": delivered.job_id, "artifact_id": "highlight_reel"},
                )
                assert artifact.isError is False
                assert artifact.structuredContent["status"] == "AVAILABLE"
                assert Path(artifact.structuredContent["uri"]).is_file()

                pool = await session.call_tool(
                    "get_artifact", {"job_id": delivered.job_id, "artifact_id": "dji_pool"}
                )
                assert pool.structuredContent["kind"] == "candidate_pool"
                reviewed = await session.call_tool(
                    "review_candidates",
                    {"job_id": delivered.job_id, "decisions": {"candidate_0001": "REJECTED"}},
                )
                assert reviewed.isError is False
                assert reviewed.structuredContent["candidates"][0]["status"] == "REJECTED"
                assert reviewed.structuredContent["render_status"] == "NOT_REQUESTED"

                submitted = await session.call_tool(
                    "submit_edit_job",
                    {
                        "source_directory": "samples/camera_raw",
                        "task": "cancel test",
                        "preferences": {"camera_style": "cinematic"},
                        "output": {"format": "mp4", "target_duration_seconds": 180},
                    },
                )
                assert submitted.isError is False
                assert submitted.structuredContent
                cancelled_id = submitted.structuredContent["job_id"]
                cancelled = await session.call_tool("cancel_job", {"job_id": cancelled_id})
                assert cancelled.isError is False
                assert cancelled.structuredContent["cancel_requested"] is True
                final = await session.call_tool("get_job", {"job_id": cancelled_id})
                assert final.structuredContent["status"] == "CANCELLED"

                discovery = await session.call_tool(
                    "submit_discovery_job",
                    {"source_directory": "samples/camera_raw", "task": "discover only"},
                )
                assert discovery.isError is False
                discovery_id = discovery.structuredContent["job_id"]
                discovery_job = await session.call_tool("get_job", {"job_id": discovery_id})
                assert discovery_job.structuredContent["mode"] == "discovery"
                await session.call_tool("cancel_job", {"job_id": discovery_id})

    asyncio.run(run())


def test_mcp_project_readback_and_reframe_over_stdio(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    camera = VirtualCamera(
        camera_id="vcam_mcp",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5)],
    )
    plan = build_shot_plan(
        {"candidate_id": "candidate_001", "asset_id": "asset_001", "source_range_ns": [0, 400_000_000]},
        camera,
        Fraction(25),
        output_width=128,
        output_height=64,
    )
    shot = render_shot(source, camera, plan, tmp_path / "clip.mp4")
    project = create_project_from_shots(tmp_path / "project.uep", [shot], "MCP Project")
    exported = tmp_path / "timeline.xml"
    export_project(project, "premiere", exported)

    async def run():
        async with stdio_client(_server_parameters(tmp_path / "runtime")) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                readback = await session.call_tool(
                    "readback_project",
                    {
                        "project_path": str(project.path),
                        "target": "premiere",
                        "input_path": str(exported),
                        "apply": True,
                    },
                )
                assert readback.isError is False
                assert readback.structuredContent["status"] == "PASS"
                reframed = await session.call_tool(
                    "reframe_shot",
                    {
                        "project_path": str(project.path),
                        "shot_id": shot["shot_id"],
                        "camera": camera.model_dump(mode="json", by_alias=True),
                    },
                )
                assert reframed.isError is False
                assert reframed.structuredContent["shot_id"] == shot["shot_id"]
                assert Path(reframed.structuredContent["output"]).is_file()

    asyncio.run(run())


def test_mcp_edit_review_returns_rendered_delivery(monkeypatch):
    import agent360.mcp_server as server

    expected = {
        "status": "DELIVERED",
        "render_status": "DELIVERED",
        "project_version": 2,
        "selected_candidate_ids": ["candidate_b"],
        "shots": [{"candidate_id": "candidate_b", "render_status": "RENDERED"}],
        "artifacts": [{"artifact_id": "highlight_reel", "kind": "mp4"}],
    }

    class Service:
        def review_candidates(self, job_id, decisions):
            assert job_id == "job_edit"
            assert decisions == {"candidate_b": "SELECTED"}
            return expected

    monkeypatch.setattr(server, "_service_instance", lambda: Service())

    assert server.review_candidates("job_edit", {"candidate_b": "SELECTED"}) == expected
