import os
import time
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP

from agent360.jobs import OutputTarget, ResourceBudget
from agent360.runtime import create_job_service
from uep.ingest import discover_media

mcp = FastMCP("360 Editing Agent")
_service = None


def _service_instance():
    global _service
    if _service is None:
        root = Path(os.environ.get("AGENT360_RUNTIME_DIR", ".agent-runtime"))
        _service = create_job_service(root)
    return _service


@mcp.tool()
def inspect_media(source_directory: str) -> list[dict]:
    return [
        asset.model_dump(mode="json", by_alias=True)
        for asset in discover_media(Path(source_directory))
    ]


@mcp.tool()
def submit_edit_job(
    source_directory: str,
    task: str,
    preferences: Optional[dict] = None,
    output: Optional[dict] = None,
    budget: Optional[dict] = None,
) -> dict[str, object]:
    job = _service_instance().submit(
        source_directory,
        task,
        preferences,
        OutputTarget(**output) if output else None,
        ResourceBudget(**budget) if budget else None,
    )
    return {"job_id": job.job_id, "status": job.status}


@mcp.tool()
def submit_discovery_job(
    source_directory: str,
    task: str,
    preferences: Optional[dict] = None,
    budget: Optional[dict] = None,
) -> dict[str, object]:
    job = _service_instance().submit(
        source_directory,
        task,
        preferences,
        budget=ResourceBudget(**budget) if budget else None,
        mode="discovery",
    )
    return {"job_id": job.job_id, "status": job.status, "mode": job.mode}


@mcp.tool()
def get_job(job_id: str, task_result: bool = False) -> dict[str, object]:
    job = _service_instance().get_job(job_id)
    return job.task_result() if task_result else job.model_dump(mode="json", by_alias=True)


@mcp.tool()
def check_job_recovery(job_id: str) -> dict[str, object]:
    """Read-only check of an interrupted job: resume, repair, wait or blocked."""
    return _service_instance().recovery_check(job_id)


@mcp.tool()
def recover_job(job_id: str, action: str = "auto") -> dict[str, object]:
    """Resume, mark repair-ready or block an interrupted job after a recovery check."""
    return _service_instance().recover_job(job_id, action)


@mcp.tool()
def cancel_job(job_id: str) -> dict[str, object]:
    return _service_instance().cancel_job(job_id).model_dump(mode="json", by_alias=True)


@mcp.tool()
def get_artifact(job_id: str, artifact_id: str) -> dict[str, object]:
    return _service_instance().get_artifact(job_id, artifact_id).model_dump(mode="json", by_alias=True)


@mcp.tool()
def review_candidates(job_id: str, decisions: dict) -> dict[str, object]:
    return _service_instance().review_candidates(job_id, decisions)


@mcp.tool()
def repair_shots(job_id: str, shot_ids: Optional[list[str]] = None) -> dict[str, object]:
    """Re-render failed shots from the current checkpoint or force selected IDs in a new version."""
    return _service_instance().repair_shots(job_id, shot_ids)


@mcp.tool()
def learn_camera_preference(job_ids: list[str], owner: str) -> dict[str, object]:
    return _service_instance().learn_camera_preference(job_ids, owner)


@mcp.tool()
def plan_shots(project_path: str, graph_document_id: str, target_subject: str, aspect_ratio: str = "16:9") -> dict[str, object]:
    from agent360.spatial.workflows import plan_shots_for_project
    from uep.project import UEPProject

    return plan_shots_for_project(UEPProject.open(Path(project_path)), graph_document_id, target_subject, aspect_ratio)


@mcp.tool()
def review_shot_plans(project_path: str, decisions: dict, modifications: Optional[dict] = None) -> dict[str, object]:
    from agent360.spatial.workflows import review_project_shot_plans
    from uep.project import UEPProject

    return review_project_shot_plans(UEPProject.open(Path(project_path)), decisions, modifications)


@mcp.tool()
def render_selected_shots(project_path: str, output_directory: str) -> dict[str, object]:
    from agent360.spatial.workflows import render_selected_project_shots
    from uep.project import UEPProject

    return render_selected_project_shots(UEPProject.open(Path(project_path)), Path(output_directory))


@mcp.tool()
def readback_project(project_path: str, target: str, input_path: str, apply: bool = False) -> dict[str, object]:
    from uep.project import UEPProject
    from uep.roundtrip import readback_timeline

    return readback_timeline(UEPProject.open(Path(project_path)), target, Path(input_path), apply=apply)


@mcp.tool()
def reframe_shot(project_path: str, shot_id: str, camera: dict) -> dict[str, object]:
    from uep.project import UEPProject
    from uep.roundtrip import reframe_project_shot
    from uep.spatial import VirtualCamera

    return reframe_project_shot(
        UEPProject.open(Path(project_path)),
        shot_id,
        VirtualCamera.model_validate(camera),
    )


def instrument_tool_calls(server, telemetry) -> None:
    """Wrap the tool manager so every ``tools/call`` is one attempt.

    FastMCP registers ``FastMCP.call_tool`` as the handler during construction,
    so replacing that instance attribute afterwards does not reach the handler.
    The tool manager is the method the registered handler actually calls.
    """
    manager = getattr(server, "_tool_manager", None)
    if manager is None:
        return
    original = manager.call_tool

    async def instrumented(name, arguments, context=None, convert_result=False):
        started = time.monotonic()
        attempt_id = telemetry.new_attempt_id()
        telemetry.emit("capability.invoked", status="pending",
                       product_event="mcp.tool.started", attempt_id=attempt_id,
                       details={"phase": "tool", "intent": str(name)})
        try:
            result = await original(name, arguments, context=context,
                                    convert_result=convert_result)
        except Exception as error:
            telemetry.emit("capability.failed", status="failed",
                           duration_ms=int((time.monotonic() - started) * 1000),
                           error_code=type(error).__name__,
                           product_event="mcp.tool.failed", attempt_id=attempt_id,
                           details={"phase": "tool", "intent": str(name)})
            raise
        telemetry.emit("capability.completed", status="completed",
                       duration_ms=int((time.monotonic() - started) * 1000),
                       product_event="mcp.tool.completed", attempt_id=attempt_id,
                       details={"phase": "tool", "intent": str(name)})
        return result

    manager.call_tool = instrumented


def run() -> None:
    try:
        from agent360 import telemetry as _telemetry
        _telemetry.set_entrypoint("mcp")
        _telemetry.emit("product.invoked", status="pending",
                        product_event="mcp.server.started",
                        details={"phase": "startup"})
        instrument_tool_calls(mcp, _telemetry)
    except Exception:
        pass
    mcp.run(transport="stdio")


if __name__ == "__main__":
    run()
