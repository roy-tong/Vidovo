import json
import os
import time
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP

from agent360.jobs import OutputTarget, ResourceBudget
from agent360.runtime import create_job_service, default_runtime_root
from uep.ingest import discover_media

mcp = FastMCP("vidovo")
_service = None

DEFAULT_MCP_PROFILE = "task"
MCP_PROFILE_ENV = "VIDOVO_MCP_PROFILE"
VALID_MCP_PROFILES = ("task", "agent", "full")

# Default task-level profile (<= 12 tools) covering the 6 canonical verbs
# (delegate / status / advance / review / adjust / stop) plus interop essentials.
TASK_PROFILE_TOOLS: tuple[str, ...] = (
    "inspect_media",
    "submit_edit_job",
    "get_job",
    "revise_task",
    "recover_job",
    "cancel_job",
    "discover_highlights",
    "review_highlights",
    "set_task_preferences",
    "record_user_confirmation",
    "convert_project",
    "validate_translation",
)


def resolve_mcp_profile(profile: Optional[str] = None) -> str:
    raw = os.environ.get(MCP_PROFILE_ENV, DEFAULT_MCP_PROFILE) if profile is None else profile
    normalized = str(raw or DEFAULT_MCP_PROFILE).strip().lower() or DEFAULT_MCP_PROFILE
    if normalized not in VALID_MCP_PROFILES:
        raise ValueError(
            f"invalid MCP profile {normalized!r}; expected one of {', '.join(VALID_MCP_PROFILES)}"
        )
    return normalized


def get_all_mcp_tools() -> list[str]:
    manager = getattr(mcp, "_tool_manager", None)
    tools = getattr(manager, "_tools", None)
    if isinstance(tools, dict):
        return list(tools.keys())
    return []


def get_active_mcp_tools(profile: Optional[str] = None) -> list[str]:
    from agent360.mcp_agent_native import AGENT_PROFILE_TOOLS

    active_profile = resolve_mcp_profile(profile)
    all_tools = get_all_mcp_tools()
    if active_profile == "full":
        return all_tools
    registered = set(all_tools)
    target = AGENT_PROFILE_TOOLS if active_profile == "agent" else TASK_PROFILE_TOOLS
    return [name for name in target if name in registered]


def _service_instance():
    global _service
    if _service is None:
        root = default_runtime_root()
        _service = create_job_service(root)
    return _service


@mcp.tool()
def inspect_media(source_directory: str) -> list[dict]:
    return [
        asset.model_dump(mode="json", by_alias=True)
        for asset in discover_media(Path(source_directory))
    ]


@mcp.tool()
def detect_media_projection(
    media_path: str,
    override_projection: Optional[str] = None,
    override_reason: str = "",
) -> dict[str, object]:
    """Detect authoritative ProjectionDescriptorV2 (L0-L4 evidence, conflict detection, optional override)."""
    from uep.projection import apply_projection_override, detect_projection

    desc = detect_projection(Path(media_path))
    if override_projection:
        desc = apply_projection_override(
            desc,
            override_projection.strip().upper(),  # type: ignore[arg-type]
            operator="mcp_user",
            reason=override_reason or "MCP projection override",
        )
    return desc.model_dump(mode="json", by_alias=True)


@mcp.tool()
def discover_planar_highlights(
    media_path: str,
    scene_profile: str = "default",
    aspect_ratio: str = "16:9",
    user_goal: str = "",
) -> dict[str, object]:
    """Run the independent six-layer Planar Highlight Engine (P1-P6) on a flat video."""
    from agent360.planar.engine import PlanarHighlightEngine
    from uep.projection import detect_projection

    path = Path(media_path)
    desc = detect_projection(path)
    doc = PlanarHighlightEngine().run_document(
        path,
        desc,
        scene_profile=scene_profile,
        aspect_ratio=aspect_ratio,
        user_goal=user_goal,
    )
    return doc.model_dump(mode="json", by_alias=True)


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


@mcp.tool()
def inspect_project(
    path: str,
    relink_search_roots: Optional[list[str]] = None,
) -> dict[str, object]:
    """Fingerprint and classify a project file or directory; optionally run multi-level media relink."""
    from agent360.project_interop import workflows

    if relink_search_roots is not None:
        return workflows.relink_media(path, search_roots=relink_search_roots)
    return workflows.inspect_project(path)


@mcp.tool()
def analyze_project(path: str, output: Optional[str] = None) -> dict[str, object]:
    """Parse a project into the canonical UEP project model."""
    from agent360.project_interop import workflows

    return workflows.analyze_project(path, output)


@mcp.tool()
def get_project_capabilities(application: Optional[str] = None) -> list[dict]:
    """Return the adapter and feature capability matrix."""
    from agent360.project_interop import workflows

    return workflows.get_project_capabilities(application)


@mcp.tool()
def convert_project(
    source: str,
    target: str,
    output_directory: str,
    options: Optional[dict] = None,
    plan_only: bool = False,
    authorization: Optional[dict] = None,
    adapter_options: Optional[dict] = None,
) -> dict[str, object]:
    """Translate a project into a target application project (or preview/resolve conflicts when plan_only=True)."""
    from agent360.project_interop import workflows

    if plan_only:
        opts = dict(options or {})
        return workflows.resolve_translation_conflicts(
            source,
            target,
            target_format=opts.get("target_format"),
            allow_approximate=bool(opts.get("allow_approximate", False)),
            allow_bake=bool(opts.get("allow_bake", False)),
            allow_drop=bool(opts.get("allow_drop", False)),
        )
    return workflows.convert_project(
        source,
        target,
        output_directory,
        options,
        authorization=authorization,
        adapter_options=adapter_options,
    )


@mcp.tool()
def validate_translation(
    source: str,
    target_path: str,
    application: Optional[str] = None,
    host_evidence_path: Optional[str] = None,
    visual_reference: Optional[str] = None,
    visual_candidate: Optional[str] = None,
    audio_reference: Optional[str] = None,
    audio_candidate: Optional[str] = None,
) -> dict[str, object]:
    """Validate a translated project against its source with explicit evidence."""
    from agent360.project_interop import workflows

    return workflows.validate_translation(
        source,
        target_path,
        application,
        host_evidence_path=host_evidence_path,
        visual_reference=visual_reference,
        visual_candidate=visual_candidate,
        audio_reference=audio_reference,
        audio_candidate=audio_candidate,
    )


@mcp.tool()
def readback_interop_project(
    source: str,
    target: str,
    input_path: str,
    apply: bool = False,
    ours_path: Optional[str] = None,
    merge_strategy: str = "manual",
    merge_output: Optional[str] = None,
) -> dict[str, object]:
    """Read back host edits as a structural diff, or run three-way merge when ours_path is supplied."""
    from agent360.project_interop import workflows

    if ours_path is not None:
        return workflows.merge_projects(
            source,
            ours_path,
            input_path,
            strategy=merge_strategy,
            output=merge_output,
        )
    return workflows.readback_project(source, target, input_path, apply)


@mcp.tool()
def diff_projects(
    source: str,
    target_path: str,
    mode: str = "canonical",
    ignore_volatile: bool = True,
) -> dict[str, object]:
    """Structural diff between two projects (or L1 REA file diff when mode='rea')."""
    from agent360.project_interop import workflows

    if mode == "rea":
        return workflows.rea_diff_files(source, target_path, ignore_volatile=ignore_volatile)
    return workflows.diff_projects(source, target_path)


@mcp.tool()
def get_translation_receipt(path: str) -> dict[str, object]:
    """Read a translation receipt from a package directory or JSON file."""
    from agent360.project_interop import workflows

    return workflows.get_translation_receipt(path)


@mcp.tool()
def submit_project_conversion(
    source: str,
    target: str,
    output_directory: str,
    options: Optional[dict] = None,
    wait: bool = False,
) -> dict[str, object]:
    """Submit a durable project conversion job into the unified JobService runtime."""
    from agent360.project_interop.runtime_bridge import interop_job_from_manifest
    from uep.interchange.pipeline import ConversionOptions

    payload = dict(options or {})
    payload.setdefault("target_application", target)
    validated = ConversionOptions.model_validate(payload)
    service = _service_instance()
    manifest = service.submit_interop(
        source,
        target,
        output_directory,
        validated.model_dump(mode="json", by_alias=True),
        wait=wait,
    )
    snap = service.store.snapshot(manifest.job_id)
    return interop_job_from_manifest(
        manifest, revision=int(snap["revision"]) if snap else 1
    ).model_dump(mode="json", by_alias=True)


@mcp.tool()
def get_project_conversion(job_id: str, task_result: bool = False) -> dict[str, object]:
    from agent360.project_interop.runtime_bridge import interop_job_from_manifest

    service = _service_instance()
    manifest = service.get_job(job_id)
    if task_result:
        return manifest.task_result()
    snap = service.store.snapshot(manifest.job_id)
    return interop_job_from_manifest(
        manifest, revision=int(snap["revision"]) if snap else 1
    ).model_dump(mode="json", by_alias=True)


@mcp.tool()
def cancel_project_conversion(job_id: str) -> dict[str, object]:
    from agent360.project_interop.runtime_bridge import interop_job_from_manifest

    service = _service_instance()
    manifest = service.cancel_job(job_id)
    snap = service.store.snapshot(manifest.job_id)
    return interop_job_from_manifest(
        manifest, revision=int(snap["revision"]) if snap else 1
    ).model_dump(mode="json", by_alias=True)


@mcp.tool()
def recover_project_conversion(job_id: str, action: str = "auto") -> dict[str, object]:
    from agent360.project_interop.runtime_bridge import interop_job_from_manifest

    service = _service_instance()
    service.recover_job(job_id, action)
    manifest = service.get_job(job_id)
    snap = service.store.snapshot(manifest.job_id)
    return interop_job_from_manifest(
        manifest, revision=int(snap["revision"]) if snap else 1
    ).model_dump(mode="json", by_alias=True)


@mcp.tool()
def list_project_conversions(limit: int = 100) -> list[dict]:
    from agent360.project_interop.runtime_bridge import interop_job_from_manifest

    service = _service_instance()
    out = []
    for manifest in service.list_jobs(mode="interop", limit=limit):
        snap = service.store.snapshot(manifest.job_id)
        out.append(
            interop_job_from_manifest(
                manifest, revision=int(snap["revision"]) if snap else 1
            ).model_dump(mode="json", by_alias=True)
        )
    return out


@mcp.tool()
def get_project_conversion_receipt(job_id: str) -> dict[str, object]:
    service = _service_instance()
    manifest = service.get_job(job_id)
    receipt_path = manifest.stage_refs.get("receipt_path")
    if not receipt_path:
        raise ValueError(f"job {job_id} has no receipt")
    return json.loads(Path(receipt_path).read_text(encoding="utf-8"))


@mcp.tool()
def discover_highlights(
    graph_path: str,
    signals_path: str,
    output: Optional[str] = None,
    scene: Optional[str] = None,
    goal_categories: Optional[list[str]] = None,
    edit_goal: str = "balanced",
    target_duration_seconds: Optional[int] = None,
    aspect_ratio: str = "16:9",
    include_document: bool = False,
) -> dict[str, object]:
    """Business-level discovery: same receipt contract as the CLI."""
    from agent360 import business_api

    return business_api.discover_highlights(
        Path(graph_path),
        Path(signals_path),
        output=Path(output) if output else None,
        scene_profile=scene,
        goal_categories=tuple(goal_categories or ()),
        edit_goal=edit_goal,
        target_duration_ns=(
            target_duration_seconds * 1_000_000_000
            if target_duration_seconds is not None
            else None
        ),
        aspect_ratio=aspect_ratio,
        include_document=include_document,
    )


@mcp.tool()
def review_highlights(
    document_path: str,
    decisions: dict,
    reasons: Optional[dict] = None,
    preferred_shots: Optional[dict] = None,
    reviewer: str = "unknown",
    note: str = "",
    output: Optional[str] = None,
) -> dict[str, object]:
    """Record selection decisions and a durable review sidecar."""
    from agent360 import business_api

    return business_api.review_highlights(
        Path(document_path),
        decisions,
        reasons=reasons,
        preferred_shots=preferred_shots,
        reviewer=reviewer,
        note=note,
        output=Path(output) if output else None,
    )


@mcp.tool()
def correct_highlights(
    document_path: str,
    corrections: list[dict],
    output: Optional[str] = None,
) -> dict[str, object]:
    """Apply event-boundary, viewpoint or selection corrections."""
    from agent360 import business_api

    return business_api.correct_highlights(
        Path(document_path),
        corrections,
        output=Path(output) if output else None,
    )


@mcp.tool()
def plan_highlight_viewpoints(
    document_path: str,
    event_id: Optional[str] = None,
) -> dict[str, object]:
    """Return ranked viewpoint candidates for planned events."""
    from agent360 import business_api

    return business_api.plan_viewpoints(Path(document_path), event_id=event_id)


@mcp.tool()
def direct_highlight_shot(
    document_path: str,
    highlight_id: str,
    scheme: Optional[str] = None,
) -> dict[str, object]:
    """Choose the best planned shot for one highlight, with alternatives."""
    from agent360 import business_api

    return business_api.direct_shot(Path(document_path), highlight_id, scheme=scheme)


@mcp.tool()
def build_highlight_sequence(
    document_path: str,
    edit_goal: Optional[str] = None,
    target_duration_seconds: Optional[int] = None,
    max_shots: Optional[int] = None,
    output: Optional[str] = None,
) -> dict[str, object]:
    """Re-plan the cut sequence from the current selections."""
    from agent360 import business_api

    return business_api.build_edit_sequence(
        Path(document_path),
        edit_goal=edit_goal,
        target_duration_seconds=target_duration_seconds,
        max_shots=max_shots,
        output=Path(output) if output else None,
    )


@mcp.tool()
def review_job_output(job_id: str) -> dict[str, object]:
    """Summarise job artifacts without claiming editorial acceptance."""
    from agent360 import business_api

    return business_api.review_output(job_id)


@mcp.tool()
def get_preferences() -> dict[str, object]:
    from agent360.preferences import load_preferences

    return load_preferences()


@mcp.tool()
def set_preferences(changes: dict, owner: str = "unknown") -> dict[str, object]:
    from agent360.preferences import update_long_term

    return update_long_term(changes, owner=owner)


@mcp.tool()
def set_task_preferences(task_id: str, overrides: dict, owner: str = "unknown") -> dict[str, object]:
    from agent360.preferences import set_task_overrides

    return set_task_overrides(task_id, overrides, owner=owner)


@mcp.tool()
def record_user_confirmation(
    task_id: str,
    action: str,
    approved: bool,
    owner: str = "unknown",
    note: str = "",
) -> dict[str, object]:
    from agent360.preferences import record_confirmation

    return record_confirmation(task_id, action, approved=approved, owner=owner, note=note)


from agent360.mcp_director_helpers import (
    impl_critique_film_quality,
    impl_list_editing_skills,
    impl_preview_director_variants,
    impl_record_freeview_trajectory,
    impl_revise_task,
    instrument_tool_calls,
)


@mcp.tool()
def revise_task(
    job_id: str,
    instruction: str,
    candidate_shots: Optional[list[dict]] = None,
    output_config: Optional[dict] = None,
    undo: bool = False,
    restore_version_id: Optional[str] = None,
    target_shot_id: Optional[str] = None,
    base_version_id: Optional[str] = None,
    dry_run: bool = False,
    spatial_evidence: Optional[dict] = None,
    lock: bool = False,
    unlock: bool = False,
    lock_owner: str = "user",
    lock_fields: Optional[list[str]] = None,
) -> dict[str, object]:
    """AG-001: Unified semantic natural-language revision, multi-turn version undo/restore & incremental diff."""
    return impl_revise_task(
        _service_instance(), job_id, instruction,
        candidate_shots=candidate_shots, output_config=output_config,
        undo=undo, restore_version_id=restore_version_id,
        target_shot_id=target_shot_id, base_version_id=base_version_id, dry_run=dry_run,
        spatial_evidence=spatial_evidence,
        lock=lock, unlock=unlock, lock_owner=lock_owner, lock_fields=lock_fields,
    )


@mcp.tool()
def preview_director_variants(job_id: Optional[str] = None, duration_seconds: int = 45) -> dict[str, object]:
    """Generate 5 distinct AI Director CreativeBrief variants (sports, travel, family, playful, record) for a job or pool."""
    return impl_preview_director_variants(_service_instance(), default_runtime_root(), job_id, duration_seconds)


@mcp.tool()
def list_editing_skills(category: str = '', context_tags: str = '') -> dict[str, object]:
    """Query the 31 structured Editing Skills across 8 categories and resolve 5-tier constraint applicability."""
    return impl_list_editing_skills(category=category, context_tags=context_tags)


@mcp.tool()
def record_freeview_trajectory(shot_id: str, samples: list[dict]) -> dict[str, object]:
    """Smooth and simplify interactive user drag/gyro FreeView samples into an editable UEP QuaternionTrajectory."""
    return impl_record_freeview_trajectory(shot_id, samples)


@mcp.tool()
def critique_film_quality(job_id: str) -> dict[str, object]:
    """Return the job's L1-L5 Multi-Level Film Critic report (E01-E16 diagnosis, MOS9 scorecard & pixel verification)."""
    return impl_critique_film_quality(_service_instance(), default_runtime_root(), job_id)


from agent360.mcp_agent_native import AGENT_PROFILE_TOOLS, register_agent_native_tools

register_agent_native_tools(mcp, _service_instance, default_runtime_root)


def apply_mcp_profile_filter(server=mcp, profile: Optional[str] = None) -> None:
    """Filter tools/list according to VIDOVO_MCP_PROFILE without removing registered callables."""
    manager = getattr(server, '_tool_manager', None)
    if manager is None:
        return
    base_list_tools = getattr(manager, '_unfiltered_list_tools', None)
    if base_list_tools is None:
        base_list_tools = manager.list_tools
        setattr(manager, '_unfiltered_list_tools', base_list_tools)

    def filtered_list_tools():
        tools = base_list_tools()
        resolved = resolve_mcp_profile(profile)
        if resolved == 'full':
            return tools
        allowed = AGENT_PROFILE_TOOLS if resolved == 'agent' else TASK_PROFILE_TOOLS
        return [t for t in tools if t.name in allowed]

    manager.list_tools = filtered_list_tools


apply_mcp_profile_filter(mcp)


def install_strict_parameter_errors(server=mcp) -> None:
    """Expose schema/Pydantic argument errors as JSON-RPC -32602 without input dumps."""
    import jsonschema
    from mcp import types
    from mcp.shared.exceptions import McpError

    low = server._mcp_server
    original = low.request_handlers[types.CallToolRequest]

    async def strict_call_tool(request):
        name = request.params.name
        arguments = request.params.arguments or {}
        tool = server._tool_manager.get_tool(name)
        if tool is None:
            raise McpError(types.ErrorData(code=-32602, message="Unknown MCP tool", data={"tool": name}))
        try:
            jsonschema.validate(instance=arguments, schema=tool.parameters)
        except jsonschema.ValidationError as exc:
            path = ".".join(str(p) for p in exc.absolute_path)
            raise McpError(types.ErrorData(
                code=-32602,
                message="Invalid tool parameters",
                data={"tool": name, "field": path or "arguments", "validator": str(exc.validator)},
            ))
        result = await original(request)
        body = getattr(result, "root", result)
        texts = [getattr(c, "text", "") for c in (getattr(body, "content", None) or [])]
        if getattr(body, "isError", False) and any("validation error" in t.lower() for t in texts):
            raise McpError(types.ErrorData(
                code=-32602, message="Invalid tool parameters", data={"tool": name, "field": "arguments"}
            ))
        return result

    low.request_handlers[types.CallToolRequest] = strict_call_tool


install_strict_parameter_errors(mcp)


def run() -> None:
    try:
        from agent360 import telemetry as _telemetry
        _telemetry.set_entrypoint('mcp')
        _telemetry.emit('product.invoked', status='pending', product_event='mcp.server.started',
                        details={'phase': 'startup', 'mcp_profile': resolve_mcp_profile()})
        instrument_tool_calls(mcp, _telemetry)
    except Exception:
        pass
    mcp.run(transport='stdio')


if __name__ == '__main__':
    run()
