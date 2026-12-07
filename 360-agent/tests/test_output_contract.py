from fractions import Fraction

from agent360.jobs import JobManifest, OutputTarget
from uep.editing import build_shot_plan, render_shot
from uep.spatial import VirtualCamera, VirtualCameraKeyframe
from uep.synthetic import create_synthetic_video


def test_output_dimensions_follow_aspect_ratio():
    from agent360.job_executor import output_dimensions

    assert output_dimensions(OutputTarget(aspect_ratio="16:9")) == (1920, 1080)
    assert output_dimensions(OutputTarget(aspect_ratio="9:16")) == (1080, 1920)


def _rendered_shot(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    camera = VirtualCamera(
        camera_id="vcam_output",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5)],
    )
    plan = build_shot_plan(
        {"candidate_id": "candidate_001", "asset_id": "asset_001", "source_range_ns": [200_000_000, 800_000_000]},
        camera,
        Fraction(25),
        output_width=128,
        output_height=64,
    )
    return render_shot(source, camera, plan, tmp_path / "clip.mp4")


def _job(output):
    return JobManifest(job_id="job_output", source_directory="/tmp/source", task="test", output=output)


def test_finalize_delivery_honors_clip_and_reel_switches(tmp_path):
    from agent360.job_executor import finalize_delivery

    shot = _rendered_shot(tmp_path)
    result = finalize_delivery(
        _job(OutputTarget(individual_clips=False, highlight_reel=True)),
        tmp_path / "reel-only",
        [shot],
        [],
    )

    kinds = {artifact.kind for artifact in result["artifacts"]}
    assert "mp4" in kinds
    assert all(artifact.artifact_id != shot["shot_id"] for artifact in result["artifacts"])
    assert (tmp_path / "reel-only" / "highlight_reel.mp4").is_file()


def test_finalize_delivery_adds_professional_project_without_reel(tmp_path):
    from agent360.job_executor import finalize_delivery

    shot = _rendered_shot(tmp_path)
    result = finalize_delivery(
        _job(OutputTarget(individual_clips=True, highlight_reel=False, include_uep=True)),
        tmp_path / "project-only",
        [shot],
        [],
    )

    artifacts = {artifact.kind: artifact for artifact in result["artifacts"]}
    assert "highlight_reel" not in {artifact.artifact_id for artifact in result["artifacts"]}
    assert {"uep_project", "premiere_xml", "resolve_otio", "proof_bundle"} <= set(artifacts)
    assert (tmp_path / "project-only" / "project.uep" / "manifest.json").is_file()
    assert result["status"] == "DELIVERED"


def test_finalize_delivery_blocks_perceptual_qa_failure_with_metrics(tmp_path, monkeypatch):
    from agent360 import job_executor

    shot = _rendered_shot(tmp_path)
    proof = {
        "gates": {
            "schema_integrity": "PASS",
            "structural_roundtrip": "PASS",
            "technical_qa": "PASS",
            "visual_parity": "PASS",
            "perceptual_qa": "FAIL",
        },
        "perceptual_metrics": [{"shot_id": shot["shot_id"], "status": "FAIL"}],
        "perceptual_warnings": [],
    }
    monkeypatch.setattr(job_executor, "validate_project", lambda project: proof)

    result = job_executor.finalize_delivery(
        _job(OutputTarget(individual_clips=True, highlight_reel=False)),
        tmp_path / "perceptual-failure",
        [shot],
        [],
    )

    assert result["status"] == "PARTIAL"
    receipt = (tmp_path / "perceptual-failure" / "delivery.json").read_text()
    assert '"status": "FAIL"' in receipt


def test_finalize_delivery_blocks_perceptual_fail_without_metrics(tmp_path, monkeypatch):
    from agent360 import job_executor

    shot = _rendered_shot(tmp_path)
    proof = {
        "gates": {
            "schema_integrity": "PASS",
            "structural_roundtrip": "PASS",
            "technical_qa": "PASS",
            "visual_parity": "PASS",
            "perceptual_qa": "FAIL",
        },
        "perceptual_metrics": [],
        "perceptual_warnings": [],
    }
    monkeypatch.setattr(job_executor, "validate_project", lambda project: proof)

    result = job_executor.finalize_delivery(
        _job(OutputTarget(individual_clips=True, highlight_reel=False)),
        tmp_path / "perceptual-fail-empty",
        [shot],
        [],
    )

    assert result["status"] == "PARTIAL"
    receipt = (tmp_path / "perceptual-fail-empty" / "delivery.json").read_text()
    assert '"status": "FAIL"' in receipt
