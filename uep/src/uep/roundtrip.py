from __future__ import annotations

import json
import os
import shutil
import tempfile
from fractions import Fraction
from pathlib import Path

import opentimelineio as otio

from uep.media import EquirectangularSphericalStream
from uep.project import UEPProject, _write_json, model_sha256
from uep.quality import validate_mp4_output
from uep.spatial import VirtualCamera
from uep.stream_render import render_stream_shot, validate_stream_render
from uep.timeline import UEP_METADATA_KEY, build_timeline
from uep.validation import _load_recipe_for_shot, _path_from_uri, validate_project

_ADAPTERS = {"resolve": "otio_json", "premiere": "fcp_xml", "final-cut": "fcpx_xml"}
_DELIVERY_PROOF_GATES = (
    "schema_integrity",
    "structural_roundtrip",
    "technical_qa",
    "visual_parity",
    "perceptual_qa",
)


def _require_passed_proof_gates(proof: dict, context: str) -> None:
    failed = [
        gate
        for gate in _DELIVERY_PROOF_GATES
        if proof.get("gates", {}).get(gate) == "FAIL"
    ]
    if failed:
        raise ValueError(f"{context} proof gates failed: {', '.join(failed)}")


class RollbackError(RuntimeError):
    def __init__(self, original, errors, backup_directory: Path):
        self.original = original
        self.errors = errors
        self.backup_directory = str(backup_directory)
        rollback_details = "; ".join(f"{path}: {error}" for path, error in errors)
        super().__init__(
            f"reframe commit failed: {original}; rollback errors: {rollback_details}; "
            f"backups retained at {backup_directory}"
        )


def _restore_reframe_path(path: Path, backup_path) -> None:
    if backup_path is None:
        path.unlink(missing_ok=True)
        return
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.rollback-", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        os.close(descriptor)
        shutil.copy2(backup_path, temporary_path)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _time_ns(value) -> int:
    return round(value.to_seconds() * 1_000_000_000)


def _write_readback_report(project: UEPProject, target: str, report: dict) -> None:
    path = project.path / "receipts" / f"readback_{target}.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def readback_timeline(project: UEPProject, target: str, input_path: Path, apply: bool = False) -> dict:
    timeline = otio.adapters.read_from_file(str(input_path), adapter_name=_ADAPTERS[target])
    baseline = project.shots()
    by_id = {shot.shot_id: shot for shot in baseline}
    representations = project.representations()
    by_url = {
        representations[shot.representation_id].uri: shot
        for shot in baseline
        if shot.representation_id in representations
    }
    operations = []
    conflicts = []
    matched = []
    seen = set()
    video_tracks = [track for track in timeline.tracks if track.kind == otio.schema.TrackKind.Video]
    if len(video_tracks) > 1:
        report = {
            "schema": "uep.readback-report/1",
            "project_id": project.manifest.project_id,
            "target_application": target,
            "source": str(input_path),
            "status": "CONFLICT",
            "operations": [],
            "conflicts": [{"type": "UNSUPPORTED_TRACKS", "count": len(video_tracks)}],
            "applied": False,
        }
        _write_readback_report(project, target, report)
        if apply:
            raise ValueError("UNSUPPORTED_TRACKS: additional tracks are outside the current readback contract")
        return report
    for index, clip in enumerate(timeline.find_clips()):
        metadata = clip.metadata.get(UEP_METADATA_KEY, {})
        shot = by_id.get(metadata.get("shot_id") or clip.name)
        if shot is None:
            shot = by_url.get(getattr(clip.media_reference, "target_url", None))
        if shot is None:
            conflicts.append({"type": "UNMAPPED_CLIP", "clip_name": clip.name, "index": index})
            continue
        if shot.shot_id in seen:
            conflicts.append({"type": "DUPLICATE_SHOT_ID", "shot_id": shot.shot_id, "index": index})
            continue
        seen.add(shot.shot_id)
        expected_url = representations[shot.representation_id].uri
        actual_url = getattr(clip.media_reference, "target_url", expected_url)
        if actual_url != expected_url:
            conflicts.append(
                {
                    "type": "MEDIA_BINDING_CHANGED",
                    "shot_id": shot.shot_id,
                    "expected": expected_url,
                    "actual": actual_url,
                }
            )
            continue
        baseline_index = baseline.index(shot)
        if baseline_index != index:
            operations.append(
                {
                    "type": "REORDERED",
                    "shot_id": shot.shot_id,
                    "from_index": baseline_index,
                    "to_index": index,
                }
            )
        start_ns = _time_ns(clip.source_range.start_time)
        duration_ns = _time_ns(clip.source_range.duration)
        old_duration_ns = shot.source_range_ns[1] - shot.source_range_ns[0]
        if start_ns != shot.handle_before_ns or duration_ns != old_duration_ns:
            source_start_ns = shot.source_range_ns[0] + start_ns - shot.handle_before_ns
            source_end_ns = source_start_ns + duration_ns
            handle_after_ns = representations[shot.representation_id].duration_ns - start_ns - duration_ns
            if source_start_ns < 0 or source_end_ns <= source_start_ns or handle_after_ns < 0:
                conflicts.append({"type": "INVALID_TRIM", "shot_id": shot.shot_id, "index": index})
                continue
            shot = shot.model_copy(
                update={
                    "source_range_ns": (source_start_ns, source_end_ns),
                    "handle_before_ns": start_ns,
                    "handle_after_ns": handle_after_ns,
                }
            )
            operations.append(
                {
                    "type": "TRIMMED",
                    "shot_id": shot.shot_id,
                    "source_range_ns": [source_start_ns, source_end_ns],
                    "handle_before_ns": start_ns,
                    "handle_after_ns": handle_after_ns,
                }
            )
        matched.append(shot)
    for shot in baseline:
        if shot.shot_id not in seen:
            operations.append({"type": "DELETED", "shot_id": shot.shot_id})
    report = {
        "schema": "uep.readback-report/1",
        "project_id": project.manifest.project_id,
        "target_application": target,
        "source": str(input_path),
        "status": "CONFLICT" if conflicts else "PASS",
        "operations": operations,
        "conflicts": conflicts,
        "applied": False,
    }
    report_path = project.path / "receipts" / f"readback_{target}.json"
    previous_report = report_path.read_bytes() if report_path.exists() else None
    _write_readback_report(project, target, report)
    if conflicts and apply:
        if previous_report is None:
            report_path.unlink(missing_ok=True)
        else:
            report_path.write_bytes(previous_report)
        raise ValueError(f"readback contains unmapped or invalid clips: {conflicts}")
    if apply:
        bindings_path = project.path / "bindings" / "shot_media_map.json"
        operations_path = project.path / "operations" / "edit_operations.jsonl"
        timeline_path = project.path / "timelines" / "main.otio"
        proof_paths = (
            project.path / "receipts" / "validation.json",
            project.path / "receipts" / "proof_bundle.json",
        )
        managed = (bindings_path, operations_path, timeline_path, *proof_paths, report_path)
        backups = {
            path: path.read_bytes() if path.exists() else None
            for path in managed
        }
        backups[report_path] = previous_report
        try:
            _write_json(
                bindings_path,
                {
                    "schema": "uep.shot-media-map/1",
                    "shots": [shot.model_dump(mode="json", by_alias=True) for shot in matched],
                },
            )
            with operations_path.open("a", encoding="utf-8") as stream:
                for operation in operations:
                    stream.write(json.dumps(operation) + "\n")
            build_timeline(project)
            proof = validate_project(project)
            _require_passed_proof_gates(proof, "readback")
        except BaseException:
            for path, content in backups.items():
                if content is None:
                    path.unlink(missing_ok=True)
                    continue
                descriptor, temporary_name = tempfile.mkstemp(
                    prefix=f".{path.name}.rollback-", dir=path.parent
                )
                temporary_path = Path(temporary_name)
                try:
                    os.close(descriptor)
                    temporary_path.write_bytes(content)
                    os.replace(temporary_path, path)
                finally:
                    temporary_path.unlink(missing_ok=True)
            raise
        report["applied"] = True
        _write_readback_report(project, target, report)
    return report


def reframe_project_shot(project: UEPProject, shot_id: str, camera: VirtualCamera) -> dict:
    shot = next((value for value in project.shots() if value.shot_id == shot_id), None)
    if shot is None:
        raise KeyError(f"unknown shot: {shot_id}")
    recipe = _load_recipe_for_shot(project, shot.render_recipe_sha256)
    if recipe is None:
        raise ValueError(f"render recipe not found for {shot_id}")
    previous_camera_path = (
        project.path / "spatial" / "virtual_cameras" / f"{shot.virtual_camera_id}.json"
    )
    previous_camera = json.loads(previous_camera_path.read_text(encoding="utf-8"))
    assets = {asset.asset_id: asset for asset in project.assets()}
    source = _path_from_uri(assets[shot.asset_id].uri)
    representation = project.representations()[shot.representation_id]
    output = _path_from_uri(representation.uri)
    output_sidecar = output.with_suffix(output.suffix + ".json")
    representations_path = project.path / "assets" / "representations.json"
    bindings_path = project.path / "bindings" / "shot_media_map.json"
    timeline_path = project.path / "timelines" / "main.otio"
    operations_path = project.path / "operations"
    input_camera_sha256 = model_sha256(camera)

    revision = 1
    while True:
        version = f"{revision:04d}_{input_camera_sha256[:12]}"
        camera_id = f"{camera.camera_id}_{shot_id}_{version}"
        recipe_id = f"recipe_{shot_id}_reframe_{version}"
        camera_path = project.path / "spatial" / "virtual_cameras" / f"{camera_id}.json"
        recipe_path = project.path / "spatial" / "render_recipes" / f"{recipe_id}.json"
        operation_path = operations_path / f"reframe_{shot_id}_{revision:04d}.json"
        if not any(path.exists() for path in (camera_path, recipe_path, operation_path)):
            break
        revision += 1

    reframed_camera = camera.model_copy(update={"camera_id": camera_id})
    updated_recipe = recipe.model_copy(
        update={
            "recipe_id": recipe_id,
            "camera_id": camera_id,
            "virtual_camera_sha256": model_sha256(reframed_camera),
            "source_range_ns": shot.source_range_ns,
            "handle_before_ns": shot.handle_before_ns,
            "handle_after_ns": shot.handle_after_ns,
        }
    )
    updated_recipe_sha256 = updated_recipe.content_sha256()
    temporary_output = output.with_name(
        f"{output.stem}.{updated_recipe_sha256}.reframe.tmp{output.suffix}"
    )
    temporary_sidecar = temporary_output.with_suffix(temporary_output.suffix + ".json")
    try:
        with EquirectangularSphericalStream(source) as stream:
            result = render_stream_shot(stream, reframed_camera, updated_recipe, temporary_output)
            technical_quality = validate_mp4_output(
                temporary_output,
                expected_width=updated_recipe.output_width,
                expected_height=updated_recipe.output_height,
                expected_fps=Fraction(
                    updated_recipe.frame_rate_num, updated_recipe.frame_rate_den
                ),
                expected_frames=result.frame_count,
                expected_has_audio=stream.has_audio,
                expected_recipe_sha256=updated_recipe_sha256,
                expected_output_sha256=result.sha256,
            )
            if technical_quality["status"] != "PASS":
                raise RuntimeError(
                    f"technical_qa failed for {shot_id}: {technical_quality['reasons']}"
                )
            quality = validate_stream_render(
                stream, reframed_camera, updated_recipe, temporary_output
            )
            if quality["status"] != "PASS":
                raise RuntimeError(f"visual_parity failed for {shot_id}: {quality}")

        sidecar = json.loads(temporary_sidecar.read_text(encoding="utf-8"))
        sidecar["package_render_recipe_sha256"] = updated_recipe_sha256
        temporary_sidecar.write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")

        registry = json.loads(representations_path.read_text(encoding="utf-8"))
        for item in registry["representations"]:
            if item["representation_id"] == shot.representation_id:
                item["sha256"] = result.sha256
                item["render_recipe_sha256"] = updated_recipe_sha256
        updated_shot = shot.model_copy(
            update={
                "virtual_camera_id": camera_id,
                "render_recipe_sha256": updated_recipe_sha256,
            }
        )
        bindings = {
            "schema": "uep.shot-media-map/1",
            "shots": [
                (updated_shot if value.shot_id == shot_id else value).model_dump(
                    mode="json", by_alias=True
                )
                for value in project.shots()
            ],
        }
        operation = {
            "schema": "uep.reframe-operation/1",
            "shot_id": shot_id,
            "revision": revision,
            "previous_camera_id": shot.virtual_camera_id,
            "camera_id": camera_id,
            "previous_camera": previous_camera,
            "camera": reframed_camera.model_dump(mode="json", by_alias=True),
            "previous_render_recipe_sha256": shot.render_recipe_sha256,
            "render_recipe_sha256": updated_recipe_sha256,
            "previous_recipe": recipe.model_dump(mode="json", by_alias=True),
            "recipe": updated_recipe.model_dump(mode="json", by_alias=True),
            "previous_output_sha256": representation.sha256,
            "output_sha256": result.sha256,
            "technical_quality": technical_quality,
            "visual_quality": quality,
        }

        managed_paths = (
            output,
            output_sidecar,
            representations_path,
            bindings_path,
            timeline_path,
            camera_path,
            recipe_path,
            operation_path,
            project.path / "receipts" / "validation.json",
            project.path / "receipts" / "proof_bundle.json",
        )
        backup_directory = Path(
            tempfile.mkdtemp(prefix=f".reframe_{shot_id}_{revision:04d}.", dir=operations_path)
        )
        try:
            backups = {}
            for index, path in enumerate(managed_paths):
                backup_path = backup_directory / f"{index:02d}.bak"
                if path.exists():
                    shutil.copy2(path, backup_path)
                    backups[path] = backup_path
                else:
                    backups[path] = None
        except BaseException:
            shutil.rmtree(backup_directory)
            raise
        try:
            project.save_virtual_camera(reframed_camera)
            project.save_render_recipe(updated_recipe)
            os.replace(temporary_output, output)
            os.replace(temporary_sidecar, output_sidecar)
            _write_json(representations_path, registry)
            _write_json(bindings_path, bindings)
            build_timeline(project)
            proof = validate_project(project)
            _require_passed_proof_gates(proof, "reframe")
            operation["proof_gates"] = proof["gates"]
            _write_json(operation_path, operation)
        except BaseException as original:
            rollback_errors = []
            for path, backup_path in backups.items():
                try:
                    _restore_reframe_path(path, backup_path)
                except BaseException as rollback_error:
                    rollback_errors.append((path, rollback_error))
            if rollback_errors:
                raise RollbackError(original, rollback_errors, backup_directory) from original
            shutil.rmtree(backup_directory)
            raise
        else:
            shutil.rmtree(backup_directory)
    finally:
        temporary_output.unlink(missing_ok=True)
        temporary_sidecar.unlink(missing_ok=True)

    return {
        "shot_id": shot_id,
        "camera_id": camera_id,
        "recipe_id": updated_recipe.recipe_id,
        "output": str(output),
        "sha256": result.sha256,
        "technical_quality": technical_quality,
        "quality": quality,
        "operation": str(operation_path),
    }


def three_way_merge_shots(baseline, local, remote) -> dict:
    baseline_by_id = {shot.shot_id: shot for shot in baseline}
    local_by_id = {shot.shot_id: shot for shot in local}
    remote_by_id = {shot.shot_id: shot for shot in remote}
    selected = {}
    for shot_id in sorted(set(baseline_by_id) | set(local_by_id) | set(remote_by_id)):
        base = baseline_by_id.get(shot_id)
        local_shot = local_by_id.get(shot_id)
        remote_shot = remote_by_id.get(shot_id)
        local_changed = local_shot != base
        remote_changed = remote_shot != base
        if local_changed and remote_changed:
            if local_shot == remote_shot:
                selected[shot_id] = local_shot
            elif local_shot is None or remote_shot is None:
                raise ValueError(f"DELETE_VS_MODIFY: {shot_id}")
            else:
                raise ValueError(f"CONFLICTING_SHOT_EDIT: {shot_id}")
        elif local_changed:
            selected[shot_id] = local_shot
        elif remote_changed:
            selected[shot_id] = remote_shot
        else:
            selected[shot_id] = base
    baseline_order = [shot.shot_id for shot in baseline]
    local_order = [shot.shot_id for shot in local]
    remote_order = [shot.shot_id for shot in remote]
    local_order_changed = local_order != baseline_order
    remote_order_changed = remote_order != baseline_order
    if local_order_changed and remote_order_changed and local_order != remote_order:
        raise ValueError("CONFLICTING_SHOT_ORDER")
    order = remote_order if remote_order_changed else local_order
    ordered_ids = [shot_id for shot_id in order if selected.get(shot_id) is not None]
    ordered_ids.extend(sorted(set(selected) - set(ordered_ids)))
    shots = [selected[shot_id] for shot_id in ordered_ids if selected[shot_id] is not None]
    return {"status": "PASS", "shots": shots}
