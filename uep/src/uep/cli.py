from __future__ import annotations

import json
from pathlib import Path
from typing import List

import typer

from uep import __version__
from uep.delivery import export_project
from uep.demo import create_demo_project
from uep.project import UEPProject, _write_json, sha256_file
from uep.projection import ProjectionDescriptorV2, apply_projection_override, detect_projection
from uep.receipts import GateStatus
from uep.render import render_shot
from uep.spatial import VirtualCamera
from uep.validation import _load_recipe_for_shot, _path_from_uri, validate_project

app = typer.Typer(help="Universal Editing Protocol runtime", no_args_is_help=True)

from uep.interchange.cli import build_project_app  # noqa: E402

app.add_typer(build_project_app(), name="project")


def _inspect_file(path: Path) -> dict:
    suffix = path.suffix.lower()
    backends = {
        ".insv": ("Insta360 Media SDK", "UNCHECKED"),
        ".osv": ("OpenOSV/osvcut", "UNCHECKED"),
        ".lrf": ("OpenOSV/osvcut companion proxy", "COMPANION_PROXY"),
        ".mp4": ("FFmpeg", "AVAILABLE"),
        ".mov": ("FFmpeg", "AVAILABLE"),
        ".png": ("Pillow", "AVAILABLE"),
        ".jpg": ("Pillow", "AVAILABLE"),
        ".otio": ("OpenTimelineIO", "AVAILABLE"),
        ".fcpxml": ("OpenTimelineIO FCPXML adapter", "AVAILABLE"),
    }
    backend, status = backends.get(suffix, ("none", "UNSUPPORTED"))
    if suffix in (".mp4", ".mov"):
        try:
            import av

            with av.open(str(path)) as container:
                video = container.streams.video[0] if container.streams.video else None
                if (
                    video is not None
                    and video.codec_context.name == "mjpeg"
                    and video.frames == 0
                    and container.duration is None
                ):
                    status = "STILL_IMAGE"
        except Exception:
            pass
    return {
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "media_type": suffix.lstrip(".") or "unknown",
        "backend": backend,
        "backend_status": status,
        "host_verification": "UNCHECKED",
    }


def inspect_path(path: Path) -> List[dict]:
    path = path.resolve()
    if path.is_dir():
        return [_inspect_file(item) for item in sorted(path.iterdir()) if item.is_file()]
    if not path.is_file():
        raise FileNotFoundError(path)
    return [_inspect_file(path)]


@app.command("inspect")
def inspect_command(path: Path = typer.Argument(..., exists=True)) -> None:
    typer.echo(json.dumps(inspect_path(path), indent=2, ensure_ascii=False))


@app.command("synthetic")
def synthetic_command(
    output: Path = typer.Argument(...),
    width: int = typer.Option(640, min=2),
    height: int = typer.Option(360, min=2),
    fps: int = typer.Option(30, min=1),
    duration_ns: int = typer.Option(4_000_000_000, min=4),
    targets: str = typer.Option("resolve,premiere"),
) -> None:
    context = create_demo_project(output, width, height, fps, duration_ns)
    proof = validate_project(context.project)
    exports = []
    for target in [value.strip() for value in targets.split(",") if value.strip()]:
        suffix = {"resolve": "otio", "premiere": "xml", "final-cut": "fcpxml"}.get(target)
        if suffix is None:
            raise typer.BadParameter(f"unsupported target: {target}")
        destination = output.parent / f"{output.stem}.{suffix}"
        receipt = export_project(
            context.project,
            target,
            destination,
            visual_status=GateStatus(proof["gates"]["visual_parity"]),
        )
        exports.append({"target": target, "path": str(destination), "overall": receipt.overall})
    result = {
        "project": str(context.project.path),
        "render": str(context.render_result.output_path),
        "frame_count": context.render_result.frame_count,
        "proof": proof,
        "exports": exports,
    }
    typer.echo(json.dumps(result, indent=2, ensure_ascii=False))


@app.command("render")
def render_command(project_path: Path = typer.Argument(..., exists=True)) -> None:
    project = UEPProject.open(project_path)
    assets = {asset.asset_id: asset for asset in project.assets()}
    representations = project.representations()
    results = []
    for shot in project.shots():
        source_path = _path_from_uri(assets[shot.asset_id].uri)
        if source_path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
            raise typer.BadParameter("current reference renderer requires an equirectangular PNG/JPEG source")
        recipe = _load_recipe_for_shot(project, shot.render_recipe_sha256)
        if recipe is None:
            raise typer.BadParameter(f"render recipe not found for {shot.shot_id}")
        camera_path = project.path / "spatial" / "virtual_cameras" / f"{shot.virtual_camera_id}.json"
        camera = VirtualCamera.model_validate_json(camera_path.read_text(encoding="utf-8"))
        representation = representations[shot.representation_id]
        output_path = _path_from_uri(representation.uri)
        result = render_shot(source_path, camera, recipe, output_path)
        if result.sha256 != representation.sha256:
            registry_path = project.path / "assets" / "representations.json"
            registry = json.loads(registry_path.read_text(encoding="utf-8"))
            for item in registry["representations"]:
                if item["representation_id"] == representation.representation_id:
                    item["sha256"] = result.sha256
            _write_json(registry_path, registry)
        results.append(
            {
                "shot_id": shot.shot_id,
                "path": str(output_path),
                "sha256": result.sha256,
                "cached": result.cached,
                "frame_count": result.frame_count,
            }
        )
    typer.echo(json.dumps(results, indent=2, ensure_ascii=False))


@app.command("export")
def export_command(
    project_path: Path = typer.Argument(..., exists=True),
    target: str = typer.Option(...),
    output: Path = typer.Option(...),
) -> None:
    project = UEPProject.open(project_path)
    proof = validate_project(project)
    if proof["gates"]["schema_integrity"] == "FAIL":
        raise typer.Exit(code=1)
    receipt = export_project(
        project,
        target,
        output,
        visual_status=GateStatus(proof["gates"]["visual_parity"]),
    )
    typer.echo(receipt.model_dump_json(by_alias=True, indent=2))


@app.command("reframe")
def reframe_command(
    project_path: Path = typer.Argument(..., exists=True),
    shot_id: str = typer.Argument(...),
    camera: Path = typer.Option(..., exists=True),
) -> None:
    from uep.roundtrip import reframe_project_shot

    virtual_camera = VirtualCamera.model_validate_json(camera.read_text(encoding="utf-8"))
    result = reframe_project_shot(UEPProject.open(project_path), shot_id, virtual_camera)
    typer.echo(json.dumps(result, indent=2, ensure_ascii=False))


@app.command("readback")
def readback_command(
    project_path: Path = typer.Argument(..., exists=True),
    target: str = typer.Option(...),
    input: Path = typer.Option(..., exists=True),
    apply: bool = typer.Option(False, "--apply"),
) -> None:
    from uep.roundtrip import readback_timeline

    report = readback_timeline(UEPProject.open(project_path), target, input, apply=apply)
    typer.echo(json.dumps(report, indent=2, ensure_ascii=False))
    if report["status"] == "CONFLICT":
        raise typer.Exit(code=1)


@app.command("validate")
def validate_command(project_path: Path = typer.Argument(..., exists=True)) -> None:
    proof = validate_project(UEPProject.open(project_path))
    typer.echo(json.dumps(proof, indent=2, ensure_ascii=False))
    if proof["overall"] == "FAIL":
        raise typer.Exit(code=1)


@app.command("detect-projection")
def detect_projection_command(
    path: Path = typer.Argument(..., exists=True),
    override: str = typer.Option("", "--override", help="Optional override projection type (e.g. RECTILINEAR, EQUIRECTANGULAR)."),
    reason: str = typer.Option("", "--reason", help="Reason when overriding projection."),
    operator: str = typer.Option("cli_user", "--operator"),
) -> None:
    descriptor = detect_projection(path)
    if override.strip():
        descriptor = apply_projection_override(
            descriptor,
            override.strip().upper(),  # type: ignore[arg-type]
            operator=operator,
            reason=reason or "CLI manual override",
        )
    typer.echo(json.dumps(descriptor.model_dump(mode="json", by_alias=True), indent=2, ensure_ascii=False))


@app.command("version")
def version_command() -> None:
    typer.echo(__version__)
