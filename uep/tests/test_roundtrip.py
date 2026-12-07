import json
import math
from fractions import Fraction
from pathlib import Path

import opentimelineio as otio
import pytest
from typer.testing import CliRunner

from uep.cli import app
from uep.delivery import export_project
from uep.editing import build_shot_plan, render_shot
from uep.project_delivery import create_project_from_shots
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler
from uep.synthetic import create_synthetic_video
from uep.validation import validate_project


def _project_with_two_shots(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    camera = VirtualCamera(
        camera_id="vcam_roundtrip",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5)],
    )
    shots = []
    for index, source_range in enumerate(((0, 400_000_000), (400_000_000, 800_000_000)), start=1):
        plan = build_shot_plan(
            {
                "candidate_id": f"candidate_{index:04d}",
                "asset_id": "asset_001",
                "source_range_ns": source_range,
            },
            camera,
            Fraction(25),
            output_width=128,
            output_height=64,
        )
        shots.append(render_shot(source, camera, plan, tmp_path / f"clip_{index}.mp4"))
    return create_project_from_shots(tmp_path / "roundtrip.uep", shots, "Roundtrip")


def _different_camera():
    return VirtualCamera(
        camera_id="vcam_reframe_failure",
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=math.pi / 2).tolist(),
                hfov_rad=1.2,
            )
        ],
    )


def _assert_reframe_failure_preserved_project(project, shot, output, before, binding_before):
    assert output.read_bytes() == before
    assert next(value for value in project.shots() if value.shot_id == shot.shot_id).model_dump() == binding_before
    assert not list(output.parent.glob(f"{output.stem}.*.reframe.tmp.mp4*"))


def _project_file_tree(project):
    return {
        str(path.relative_to(project.path)): path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file()
    }


def test_readback_reorder_trim_and_reframe_preserves_other_shot(tmp_path):
    project = _project_with_two_shots(tmp_path)
    exported = tmp_path / "premiere.xml"
    export_project(project, "premiere", exported)
    timeline = otio.adapters.read_from_file(str(exported))
    clips = list(timeline.tracks[0])
    trimmed = clips[1]
    rate = trimmed.source_range.start_time.rate
    trimmed.source_range = otio.opentime.TimeRange(
        start_time=otio.opentime.RationalTime(trimmed.source_range.start_time.value + 1, rate),
        duration=otio.opentime.RationalTime(trimmed.source_range.duration.value - 2, rate),
    )
    timeline.tracks[0][:] = [trimmed, clips[0]]
    modified = tmp_path / "premiere_modified.xml"
    otio.adapters.write_to_file(timeline, str(modified), adapter_name="fcp_xml")
    untouched_id = clips[0].name
    untouched_before = next(shot for shot in project.shots() if shot.shot_id == untouched_id).model_dump()
    untouched_hash = project.representations()[f"representation_{untouched_id}"].sha256

    from uep.roundtrip import readback_timeline, reframe_project_shot

    report = readback_timeline(project, "premiere", modified, apply=True)

    assert report["status"] == "PASS"
    assert {operation["type"] for operation in report["operations"]} == {"REORDERED", "TRIMMED"}
    assert [shot.shot_id for shot in project.shots()] == [trimmed.name, untouched_id]
    reframed = project.shots()[0]
    assert reframed.source_range_ns == (440_000_000, 760_000_000)
    camera = VirtualCamera(
        camera_id="vcam_reframed",
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=math.pi / 2).tolist(),
                hfov_rad=1.2,
            )
        ],
    )
    previous_reframed_hash = project.representations()[f"representation_{reframed.shot_id}"].sha256
    result = reframe_project_shot(project, reframed.shot_id, camera)

    assert result["sha256"] != previous_reframed_hash
    assert next(shot for shot in project.shots() if shot.shot_id == untouched_id).model_dump() == untouched_before
    assert project.representations()[f"representation_{untouched_id}"].sha256 == untouched_hash
    assert [shot.shot_id for shot in project.shots()] == [reframed.shot_id, untouched_id]
    proof = validate_project(project)
    assert proof["gates"]["schema_integrity"] == "PASS"
    assert proof["gates"]["structural_roundtrip"] == "PASS"
    receipts = list((project.path / "operations").glob(f"reframe_{reframed.shot_id}_*.json"))
    assert len(receipts) == 1
    operation = json.loads(receipts[0].read_text(encoding="utf-8"))
    assert operation["previous_camera_id"] == reframed.virtual_camera_id
    assert operation["camera_id"] == result["camera_id"]
    assert operation["previous_render_recipe_sha256"] == reframed.render_recipe_sha256
    assert operation["render_recipe_sha256"] != reframed.render_recipe_sha256
    assert operation["previous_output_sha256"] == previous_reframed_hash
    assert operation["output_sha256"] == result["sha256"]


def test_failed_reframe_preserves_original_movie_and_bindings(tmp_path, monkeypatch):
    from uep.roundtrip import reframe_project_shot
    from uep.validation import _path_from_uri

    project = _project_with_two_shots(tmp_path)
    shot = project.shots()[0]
    representation_before = project.representations()[shot.representation_id].model_dump()
    output = Path(_path_from_uri(project.representations()[shot.representation_id].uri))
    before = output.read_bytes()
    sidecar_before = output.with_suffix(output.suffix + ".json").read_bytes()
    binding_before = shot.model_dump()
    cameras_before = sorted(path.name for path in (project.path / "spatial" / "virtual_cameras").glob("*.json"))
    recipes_before = sorted(path.name for path in (project.path / "spatial" / "render_recipes").glob("*.json"))

    def fail_render(stream, camera, recipe, output_path):
        output_path.write_bytes(b"injected render damage")
        raise RuntimeError("injected")

    monkeypatch.setattr("uep.roundtrip.render_stream_shot", fail_render)
    with pytest.raises(RuntimeError, match="injected"):
        reframe_project_shot(project, shot.shot_id, _different_camera())

    _assert_reframe_failure_preserved_project(project, shot, output, before, binding_before)
    assert output.with_suffix(output.suffix + ".json").read_bytes() == sidecar_before
    assert project.representations()[shot.representation_id].model_dump() == representation_before
    assert sorted(path.name for path in (project.path / "spatial" / "virtual_cameras").glob("*.json")) == cameras_before
    assert sorted(path.name for path in (project.path / "spatial" / "render_recipes").glob("*.json")) == recipes_before


@pytest.mark.parametrize("failed_gate", ["technical_qa", "visual_parity"])
def test_reframe_qa_failure_preserves_original_movie_and_bindings(tmp_path, monkeypatch, failed_gate):
    from uep.roundtrip import reframe_project_shot
    from uep.validation import _path_from_uri

    project = _project_with_two_shots(tmp_path)
    shot = project.shots()[0]
    output = Path(_path_from_uri(project.representations()[shot.representation_id].uri))
    before = output.read_bytes()
    binding_before = shot.model_dump()
    if failed_gate == "technical_qa":
        monkeypatch.setattr(
            "uep.roundtrip.validate_mp4_output",
            lambda *args, **kwargs: {"status": "FAIL", "reasons": ["injected"]},
            raising=False,
        )
    else:
        monkeypatch.setattr(
            "uep.roundtrip.validate_stream_render",
            lambda *args: {"gate": "visual_parity", "status": "FAIL", "mean_absolute_error": 21.0, "threshold": 20.0},
        )

    with pytest.raises(RuntimeError, match=failed_gate):
        reframe_project_shot(project, shot.shot_id, _different_camera())

    _assert_reframe_failure_preserved_project(project, shot, output, before, binding_before)


@pytest.mark.parametrize(
    "failure_point", ["second_replace", "shot_binding", "timeline", "receipt"]
)
def test_reframe_commit_failure_restores_complete_project(tmp_path, monkeypatch, failure_point):
    import uep.roundtrip as roundtrip
    from uep.validation import _path_from_uri

    project = _project_with_two_shots(tmp_path)
    shot = project.shots()[0]
    output = Path(_path_from_uri(project.representations()[shot.representation_id].uri))
    sidecar = output.with_suffix(output.suffix + ".json")
    output_before = output.read_bytes()
    sidecar_before = sidecar.read_bytes()
    project_before = _project_file_tree(project)

    if failure_point == "second_replace":
        real_replace = roundtrip.os.replace
        replace_calls = 0

        def fail_second_replace(source, destination):
            nonlocal replace_calls
            replace_calls += 1
            if replace_calls == 2:
                raise RuntimeError("injected second_replace")
            return real_replace(source, destination)

        monkeypatch.setattr(roundtrip.os, "replace", fail_second_replace)
    elif failure_point == "timeline":
        real_build_timeline = roundtrip.build_timeline

        def fail_timeline(project):
            real_build_timeline(project)
            raise RuntimeError("injected timeline")

        monkeypatch.setattr(roundtrip, "build_timeline", fail_timeline)
    else:
        real_write_json = roundtrip._write_json
        failed_name = "shot_media_map.json" if failure_point == "shot_binding" else None

        def fail_write_json(path, value):
            real_write_json(path, value)
            if (failed_name and path.name == failed_name) or (
                failure_point == "receipt" and path.name.startswith("reframe_")
            ):
                raise RuntimeError(f"injected {failure_point}")

        monkeypatch.setattr(roundtrip, "_write_json", fail_write_json)

    with pytest.raises(RuntimeError, match=f"injected {failure_point}"):
        roundtrip.reframe_project_shot(project, shot.shot_id, _different_camera())

    assert output.read_bytes() == output_before
    assert sidecar.read_bytes() == sidecar_before
    assert _project_file_tree(project) == project_before
    assert not list(output.parent.glob(f"{output.stem}.*.reframe.tmp.mp4*"))


def test_reframe_rollback_error_preserves_backups_and_restores_remaining_paths(
    tmp_path, monkeypatch
):
    import uep.roundtrip as roundtrip
    from uep.validation import _path_from_uri

    project = _project_with_two_shots(tmp_path)
    shot = project.shots()[0]
    output = Path(_path_from_uri(project.representations()[shot.representation_id].uri))
    sidecar = output.with_suffix(output.suffix + ".json")
    output_before = output.read_bytes()
    sidecar_before = sidecar.read_bytes()
    project_before = _project_file_tree(project)
    real_replace = roundtrip.os.replace
    replace_calls = 0

    def fail_commit_and_first_restore(source, destination):
        nonlocal replace_calls
        replace_calls += 1
        if replace_calls == 2:
            raise RuntimeError("injected second_replace")
        if replace_calls == 3:
            raise OSError("injected rollback_replace")
        return real_replace(source, destination)

    monkeypatch.setattr(roundtrip.os, "replace", fail_commit_and_first_restore)
    with pytest.raises(Exception) as caught:
        roundtrip.reframe_project_shot(project, shot.shot_id, _different_camera())

    error = caught.value
    assert "injected second_replace" in str(error)
    assert "injected rollback_replace" in str(error)
    assert "injected second_replace" in str(error.original)
    assert str(output) in str(error)
    assert len(error.errors) == 1
    assert error.errors[0][0] == output
    assert "injected second_replace" in str(error.__cause__)
    backup_directory = Path(error.backup_directory)
    assert backup_directory.is_dir()
    assert any(backup_directory.iterdir())

    assert output.read_bytes() != output_before
    assert sidecar.read_bytes() == sidecar_before
    project_after = _project_file_tree(project)
    backup_prefix = str(backup_directory.relative_to(project.path)) + "/"
    assert {
        name: contents
        for name, contents in project_after.items()
        if not name.startswith(backup_prefix)
    } == project_before


def test_repeat_reframe_preserves_prior_versions_and_receipt_history(tmp_path):
    from uep.roundtrip import reframe_project_shot

    project = _project_with_two_shots(tmp_path)
    shot_id = project.shots()[0].shot_id
    first_camera = _different_camera()
    first = reframe_project_shot(project, shot_id, first_camera)
    first_operation = json.loads(Path(first["operation"]).read_text(encoding="utf-8"))
    first_camera_path = project.path / "spatial" / "virtual_cameras" / f"{first['camera_id']}.json"
    first_recipe_path = project.path / "spatial" / "render_recipes" / f"{first['recipe_id']}.json"
    first_camera_bytes = first_camera_path.read_bytes()
    first_recipe_bytes = first_recipe_path.read_bytes()
    second_camera = VirtualCamera(
        camera_id=first_camera.camera_id,
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=math.pi).tolist(),
                hfov_rad=0.9,
            )
        ],
    )

    second = reframe_project_shot(project, shot_id, second_camera)

    second_operation = json.loads(Path(second["operation"]).read_text(encoding="utf-8"))
    assert second_operation["previous_camera"] == json.loads(first_camera_bytes)
    assert second_operation["previous_recipe"] == json.loads(first_recipe_bytes)
    assert second["camera_id"] != first["camera_id"]
    assert second["recipe_id"] != first["recipe_id"]
    assert first_camera_path.read_bytes() == first_camera_bytes
    assert first_recipe_path.read_bytes() == first_recipe_bytes
    assert second_operation["previous_camera_id"] == first["camera_id"]
    assert second_operation["previous_render_recipe_sha256"] == first_operation["render_recipe_sha256"]
    assert second_operation["previous_output_sha256"] == first["sha256"]
    assert len(list((project.path / "operations").glob(f"reframe_{shot_id}_*.json"))) == 2
    proof = validate_project(project)
    assert proof["gates"]["technical_qa"] == "PASS"
    assert proof["gates"]["visual_parity"] == "PASS"


def test_readback_apply_rolls_back_when_post_validation_fails(tmp_path, monkeypatch):
    from uep.roundtrip import readback_timeline

    project = _project_with_two_shots(tmp_path)
    exported = tmp_path / "premiere.xml"
    export_project(project, "premiere", exported)
    timeline = otio.adapters.read_from_file(str(exported))
    del timeline.tracks[0][0]
    modified = tmp_path / "premiere_deleted.xml"
    otio.adapters.write_to_file(timeline, str(modified), adapter_name="fcp_xml")
    managed = [
        project.path / "bindings" / "shot_media_map.json",
        project.path / "timelines" / "main.otio",
        project.path / "receipts" / "validation.json",
        project.path / "receipts" / "proof_bundle.json",
    ]
    before = {path: path.read_bytes() if path.exists() else None for path in managed}

    monkeypatch.setattr(
        "uep.roundtrip.validate_project",
        lambda project: (_ for _ in ()).throw(RuntimeError("post-validation failed")),
    )
    with pytest.raises(RuntimeError, match="post-validation"):
        readback_timeline(project, "premiere", modified, apply=True)

    assert {
        path: path.read_bytes() if path.exists() else None for path in managed
    } == before


def test_readback_rejects_unmapped_added_clip_without_modifying_project(tmp_path):
    project = _project_with_two_shots(tmp_path)
    exported = tmp_path / "premiere.xml"
    export_project(project, "premiere", exported)
    timeline = otio.adapters.read_from_file(str(exported))
    added = list(timeline.tracks[0])[0].clone()
    added.name = "unmapped_shot"
    timeline.tracks[0].append(added)
    modified = tmp_path / "premiere_added.xml"
    otio.adapters.write_to_file(timeline, str(modified), adapter_name="fcp_xml")
    before = [shot.model_dump() for shot in project.shots()]

    from uep.roundtrip import readback_timeline

    with pytest.raises(ValueError, match="unmapped"):
        readback_timeline(project, "premiere", modified, apply=True)
    assert [shot.model_dump() for shot in project.shots()] == before


def test_reframe_cli_accepts_a_virtual_camera(tmp_path):
    project = _project_with_two_shots(tmp_path)
    shot_id = project.shots()[0].shot_id
    camera = VirtualCamera(
        camera_id="vcam_cli_reframe",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.1)],
    )
    camera_path = tmp_path / "camera.json"
    camera_path.write_text(camera.model_dump_json(by_alias=True))

    result = CliRunner().invoke(app, ["reframe", str(project.path), shot_id, "--camera", str(camera_path)])

    assert result.exit_code == 0, result.stdout
    assert f'"shot_id": "{shot_id}"' in result.stdout


def test_readback_delete_is_applied_without_restoring_user_edit(tmp_path):
    project = _project_with_two_shots(tmp_path)
    exported = tmp_path / "premiere.xml"
    export_project(project, "premiere", exported)
    timeline = otio.adapters.read_from_file(str(exported))
    deleted_id = list(timeline.tracks[0])[0].name
    del timeline.tracks[0][0]
    modified = tmp_path / "premiere_deleted.xml"
    otio.adapters.write_to_file(timeline, str(modified), adapter_name="fcp_xml")

    from uep.roundtrip import readback_timeline

    report = readback_timeline(project, "premiere", modified, apply=True)

    assert report["status"] == "PASS"
    assert {operation["type"] for operation in report["operations"]} == {"DELETED", "REORDERED"}
    assert deleted_id not in {shot.shot_id for shot in project.shots()}


def test_readback_rejects_additional_track_without_flattening(tmp_path):
    project = _project_with_two_shots(tmp_path)
    exported = tmp_path / "premiere.xml"
    export_project(project, "premiere", exported)
    timeline = otio.adapters.read_from_file(str(exported))
    added_track = otio.schema.Track(name="V2", kind=otio.schema.TrackKind.Video)
    added_track.append(list(timeline.tracks[0])[0].clone())
    timeline.tracks.append(added_track)
    modified = tmp_path / "premiere_added_track.xml"
    otio.adapters.write_to_file(timeline, str(modified), adapter_name="fcp_xml")
    before = [shot.model_dump() for shot in project.shots()]

    from uep.roundtrip import readback_timeline

    with pytest.raises(ValueError, match="UNSUPPORTED_TRACKS"):
        readback_timeline(project, "premiere", modified, apply=True)
    assert [shot.model_dump() for shot in project.shots()] == before


def test_readback_rejects_media_binding_change(tmp_path):
    project = _project_with_two_shots(tmp_path)
    exported = tmp_path / "premiere.xml"
    export_project(project, "premiere", exported)
    timeline = otio.adapters.read_from_file(str(exported))
    list(timeline.tracks[0])[0].media_reference.target_url = (tmp_path / "other.mp4").as_uri()
    modified = tmp_path / "premiere_relinked.xml"
    otio.adapters.write_to_file(timeline, str(modified), adapter_name="fcp_xml")
    before = [shot.model_dump() for shot in project.shots()]

    from uep.roundtrip import readback_timeline

    with pytest.raises(ValueError, match="MEDIA_BINDING_CHANGED"):
        readback_timeline(project, "premiere", modified, apply=True)
    assert [shot.model_dump() for shot in project.shots()] == before


def test_readback_relinks_renamed_clip_by_shot_metadata_or_media_binding(tmp_path):
    project = _project_with_two_shots(tmp_path)
    exported = tmp_path / "premiere.xml"
    export_project(project, "premiere", exported)
    timeline = otio.adapters.read_from_file(str(exported))
    expected_id = list(timeline.tracks[0])[0].name
    list(timeline.tracks[0])[0].name = "user_renamed_clip"
    modified = tmp_path / "premiere_renamed.xml"
    otio.adapters.write_to_file(timeline, str(modified), adapter_name="fcp_xml")

    from uep.roundtrip import readback_timeline

    report = readback_timeline(project, "premiere", modified, apply=True)

    assert report["status"] == "PASS"
    assert project.shots()[0].shot_id == expected_id


def test_reframe_proof_gate_failure_preserves_original_movie_and_bindings(tmp_path, monkeypatch):
    import uep.roundtrip as roundtrip
    from uep.validation import _path_from_uri

    project = _project_with_two_shots(tmp_path)
    shot = project.shots()[0]
    output = Path(_path_from_uri(project.representations()[shot.representation_id].uri))
    before = output.read_bytes()
    binding_before = shot.model_dump()
    proof = {"gates": {gate: "PASS" for gate in roundtrip._DELIVERY_PROOF_GATES}}
    proof["gates"]["perceptual_qa"] = "FAIL"
    monkeypatch.setattr(roundtrip, "validate_project", lambda project: proof)

    with pytest.raises(ValueError, match="reframe proof gates failed: perceptual_qa"):
        roundtrip.reframe_project_shot(project, shot.shot_id, _different_camera())

    _assert_reframe_failure_preserved_project(project, shot, output, before, binding_before)
    assert not list((project.path / "operations").glob(f"reframe_{shot.shot_id}_*.json"))


def test_readback_apply_rolls_back_when_proof_gate_fails(tmp_path, monkeypatch):
    import uep.roundtrip as roundtrip
    from uep.roundtrip import readback_timeline

    project = _project_with_two_shots(tmp_path)
    exported = tmp_path / "premiere.xml"
    export_project(project, "premiere", exported)
    timeline = otio.adapters.read_from_file(str(exported))
    del timeline.tracks[0][0]
    modified = tmp_path / "premiere_deleted.xml"
    otio.adapters.write_to_file(timeline, str(modified), adapter_name="fcp_xml")
    managed = [
        project.path / "bindings" / "shot_media_map.json",
        project.path / "operations" / "edit_operations.jsonl",
        project.path / "timelines" / "main.otio",
        project.path / "receipts" / "validation.json",
        project.path / "receipts" / "proof_bundle.json",
    ]
    report_path = project.path / "receipts" / "readback_premiere.json"
    previous_report = {"schema": "uep.readback-report/1", "marker": "previous"}
    report_path.write_text(json.dumps(previous_report), encoding="utf-8")
    before = {path: path.read_bytes() if path.exists() else None for path in managed}
    proof = {"gates": {gate: "PASS" for gate in roundtrip._DELIVERY_PROOF_GATES}}
    proof["gates"]["visual_parity"] = "FAIL"
    monkeypatch.setattr(roundtrip, "validate_project", lambda project: proof)

    with pytest.raises(ValueError, match="readback proof gates failed: visual_parity"):
        readback_timeline(project, "premiere", modified, apply=True)

    assert {
        path: path.read_bytes() if path.exists() else None for path in managed
    } == before
    assert json.loads(report_path.read_text(encoding="utf-8")) == previous_report
