import math
from fractions import Fraction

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
