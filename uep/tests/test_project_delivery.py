import json
from fractions import Fraction

import opentimelineio as otio
import pytest

from uep.editing import build_shot_plan, render_shot
from uep.spatial import VirtualCamera, VirtualCameraKeyframe
from uep.synthetic import create_synthetic_video


def _mp4_project(tmp_path):
    from uep.project_delivery import create_project_from_shots

    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    camera = VirtualCamera(
        camera_id="vcam_mp4_gate",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5)],
    )
    plan = build_shot_plan(
        {"candidate_id": "candidate_mp4", "asset_id": "asset_001", "source_range_ns": [0, 400_000_000]},
        camera,
        Fraction(25),
        output_width=128,
        output_height=64,
    )
    shot = render_shot(source, camera, plan, tmp_path / "clip.mp4")
    return create_project_from_shots(tmp_path / "mp4-gates.uep", [shot], "MP4 Gates")


def test_real_rendered_shot_becomes_uep_and_nle_delivery(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    camera = VirtualCamera(
        camera_id="vcam_delivery",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5)],
    )
    plan = build_shot_plan(
        {
            "candidate_id": "candidate_001",
            "asset_id": "asset_001",
            "source_range_ns": [200_000_000, 800_000_000],
        },
        camera,
        Fraction(25),
        output_width=128,
        output_height=64,
    )
    shot = render_shot(source, camera, plan, tmp_path / "clip.mp4")

    from uep.project_delivery import create_project_from_shots, export_project_delivery

    project = create_project_from_shots(tmp_path / "delivery.uep", [shot], "Real Delivery")
    delivery = export_project_delivery(project, tmp_path / "exports")

    assert project.shots()[0].shot_id == plan.shot_id
    assert project.assets()[0].sha256 == shot["recipe"]["asset_sha256"]
    assert delivery["proof"]["gates"]["schema_integrity"] == "PASS"
    assert delivery["proof"]["gates"]["structural_roundtrip"] == "PASS"
    assert delivery["proof"]["gates"]["visual_parity"] == "PASS"
    assert delivery["proof"]["gates"]["host_verification"] == "UNCHECKED"
    assert set(delivery["exports"]) == {"premiere", "resolve"}
    for target in ("premiere", "resolve"):
        assert delivery["exports"][target]["path"].is_file()
        assert delivery["exports"][target]["receipt"]["overall"] == "PARTIAL"
    exported = otio.adapters.read_from_file(str(delivery["exports"]["premiere"]["path"]))
    assert [clip.name for clip in exported.find_clips()] == [plan.shot_id]


def test_mp4_visual_failure_sets_visual_parity_gate(tmp_path, monkeypatch):
    from uep.validation import validate_project

    project = _mp4_project(tmp_path)
    calls = []

    def failed_visual_validation(stream, camera, recipe, output_path):
        calls.append((stream.source_path, camera.camera_id, recipe.content_sha256(), output_path))
        return {
            "gate": "visual_parity",
            "status": "FAIL",
            "mean_absolute_error": 21.0,
            "threshold": 20.0,
        }

    monkeypatch.setattr("uep.validation.validate_stream_render", failed_visual_validation, raising=False)
    proof = validate_project(project)

    assert len(calls) == 1
    assert proof["gates"]["technical_qa"] == "PASS"
    assert proof["gates"]["visual_parity"] == "FAIL"
    assert proof["gates"]["perceptual_qa"] == "UNCHECKED"
    assert proof["gates"]["editorial_qa"] == "UNCHECKED"
    assert proof["gates"]["host_verification"] == "UNCHECKED"


def test_mp4_technical_failure_does_not_replace_visual_parity(tmp_path, monkeypatch):
    from uep.validation import validate_project

    project = _mp4_project(tmp_path)
    monkeypatch.setattr(
        "uep.validation.validate_mp4_output",
        lambda *args, **kwargs: {"status": "FAIL", "reasons": ["injected technical failure"]},
    )
    monkeypatch.setattr(
        "uep.validation.validate_stream_render",
        lambda *args: {
            "gate": "visual_parity",
            "status": "PASS",
            "mean_absolute_error": 1.0,
            "threshold": 20.0,
        },
        raising=False,
    )

    proof = validate_project(project)

    assert proof["gates"]["technical_qa"] == "FAIL"
    assert proof["gates"]["visual_parity"] == "PASS"


@pytest.mark.parametrize(
    ("status", "expected_gate"),
    [("PASS", "PASS"), ("WARNING", "WARNING"), ("FAIL", "FAIL")],
)
def test_project_validation_aggregates_sidecar_perceptual_qa(tmp_path, status, expected_gate):
    from uep.validation import _path_from_uri, validate_project

    project = _mp4_project(tmp_path)
    representation = next(iter(project.representations().values()))
    output = _path_from_uri(representation.uri)
    sidecar_path = output.with_suffix(output.suffix + ".json")
    sidecar = json.loads(sidecar_path.read_text())
    sidecar["perceptual_qa"] = {
        "status": status,
        "sharpness": {
            "status": "WARNING" if status == "WARNING" else "PASS",
            "minimum": 0.0 if status == "WARNING" else 10.0,
            "mean": 0.0 if status == "WARNING" else 10.0,
            "threshold": 1.0,
        },
        "motion": {"status": "FAIL" if status == "FAIL" else "PASS", "max_angular_speed_rad_s": 8.0 if status == "FAIL" else 0.0},
        "completeness": {"status": "PASS", "min_subject_completeness": 1.0},
        "delivery_blocking": status == "FAIL",
    }
    sidecar_path.write_text(json.dumps(sidecar))

    proof = validate_project(project)

    assert proof["gates"]["perceptual_qa"] == expected_gate
    assert proof["gates"]["technical_qa"] == "PASS"
    assert proof["gates"]["visual_parity"] == "PASS"
    assert proof["gates"]["editorial_qa"] == "UNCHECKED"
    assert proof["perceptual_metrics"][0]["shot_id"] == project.shots()[0].shot_id


def test_project_validation_does_not_pass_perceptual_qa_without_metrics(tmp_path):
    from uep.validation import _path_from_uri, validate_project

    project = _mp4_project(tmp_path)
    representation = next(iter(project.representations().values()))
    output = _path_from_uri(representation.uri)
    sidecar_path = output.with_suffix(output.suffix + ".json")
    sidecar = json.loads(sidecar_path.read_text())
    sidecar["perceptual_qa"] = {"status": "PASS"}
    sidecar_path.write_text(json.dumps(sidecar))

    proof = validate_project(project)

    assert proof["gates"]["perceptual_qa"] == "UNCHECKED"
    assert proof["gates"]["editorial_qa"] == "UNCHECKED"


def test_validate_project_reuses_current_shot_measurements_without_redoing_media(tmp_path, monkeypatch):
    from uep.validation import validate_project

    project = _mp4_project(tmp_path)
    baseline = validate_project(project)
    shot_id = project.shots()[0].shot_id
    measured = {
        "shot_id": shot_id,
        "quality": {
            "status": "PASS",
            "technical": baseline["technical_metrics"][0],
            "visual": baseline["visual_metrics"][0],
            "perceptual": {"status": "UNCHECKED"},
        },
    }

    def unexpected_media_validation(*args, **kwargs):
        raise AssertionError("media validation must be reused from current shot measurements")

    monkeypatch.setattr("uep.validation.validate_mp4_output", unexpected_media_validation)
    monkeypatch.setattr("uep.validation.validate_stream_render", unexpected_media_validation)
    proof = validate_project(project, measured_shots=[measured])

    assert proof["gates"]["technical_qa"] == "PASS"
    assert proof["gates"]["visual_parity"] == "PASS"
    assert proof["technical_metrics"][0]["shot_id"] == shot_id
    assert proof["visual_metrics"][0]["shot_id"] == shot_id
