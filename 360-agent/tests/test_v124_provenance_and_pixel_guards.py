"""VID-171/172/173: provenance on synthesized candidates, fail-closed pixel verification, proxies vs. defects."""

from __future__ import annotations

import subprocess
from pathlib import Path

import imageio_ffmpeg
import pytest

from agent360.director_v2.production_bridge import _synthesize_candidate_from_rendered_shot
from agent360.eval_v2.director_benchmarks import build_e01_e16_positive_negative_corpus
from agent360.qa import evaluate_film_critic_l4, verify_rendered_mp4_pixels, verify_rendered_sequence_pixels
from agent360.v2.recipes import ViewpointRecipe
from uep.synthetic import create_synthetic_video


def _good_mp4(tmp_path: Path, name: str = "good.mp4") -> Path:
    path = tmp_path / name
    create_synthetic_video(path, width=160, height=80, frame_rate=10, duration_ns=800_000_000)
    return path


def _black_mp4(tmp_path: Path) -> Path:
    path = tmp_path / "black.mp4"
    subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "color=c=black:s=128x72:r=10:d=0.6",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )
    return path


class _HumanWideCandidate:
    """Duck-typed candidate: human subject under a wide rectilinear viewpoint."""

    def __init__(self, *, pitch_deg: float = 0.0) -> None:
        self.shot_id = "c1"
        self.subject_ids = ["person"]
        self.categories = ["emotion"]
        self.framing_recipe = ViewpointRecipe(
            recipe_id="vp_c1", viewpoint_type="subject_view", direction_xyz=(0.0, 0.0, 1.0),
            yaw_deg=0.0, pitch_deg=pitch_deg, hfov_deg=110.0, vfov_deg=70.0,
            ifov_rad_per_px=0.001, effective_sampling_ratio=1.0, aspect_ratio="16:9",
            projection_mode="rectilinear",
        )


def test_vid171_synthesized_candidate_marks_defaults_and_measurements(tmp_path: Path) -> None:
    legacy = {"shot_id": "s1", "engine": "SPATIAL", "camera": {"keyframes": [{"media_time_ns": 0, "hfov_rad": 1.2}]}}
    cand = _synthesize_candidate_from_rendered_shot(legacy, 0)
    prov = cand.field_provenance
    assert prov["event_value"] == "DEFAULTED"
    assert prov["shot_quality"] == "DEFAULTED"
    assert prov["shot_roles"] == "DEFAULTED"  # ESTABLISHING by list position, not observed structure
    assert prov["information_complexity"] == "DEFAULTED"
    assert prov["motion_energy"] == "DEFAULTED"
    assert prov["framing_recipe"] == "MEASURED"
    assert prov["motion_recipe"] == "MEASURED"
    assert cand.shot_roles == ["ESTABLISHING"]

    # Values carried by the rendered-shot record: the planner's provenance is
    # kept when declared; otherwise the origin is honestly UNKNOWN.
    inherited = dict(legacy, shot_id="s2", event_value=61.0, shot_quality=70.0,
                     provenance={"event_value": "MODEL_INFERRED"})
    cand2 = _synthesize_candidate_from_rendered_shot(inherited, 1)
    assert cand2.event_value == 61.0 and cand2.field_provenance["event_value"] == "MODEL_INFERRED"
    assert cand2.field_provenance["shot_quality"] == "UNKNOWN"
    assert cand2.shot_roles == ["PEAK"]  # spatial engine names the middle slot PEAK

    # A real rendered output turns dynamics into measured values.
    measured = dict(legacy, shot_id="s3", output=str(_good_mp4(tmp_path)))
    cand3 = _synthesize_candidate_from_rendered_shot(measured, 2)
    assert cand3.field_provenance["information_complexity"] == "MEASURED"
    assert cand3.field_provenance["motion_energy"] == "MEASURED"


def test_vid171_cannot_pass_on_defaulted_evidence() -> None:
    corpus = build_e01_e16_positive_negative_corpus()["E01"]
    shots = [corpus["pool"][0]]
    baseline = evaluate_film_critic_l4(shots, corpus["brief"])
    assert "E17" not in baseline.all_error_codes

    defaulted = [shots[0].model_copy(update={"field_provenance": {"event_value": "DEFAULTED"}})]
    report = evaluate_film_critic_l4(defaulted, corpus["brief"])
    assert "E17" in report.all_error_codes
    assert report.verdict in ("PASS_WITH_GAP", "FAIL")
    assert defaulted[0].shot_id in {sid for f in report.l4_findings if f.code == "E17" for sid in f.shot_ids}

    measured = [shots[0].model_copy(update={"field_provenance": {"event_value": "MEASURED"}})]
    assert "E17" not in evaluate_film_critic_l4(measured, corpus["brief"]).all_error_codes


def test_vid172_empty_sequence_fails_closed() -> None:
    report = verify_rendered_sequence_pixels([])
    assert report.verdict == "FAIL"
    assert report.has_technical_hard_error is True
    assert report.flagged_shot_ids == ["sequence"]
    assert report.shot_reports[0].measured_defects == ["no_rendered_shots"]


def test_vid172_undecodable_output_is_a_hard_error(tmp_path: Path) -> None:
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video at all" * 64)
    report = verify_rendered_sequence_pixels([{"shot_id": "s9", "output": str(broken)}])
    assert report.verdict == "FAIL"
    assert report.shot_reports[0].measured_defects == ["corrupt_or_unreadable_render"]
    missing = verify_rendered_sequence_pixels([{"shot_id": "s10", "output": ""}])
    assert missing.verdict == "FAIL"


def test_vid173_black_frames_are_measured_defects_and_fail(tmp_path: Path) -> None:
    report = verify_rendered_mp4_pixels(_black_mp4(tmp_path), shot_id="black")
    assert report.verdict == "FAIL"
    assert "corrupt_black_frames" in report.measured_defects
    assert report.proxy_risks == []


def test_vid173_proxy_risks_never_fail_a_measured_clean_shot(tmp_path: Path) -> None:
    good = _good_mp4(tmp_path)
    wide = verify_rendered_mp4_pixels(good, shot_id="wide", candidate=_HumanWideCandidate())
    assert wide.measured_defects == []
    assert wide.proxy_risks == ["edge_human_distortion"]
    assert wide.verdict == "PASS_WITH_GAP"

    nadir = verify_rendered_mp4_pixels(good, shot_id="nadir", candidate=_HumanWideCandidate(pitch_deg=-60.0))
    assert nadir.measured_defects == []
    assert "nadir_selfie_stick_intrusion" in nadir.proxy_risks
    assert nadir.nadir_intrusion_detected is True
    assert nadir.verdict == "PASS_WITH_GAP"

    seq = verify_rendered_sequence_pixels([{"shot_id": "nadir", "output": str(good)}],
                                          candidates_by_id={"nadir": _HumanWideCandidate(pitch_deg=-60.0)})
    assert seq.verdict == "PASS_WITH_GAP"
    assert seq.has_technical_hard_error is False


@pytest.mark.parametrize("prov_value", ["MEASURED", "MODEL_INFERRED", "USER_DECLARED", "DEFAULTED", "UNKNOWN"])
def test_vid171_field_provenance_vocabulary_is_closed(prov_value: str) -> None:
    from agent360.v2.contracts import CandidateShotV2

    base = build_e01_e16_positive_negative_corpus()["E01"]["pool"][0]
    cand = CandidateShotV2.model_validate({**base.model_dump(), "field_provenance": {"event_value": prov_value}})
    assert cand.field_provenance["event_value"] == prov_value
    with pytest.raises(ValueError):
        CandidateShotV2.model_validate({**base.model_dump(), "field_provenance": {"event_value": "PROBABLY"}})
