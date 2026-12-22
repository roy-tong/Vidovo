from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Optional

import typer

from agent360 import __version__
from agent360.selection import apply_human_candidate_review
from uep.backends import (
    probe_insv_studio,
    probe_openosv,
    render_insv_dynamic,
    render_insv_sphere_frame,
    render_openosv_sphere,
)
from uep.cli import inspect_path
from uep.diagnostics import benchmark_stream, probe_media, probe_projection_media, render_clip, render_frame
from uep.discovery import write_candidate_pool
from uep.ingest import write_asset_registry
from uep.media import EquirectangularSphericalStream
from uep.raw_workflow import process_raw_directory
from agent360 import camera_profiles
from agent360.highlight.cli import app as highlight_app
from agent360.business_cli import app as business_app, preferences_app
from agent360.keyframe_cli import app as keyframes_app
from agent360.intent import parse_task_duration_ns
from agent360.ipd.cli import build_ipd_app
from agent360.runtime import create_job_service, default_runtime_root
from agent360.jobs import OutputTarget

app = typer.Typer(
    help="Vidovo — Open-Source 3D Spatial Cinematography Engine & Headless UEP NLE Compiler (CLI + MCP)",
    no_args_is_help=True,
)
app.add_typer(build_ipd_app(), name="ipd", hidden=True)
app.add_typer(highlight_app, name="highlight")
app.add_typer(business_app, name="business", hidden=True)
app.add_typer(preferences_app, name="preferences")
app.add_typer(keyframes_app, name="keyframes")

try:  # interchange is optional until the paired uep release is installed
    from uep.interchange.cli import build_project_app  # noqa: E402
except ImportError:  # pragma: no cover - older installed uep
    _vidovo_project_app = None
else:
    _vidovo_project_app = build_project_app()
    from agent360.project_interop.jobs_cli import job_app as interop_job_app  # noqa: E402

    _vidovo_project_app.add_typer(interop_job_app, name="job")

    @_vidovo_project_app.command("receipt")
    def project_receipt_command(
        path: Path = typer.Argument(..., exists=True),
        summary: bool = typer.Option(False, "--summary", help="Print a compact mapping/gate summary."),
    ) -> None:
        """Read a UEP translation receipt and print its mapping/gate summary."""
        from agent360.project_interop import get_translation_receipt

        try:
            receipt = get_translation_receipt(path)
        except (OSError, json.JSONDecodeError) as error:
            raise typer.BadParameter(str(error), param_hint="path") from error
        if not summary:
            typer.echo(json.dumps(receipt, ensure_ascii=False, indent=2))
            return
        gates = {
            key: receipt.get(key, "UNCHECKED")
            for key in (
                "media_relink",
                "structural_validation",
                "semantic_validation",
                "host_validation",
                "visual_parity",
                "audio_parity",
            )
        }
        mapping = []
        for key, counts in (receipt.get("mapping") or {}).items():
            if isinstance(counts, dict):
                mapping.append({"kind": key, **counts})
        typer.echo(
            json.dumps(
                {
                    "schema": "org.ovolab.vidovo.translation-receipt-summary/1",
                    "receipt_id": receipt.get("receipt_id"),
                    "overall": receipt.get("overall", "PARTIAL"),
                    "gates": gates,
                    "mapping": mapping,
                    "warnings": receipt.get("warnings", []),
                },
                ensure_ascii=False,
                indent=2,
            )
        )

    app.add_typer(_vidovo_project_app, name="project")

EXIT_CODES = {
    "DELIVERED": 0,
    "PARTIAL": 2,
    "FAILED": 1,
    "BLOCKED": 1,
    "CANCELLED": 3,
    "INTERRUPTED": 1,
    "RUNNING": 1,
    "QUEUED": 1,
}


def exit_code_for_status(status: str, *, allow_partial: bool = False) -> int:
    """Machine-readable task outcome; PARTIAL is not success by default."""
    if status == "DELIVERED":
        return 0
    if status == "PARTIAL" and allow_partial:
        return 0
    return EXIT_CODES.get(str(status), 1)


def exit_for_status(status: str, *, allow_partial: bool = False) -> None:
    code = exit_code_for_status(status, allow_partial=allow_partial)
    if code:
        raise typer.Exit(code=code)


@app.command("inspect")
def inspect_command(path: Path = typer.Argument(..., exists=True)) -> None:
    typer.echo(json.dumps(inspect_path(path), indent=2, ensure_ascii=False))


def _job_service():
    return create_job_service(default_runtime_root())


@app.command("edit")
def edit_command(
    source: Path = typer.Argument(..., exists=True),
    task: str = typer.Option("找出所有精彩片段"),
    target_duration_seconds: Optional[int] = typer.Option(None, min=1),
    aspect_ratio: str = typer.Option("auto", "--aspect-ratio"),
    individual_clips: bool = typer.Option(True, "--clips/--no-clips"),
    highlight_reel: bool = typer.Option(True, "--reel/--no-reel"),
    include_uep: bool = typer.Option(False, "--uep"),
    editorial_input: Optional[Path] = typer.Option(
        None, "--editorial-input", exists=True, dir_okay=False,
        help="Local event annotations or a model evidence export for this source.",
    ),
    highlight_document: Optional[Path] = typer.Option(
        None, "--highlight-document", exists=True, dir_okay=False,
        help="Reviewed panoramic highlight document whose selected events should drive this edit.",
    ),
    auto_editorial: bool = typer.Option(
        False, "--auto-editorial",
        help="Run multimodal L1-L4 tiered discovery to build Scene/Event Graph automatically.",
    ),
    mode: str = typer.Option(
        "auto", "--mode",
        help="Interaction level: auto (one-line edit), discovery (full candidate pool), or pro (exports UEP/NLE).",
    ),
    pipeline: str = typer.Option(
        "auto", "--pipeline",
        help="Edit pipeline: auto, spatial, planar, or mixed (flat + panoramic).",
    ),
    projection: str = typer.Option(
        "auto", "--projection",
        help="Optional projection override: auto, panoramic, or planar.",
    ),
    routing_policy: str = typer.Option(
        "best_effort", "--routing-policy",
        help="Unresolved projection handling: best_effort, strict, or interactive.",
    ),
    discovery_only: bool = typer.Option(
        False, "--discovery-only",
        help="Stop after candidate discovery; do not render shots or a reel.",
    ),
    reframe_only: bool = typer.Option(
        False, "--reframe-only",
        help="Export individual reframed clips only; do not build a highlight reel.",
    ),
    max_shots: Optional[int] = typer.Option(None, "--max-shots", min=1),
    multi_shot: bool = typer.Option(
        False, "--multi-shot",
        help="Allow S-grade multi-phase events to expand into Establishing/Action/Reaction sub-shots.",
    ),
    vlm_guided: bool = typer.Option(
        False, "--vlm-guided",
        help="Use 6-view panoramic contact sheets with configured VLM provider to guide pre-edit directions.",
    ),
    horizon_lock: bool = typer.Option(
        True, "--horizon-lock/--no-horizon-lock",
        help="Apply IMU gravity horizon leveling when sensor data is available.",
    ),
    camera_profile: Optional[str] = typer.Option(
        None, "--camera-profile",
        help="Saved profile name or a JSON profile path."),
    allow_partial: bool = typer.Option(
        False, "--allow-partial",
        help="Treat a PARTIAL delivery as success (exit 0); the default is exit 2."),
) -> None:
    service = _job_service()
    if discovery_only and reframe_only:
        raise typer.BadParameter("--discovery-only and --reframe-only are mutually exclusive")
    normalized_mode = mode.strip().lower()
    if normalized_mode not in ("auto", "discovery", "pro"):
        raise typer.BadParameter("expected auto, discovery, or pro", param_hint="--mode")
    normalized_pipeline = pipeline.strip().lower()
    if normalized_pipeline not in ("auto", "spatial", "planar", "mixed"):
        raise typer.BadParameter("expected auto, spatial, planar, or mixed", param_hint="--pipeline")
    normalized_projection = projection.strip().lower()
    if normalized_projection not in ("auto", "panoramic", "planar"):
        raise typer.BadParameter("expected auto, panoramic, or planar", param_hint="--projection")
    normalized_policy = routing_policy.strip().lower()
    if normalized_policy not in ("best_effort", "strict", "interactive"):
        raise typer.BadParameter("expected best_effort, strict, or interactive", param_hint="--routing-policy")
    resolved_target_duration = target_duration_seconds
    if resolved_target_duration is None and parse_task_duration_ns(task) is None:
        resolved_target_duration = 180
    if reframe_only:
        highlight_reel = False
        individual_clips = True
    output = OutputTarget(
        aspect_ratio=aspect_ratio,
        individual_clips=individual_clips,
        highlight_reel=highlight_reel,
        target_duration_seconds=resolved_target_duration,
        include_uep=include_uep or normalized_mode == "pro",
    )
    preferences: dict = {}
    if normalized_pipeline != "auto":
        preferences["pipeline"] = normalized_pipeline
    if normalized_projection != "auto":
        preferences["projection"] = normalized_projection
    if normalized_policy != "best_effort":
        preferences["routing_policy"] = normalized_policy
    if max_shots is not None:
        preferences["max_shots"] = str(max_shots)
    if normalized_mode != "auto":
        preferences["interaction_mode"] = normalized_mode
    if normalized_mode == "discovery":
        preferences["edit_goal"] = "coverage"
    if auto_editorial:
        preferences["auto_editorial"] = "true"
    if multi_shot:
        preferences["enable_multi_shot_expansion"] = "true"
    if vlm_guided:
        preferences["vlm_guided"] = "true"
    if not horizon_lock:
        preferences["horizon_lock"] = "false"
    if editorial_input is not None:
        from agent360.editorial import EditorialInput

        try:
            evidence = EditorialInput.model_validate_json(editorial_input.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            raise typer.BadParameter(str(exc), param_hint="--editorial-input") from exc
        preferences["editorial_input"] = evidence.model_dump_json(by_alias=True)
    if discovery_only:
        preferences["discovery_only"] = "true"
    if reframe_only:
        preferences["reframe_only"] = "true"
    if highlight_document is not None:
        preferences["highlight_document"] = str(highlight_document.resolve())
    if camera_profile is not None:
        try:
            document = camera_profiles.resolve(camera_profile)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            raise typer.BadParameter(str(exc))
        preferences["learned_camera_action"] = document["camera_action"]
        preferences["camera_profile_owner"] = document["owner"]
    job = service.submit(
        str(source.resolve()),
        task,
        preferences=preferences,
        output=output,
        mode="discovery" if discovery_only else "edit",
    )
    typer.echo(json.dumps({"job_id": job.job_id, "status": job.status}, ensure_ascii=False))
    while True:
        current = service.get_job(job.job_id)
        if current.status in ("DELIVERED", "PARTIAL", "FAILED", "CANCELLED", "BLOCKED"):
            break
        time.sleep(0.5)
    typer.echo(current.model_dump_json(by_alias=True, indent=2))
    exit_for_status(current.status, allow_partial=allow_partial)


@app.command("job")
def job_command(
    job_id: str,
    task_result: bool = typer.Option(False, "--task-result"),
    stage_trace: bool = typer.Option(False, "--stage-trace", help="Print the job's stage trace."),
    recovery: bool = typer.Option(False, "--recovery", help="Read-only recovery check."),
    recover: bool = typer.Option(False, "--recover", help="Apply a recovery action."),
    action: str = typer.Option("auto", "--action",
                               help="auto, resume, repair, blocked or wait"),
) -> None:
    service = _job_service()
    if recovery:
        typer.echo(json.dumps(service.recovery_check(job_id), ensure_ascii=False, indent=2))
        return
    if recover:
        try:
            result = service.recover_job(job_id, action)
        except (ValueError, KeyError) as exc:
            raise typer.BadParameter(str(exc))
        typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
        return
    job = service.get_job(job_id)
    if stage_trace:
        from agent360.observability import stage_trace_for_job

        typer.echo(json.dumps(stage_trace_for_job(job), ensure_ascii=False, indent=2))
    elif task_result:
        typer.echo(json.dumps(job.task_result(), ensure_ascii=False, indent=2))
    else:
        typer.echo(job.model_dump_json(by_alias=True, indent=2))


@app.command("cancel")
def cancel_command(job_id: str) -> None:
    typer.echo(_job_service().cancel_job(job_id).model_dump_json(by_alias=True, indent=2))


@app.command("repair-shots")
def repair_shots_command(job_id: str, shot_ids: Optional[list[str]] = typer.Argument(None)) -> None:
    """Repair failed shots from the current checkpoint or force specified shots."""
    try:
        result = _job_service().repair_shots(job_id, shot_ids or None)
    except (ValueError, KeyError) as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    exit_for_status(result["status"])


@app.command("artifact")
def artifact_command(job_id: str, artifact_id: str) -> None:
    typer.echo(_job_service().get_artifact(job_id, artifact_id).model_dump_json(by_alias=True, indent=2))


@app.command("learn-camera")
def learn_camera_command(
    job_ids: list[str] = typer.Argument(...),
    owner: str = typer.Option(..., "--owner"),
    save_name: Optional[str] = typer.Option(
        None, "--save", help="Persist the learned preference under this profile name."),
    force: bool = typer.Option(False, "--force", help="Replace an existing saved profile."),
) -> None:
    try:
        result = _job_service().learn_camera_preference(job_ids, owner)
        if save_name:
            profile = camera_profiles.from_learning(result, job_ids)
            path = camera_profiles.save(save_name, profile, force=force)
            result["saved_profile"] = save_name
            result["saved_path"] = str(path)
    except (ValueError, KeyError, OSError) as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@app.command("camera-profiles")
def camera_profiles_command() -> None:
    try:
        result = camera_profiles.list_all()
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@app.command("camera-profile")
def camera_profile_command(
    name: str = typer.Argument(...),
    delete: bool = typer.Option(False, "--delete", help="Remove the saved profile."),
) -> None:
    try:
        if delete:
            path = camera_profiles.delete(name)
            typer.echo(json.dumps({"deleted": name, "path": str(path)},
                                  ensure_ascii=False, indent=2))
            return
        result = camera_profiles.resolve(name)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@app.command("learn-edit")
def learn_edit_command(
    reference_video: Path = typer.Argument(..., help="Local reference video to deconstruct."),
    save_name: Optional[str] = typer.Option(
        None, "--save", help="Persist the learned EditRhythmProfile under this name."
    ),
    cut_threshold: float = typer.Option(0.24, "--cut-threshold", help="Frame MAD cut-detection threshold."),
    sample_fps: float = typer.Option(5.0, "--sample-fps", help="Sampling rate for cut & motion analysis."),
) -> None:
    from agent360.cinematography.learn_edit import deconstruct_reference_video, save_edit_profile
    from agent360.runtime import default_runtime_root

    try:
        profile = deconstruct_reference_video(
            reference_video,
            profile_name=save_name or reference_video.stem,
            cut_threshold=cut_threshold,
            sample_fps=sample_fps,
        )
        payload = profile.model_dump(mode="json")
        if save_name:
            store_dir = default_runtime_root() / "edit_profiles"
            saved = save_edit_profile(profile, store_dir)
            payload["saved_profile"] = profile.profile_name
            payload["saved_path"] = str(saved)
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@app.command("edit-profiles")
def edit_profiles_command() -> None:
    from agent360.cinematography.learn_edit import list_edit_profiles
    from agent360.runtime import default_runtime_root

    names = list_edit_profiles(default_runtime_root() / "edit_profiles")
    typer.echo(json.dumps({"profiles": names, "count": len(names)}, ensure_ascii=False, indent=2))


@app.command("edit-profile")
def edit_profile_command(
    name: str = typer.Argument(...),
) -> None:
    from agent360.cinematography.learn_edit import load_edit_profile
    from agent360.runtime import default_runtime_root

    try:
        profile = load_edit_profile(name, store_dir=default_runtime_root() / "edit_profiles")
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(json.dumps(profile.model_dump(mode="json"), ensure_ascii=False, indent=2))


@app.command("mcp")
def mcp_command() -> None:
    from agent360.mcp_server import run

    run()


@app.command("install-skill")
def install_skill_command(
    host: str = typer.Argument("codex"),
    destination: Path = typer.Option(Path(".codex/skills"), "--destination"),
) -> None:
    from agent360.skill_installer import install_codex_skill

    if host != "codex":
        raise typer.BadParameter("only the codex skill installer is currently supported")
    path = install_codex_skill(destination)
    typer.echo(json.dumps({"skill": str(path), "host": host}, ensure_ascii=False))


@app.command("serve")
def serve_command(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind address; loopback by default."),
    port: int = typer.Option(8765, "--port", min=0, max=65535, help="Local HTTP port."),
    allow_remote: bool = typer.Option(
        False,
        "--allow-remote",
        help="Explicitly allow binding a non-loopback address.",
    ),
    auth_token: str = typer.Option(
        None,
        "--auth-token",
        help="Required bearer token when --allow-remote is used.",
    ),
    auth_token_env: str = typer.Option(
        "VIDOVO_AUTH_TOKEN",
        "--auth-token-env",
        help="Environment variable used when --auth-token is omitted.",
    ),
    public_hosts: list[str] = typer.Option(
        [],
        "--public-host",
        help="Repeatable Host allowlist entry required for wildcard bindings.",
    ),
) -> None:
    from agent360.web_app import serve

    resolved_token = auth_token or (
        os.environ.get(auth_token_env) if allow_remote and auth_token_env else None
    )
    if allow_remote and not resolved_token:
        typer.echo("--allow-remote requires --auth-token or --auth-token-env", err=True)
        raise typer.Exit(code=2)
    wildcard = host.strip().strip("[]") in {"0.0.0.0", "::"}
    if allow_remote and wildcard and not public_hosts:
        typer.echo("wildcard --host requires --public-host", err=True)
        raise typer.Exit(code=2)
    runtime_root = default_runtime_root()
    try:
        serve(
            host,
            port,
            runtime_root,
            allow_remote=allow_remote,
            auth_token=resolved_token,
            public_hosts=public_hosts,
        )
    except (ValueError, OSError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2)


@app.command("version")
def version_command() -> None:
    typer.echo(__version__)


@app.command("doctor")
def doctor_command() -> None:
    from agent360.diagnostics import doctor_report, format_matrix_report

    report = doctor_report(default_runtime_root())
    typer.echo(json.dumps(report, indent=2, ensure_ascii=False))
    if report["status"] == "BLOCKED":
        raise typer.Exit(code=1)


@app.command("media-plan")
def media_plan_command(
    duration_seconds: int = typer.Option(..., "--duration-seconds", min=1),
    segment_seconds: int = typer.Option(300, "--segment-seconds", min=1),
    overlap_seconds: int = typer.Option(0, "--overlap-seconds", min=0),
    json_output: bool = typer.Option(False, "--json", help="Print the plan as JSON."),
) -> None:
    """Plan bounded decode/analysis segments for long media."""
    from agent360.media_plan import plan_segments

    try:
        report = plan_segments(
            duration_seconds * 1_000_000_000,
            segment_seconds * 1_000_000_000,
            overlap_seconds * 1_000_000_000,
        )
    except ValueError as error:
        raise typer.BadParameter(str(error)) from error
    if json_output:
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        return
    typer.echo(f"{report['segment_count']} segments for {duration_seconds}s")
    for item in report["segments"][:20]:
        typer.echo(f"  {item['index']:03d} {item['start_ns']/1e9:.1f}s–{item['end_ns']/1e9:.1f}s")


@app.command("media-scan")
def media_scan_command(
    source: Path = typer.Argument(..., exists=True, dir_okay=False),
    segment_seconds: int = typer.Option(300, "--segment-seconds", min=1),
    overlap_seconds: int = typer.Option(0, "--overlap-seconds", min=0),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Stream-decode a source and report frames per bounded segment."""
    from agent360.media_decode import segment_frame_counts

    try:
        report = segment_frame_counts(
            source,
            segment_seconds * 1_000_000_000,
            overlap_ns=overlap_seconds * 1_000_000_000,
        )
    except (ValueError, OSError) as error:
        raise typer.BadParameter(str(error)) from error
    if json_output:
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        return
    typer.echo(f"{report['frame_count']} frames over {len(report['segment_frame_counts'])} segments")
    for item in report["segment_frame_counts"][:20]:
        typer.echo(f"  {item['index']:03d} {item['frame_count']} frames")


@app.command("media-proxy")
def media_proxy_command(
    source: Path = typer.Argument(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., "--output-dir", file_okay=False),
    segment_seconds: int = typer.Option(300, "--segment-seconds", min=1),
    overlap_seconds: int = typer.Option(0, "--overlap-seconds", min=0),
    height: int = typer.Option(360, "--height", min=2),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Generate low-resolution proxy segments for progressive review."""
    from agent360.proxy import generate_proxy_segment, plan_proxies

    if height % 2:
        raise typer.BadParameter("height must be even", param_hint="--height")
    try:
        plan = plan_proxies(
            source,
            output_dir,
            segment_ns=segment_seconds * 1_000_000_000,
            overlap_ns=overlap_seconds * 1_000_000_000,
            height=height,
        )
        receipts = [
            generate_proxy_segment(
                source,
                Path(item["output"]),
                item["source_start_ns"],
                item["source_end_ns"],
                height=height,
            )
            for item in plan["proxies"]
        ]
    except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise typer.BadParameter(str(error)) from error
    report = {
        "schema": "org.ovolab.vidovo.proxy-batch/1",
        "source": str(source),
        "output_dir": str(output_dir),
        "proxy_count": len(receipts),
        "receipts": receipts,
    }
    if json_output:
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        return
    typer.echo(f"{len(receipts)} proxies written to {output_dir}")
    for receipt in receipts:
        typer.echo(f"  {receipt['output']} {receipt['actual_duration_ns'] / 1e9:.2f}s")


@app.command("render-cache")
def render_cache_command(
    root: Path = typer.Argument(..., exists=True, file_okay=False),
    json_output: bool = typer.Option(False, "--json", help="Print the cache report as JSON."),
) -> None:
    """List stream-render cache sidecars and missing outputs."""
    from agent360.render_cache import render_cache_report

    report = render_cache_report(root)
    if json_output:
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        return
    typer.echo(f"{report['count']} sidecars, {report['with_output']} outputs present")
    for item in report["entries"]:
        typer.echo(f"  {'OK' if item['output_exists'] else 'MISSING'} {item['output']}")


@app.command("estimate")
def estimate_command(
    source: Path = typer.Argument(..., exists=True),
    json_output: bool = typer.Option(False, "--json", help="Print the estimate as JSON."),
) -> None:
    """Estimate a job only from local stage traces for the same source."""
    from agent360.estimate import estimate_source

    report = estimate_source(source)
    if json_output:
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        return
    typer.echo(f"{report['status']} {report['source']}")
    if report["status"] == "UNKNOWN":
        typer.echo(f"  {report['action']}")
    else:
        typer.echo(
            f"  {report['seconds_low']}s–{report['seconds_high']}s "
            f"(median {report['seconds_median']}s, n={report['sample_count']})"
        )


@app.command("qc")
def qc_command(
    source: Path = typer.Argument(..., exists=True, dir_okay=False),
    expected_duration_seconds: Optional[float] = typer.Option(
        None, "--expected-duration-seconds", min=0.001
    ),
    require_audio: bool = typer.Option(False, "--require-audio", help="Fail if audio is missing."),
    require_color: bool = typer.Option(False, "--require-color", help="Fail if color tags are unset."),
    json_output: bool = typer.Option(False, "--json", help="Print the QC report as JSON."),
) -> None:
    """Run deterministic delivery QC on a local MP4/MOV."""
    from agent360.qc import qc_report

    report = qc_report(
        source,
        expected_duration_seconds=expected_duration_seconds,
        require_audio=require_audio,
        require_color=require_color,
    )
    if json_output:
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        typer.echo(f"{report['status']} {report['source']}")
        for item in report["checks"]:
            typer.echo(f"  {item['status']:4s} {item['id']}: {item['detail']}")
    if report["status"] == "FAIL":
        raise typer.Exit(code=1)


@app.command("formats")
def formats_command(
    check: Optional[Path] = typer.Option(None, "--check", exists=True, dir_okay=False),
    json_output: bool = typer.Option(False, "--json", help="Print the matrix as JSON."),
) -> None:
    """Show the supported input format matrix and explicit blockers."""
    from agent360.diagnostics import format_matrix_report, inspect_input_format

    if check is not None:
        typer.echo(json.dumps(inspect_input_format(check), ensure_ascii=False, indent=2))
        return
    report = format_matrix_report()
    if json_output:
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        return
    for item in report["formats"]:
        typer.echo(
            f"{item['id']:24s} {item['status']:16s} {','.join(item['extensions']) or '-':12s} {item['notes']}"
        )


@app.command("capabilities")
def capabilities_command() -> None:
    typer.echo(
        json.dumps(
            {
                "inspect": "AVAILABLE",
                "shot_candidate_contract": "AVAILABLE",
                "job_manifest": "AVAILABLE",
                "source_ingestion": "AVAILABLE",
                "raw_backend_wrapper": "AVAILABLE",
                "equirectangular_media_stream": "AVAILABLE",
                "dynamic_stream_render": "AVAILABLE",
                "benchmark": "AVAILABLE",
                "dji_osv": "AVAILABLE_VIA_OPENOSV_ON_MACOS_ARM64",
                "insta360_insv": "AVAILABLE_VIA_INSV_STUDIO_ON_MACOS_ARM64",
                "discover": "BASIC_VISUAL_CHANGE_AVAILABLE",
                "viewpoints": "STATIC_FOLLOW_AVAILABLE",
                "panoramic_highlight": "PLANNING_ENGINE_AVAILABLE",
                "motion": "FOLLOW_AVAILABLE",
                "rough_cut": "AVAILABLE",
                "job_service": "AVAILABLE",
                "mcp": "AVAILABLE",
                "local_web_ui": "AVAILABLE",
                "uep_delivery": "PREMIERE_AND_RESOLVE_AVAILABLE",
                "readback": "LIMITED_BASELINE_READBACK_AVAILABLE",
                "reframe": "SHOT_REFRAME_AVAILABLE",
            },
            indent=2,
        )
    )


@app.command("ingest")
def ingest_command(
    directory: Path = typer.Argument(..., exists=True),
    output: Path = typer.Option(None),
) -> None:
    registry = write_asset_registry(directory, output)
    typer.echo(registry.read_text(encoding="utf-8"))


@app.command("probe")
def probe_command(source: Path = typer.Argument(..., exists=True)) -> None:
    suffix = source.suffix.lower()
    try:
        if suffix == ".insv":
            report = probe_insv_studio(source)
        elif suffix == ".osv":
            report = probe_openosv(source)
        elif suffix == ".360":
            report = probe_projection_media(source)
        else:
            report = probe_media(source)
    except Exception as exc:  # noqa: BLE001 - probe failure is a report, not a traceback
        report = {
            "schema": "uep.media-probe/1",
            "source": str(source.resolve()),
            "status": "UNSUPPORTED",
            "error": f"{type(exc).__name__}: {exc}",
        }
    typer.echo(json.dumps(report, indent=2, ensure_ascii=False))


@app.command("discover")
def discover_command(
    source: Path = typer.Argument(..., exists=True),
    output: Path = typer.Argument(...),
    sample_interval_ms: int = typer.Option(200, min=1),
) -> None:
    with EquirectangularSphericalStream(source) as stream:
        report = write_candidate_pool(stream, source.stem, output, sample_interval_ms * 1_000_000)
    typer.echo(json.dumps(report, indent=2, ensure_ascii=False))


@app.command("review")
def review_command(
    pool: Path = typer.Argument(..., exists=True),
    select: list[str] = typer.Option([], "--select"),
    reject: list[str] = typer.Option([], "--reject"),
) -> None:
    decisions = {candidate_id: "SELECTED" for candidate_id in select}
    decisions.update({candidate_id: "REJECTED" for candidate_id in reject})
    report = apply_human_candidate_review(pool, decisions)
    typer.echo(json.dumps(report, indent=2, ensure_ascii=False))


@app.command("process-raw")
def process_raw_command(
    directory: Path = typer.Argument(..., exists=True),
    output: Path = typer.Argument(...),
    frame_count: int = typer.Option(50, min=1),
) -> None:
    report = process_raw_directory(directory, output, frame_count)
    typer.echo(json.dumps(report, indent=2, ensure_ascii=False))
    if report["status"] == "FAIL":
        raise typer.Exit(code=1)


@app.command("render-frame")
def render_frame_command(
    source: Path = typer.Argument(..., exists=True),
    output: Path = typer.Argument(...),
    media_time_ns: int = typer.Option(0, min=0),
    width: int = typer.Option(1920, min=2),
    height: int = typer.Option(1080, min=2),
    yaw_degrees: float = typer.Option(0),
    pitch_degrees: float = typer.Option(0),
    fov_degrees: float = typer.Option(90, min=1, max=179),
) -> None:
    report = render_frame(
        source,
        output,
        media_time_ns,
        width,
        height,
        yaw_degrees,
        pitch_degrees,
        fov_degrees,
    )
    typer.echo(json.dumps(report, indent=2, ensure_ascii=False))


@app.command("render-clip")
def render_clip_command(
    source: Path = typer.Argument(..., exists=True),
    output: Path = typer.Argument(...),
    start_ns: int = typer.Option(0, min=0),
    duration_ns: int = typer.Option(2_000_000_000, min=1),
    fps: int = typer.Option(30, min=1),
    width: int = typer.Option(1920, min=2),
    height: int = typer.Option(1080, min=2),
    start_yaw_degrees: float = typer.Option(0),
    end_yaw_degrees: float = typer.Option(90),
) -> None:
    report = render_clip(
        source,
        output,
        start_ns,
        duration_ns,
        width,
        height,
        fps,
        start_yaw_degrees,
        end_yaw_degrees,
    )
    typer.echo(json.dumps(report, indent=2, ensure_ascii=False))


@app.command("editorial-schema")
def editorial_schema_command(kind: str = typer.Argument("input")) -> None:
    """Print a JSON Schema for editorial input or a benchmark manifest."""
    from agent360.editorial import EditorialInput
    from agent360.editorial_benchmark import BenchmarkInput

    models = {"input": EditorialInput, "benchmark": BenchmarkInput}
    if kind not in models:
        raise typer.BadParameter("expected input or benchmark", param_hint="kind")
    typer.echo(json.dumps(models[kind].model_json_schema(), ensure_ascii=False, indent=2))


@app.command("benchmark-run")
def benchmark_run_command(
    job_id: str,
    version_label: str = typer.Option(__version__, "--version-label"),
) -> None:
    """Read candidate and rendered-shot records for one completed edit source."""
    from agent360.editorial_benchmark import method_run_from_job

    try:
        run = method_run_from_job(_job_service().get_job(job_id), version_label)
    except (KeyError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc), param_hint="job_id") from exc
    typer.echo(run.model_dump_json(indent=2))


@app.command("benchmark-review")
def benchmark_review_command(
    manifest: Path = typer.Argument(..., exists=True, dir_okay=False),
    require_pass: bool = typer.Option(False, "--require-pass"),
    previous_report: Optional[Path] = typer.Option(None, "--previous-report", exists=True, dir_okay=False),
    markdown: Optional[Path] = typer.Option(None, "--markdown", dir_okay=False, help="Write standardized Markdown review report."),
) -> None:
    """Score frozen cases, baseline results and independent human review evidence."""
    from agent360.editorial_benchmark import (
        BenchmarkInput,
        evaluate_editorial_benchmark,
        render_benchmark_markdown_report,
    )

    try:
        document = BenchmarkInput.model_validate_json(manifest.read_text(encoding="utf-8"))
        prior = json.loads(previous_report.read_text(encoding="utf-8")) if previous_report else None
        if previous_report and not isinstance(prior, dict):
            raise ValueError("previous report must be a JSON object")
        report = evaluate_editorial_benchmark(document, prior)
        if markdown is not None:
            markdown.parent.mkdir(parents=True, exist_ok=True)
            markdown.write_text(render_benchmark_markdown_report(report), encoding="utf-8")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "FAIL" or (require_pass and report["status"] != "PASS"):
        raise typer.Exit(1)


@app.command("benchmark-init-pilot")
def benchmark_init_pilot_command(
    output: Path = typer.Argument(..., dir_okay=False),
    dataset_version: str = typer.Option("pilot-v1-scaffold", "--dataset-version"),
) -> None:
    """Write the 56-case Pilot Benchmark scaffold (7 scenes x 8 cases) with shot rubric slots."""
    from agent360.editorial_benchmark import build_pilot_benchmark_scaffold

    scaffold = build_pilot_benchmark_scaffold(dataset_version=dataset_version)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(scaffold, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    typer.echo(json.dumps({"output": str(output), "cases": len(scaffold["cases"])}, ensure_ascii=False))


@app.command("benchmark")
def benchmark_command(
    source: Path = typer.Argument(..., exists=True),
    output: Path = typer.Argument(...),
    fps: int = typer.Option(30, min=1),
    width: int = typer.Option(1920, min=2),
    height: int = typer.Option(1080, min=2),
) -> None:
    report = benchmark_stream(source, output, width, height, fps)
    typer.echo(json.dumps(report, indent=2, ensure_ascii=False))
    if report["quality"]["status"] == "FAIL":
        raise typer.Exit(code=1)


from agent360.cli_director import register_director_cli_commands

register_director_cli_commands(app)
