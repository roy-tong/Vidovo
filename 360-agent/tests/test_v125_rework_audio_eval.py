"""VID-174..178: rework comparison, final-mix measurement, director increment, subject visibility, render perf."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import imageio_ffmpeg
import pytest

from agent360.eval_v2.director_benchmarks import build_e01_e16_positive_negative_corpus
from agent360.eval_v2.director_eval_harnesses import (
    benchmark_reprojection_cache,
    evaluate_director_increment,
    evaluate_subject_visibility,
)
from agent360.qa.audio_mix_verifier import verify_final_mix
from agent360.qa.post_render_verifier import verify_rendered_sequence_pixels
from agent360.qa.rework_compare import compare_pixel_reports, compare_rendered_versions, write_rework_comparison
from uep.synthetic import create_synthetic_video


def _ffmpeg(args: list[str]) -> None:
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def _black(tmp_path: Path) -> Path:
    path = tmp_path / "black.mp4"
    _ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=128x72:r=10:d=0.6", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)])
    return path


def _good(tmp_path: Path, name: str = "good.mp4") -> Path:
    path = tmp_path / name
    create_synthetic_video(path, width=160, height=80, frame_rate=10, duration_ns=800_000_000)
    return path


class TestReworkComparison:
    def test_black_to_good_is_improvement_and_good_to_black_is_regression(self, tmp_path: Path) -> None:
        black, good = _black(tmp_path), _good(tmp_path)
        improved = compare_rendered_versions([{"shot_id": "s1", "output": str(black)}], [{"shot_id": "s1", "output": str(good)}])
        assert improved["status"] == "improved"
        assert improved["resolved_defects"] >= 1 and improved["introduced_defects"] == 0
        regressed = compare_rendered_versions([{"shot_id": "s1", "output": str(good)}], [{"shot_id": "s1", "output": str(black)}])
        assert regressed["status"] == "regressed"
        assert ["s1"] == regressed["regressed_shot_ids"]
        same = compare_rendered_versions([{"shot_id": "s1", "output": str(good)}], [{"shot_id": "s1", "output": str(good)}])
        assert same["status"] == "unchanged"

    def test_persisted_report_is_compared_before_being_replaced(self, tmp_path: Path) -> None:
        renders = tmp_path / "renders"
        renders.mkdir()
        before = verify_rendered_sequence_pixels([{"shot_id": "s1", "output": str(_black(tmp_path))}])
        (renders / "pixel_verification.json").write_text(before.model_dump_json(indent=2, by_alias=True), encoding="utf-8")
        after = verify_rendered_sequence_pixels([{"shot_id": "s1", "output": str(_good(tmp_path))}])
        comparison = write_rework_comparison(renders, after)
        assert comparison is not None and comparison["status"] == "improved"
        saved = json.loads((renders / "rework_comparison.json").read_text(encoding="utf-8"))
        assert saved["after_verdict"] == after.verdict
        # No previous report: nothing to compare against.
        assert write_rework_comparison(tmp_path / "empty", after) is None

    def test_proxy_risks_do_not_count_as_defects(self, tmp_path: Path) -> None:
        good = _good(tmp_path)
        before = verify_rendered_sequence_pixels([{"shot_id": "s1", "output": str(good)}])
        after = verify_rendered_sequence_pixels([{"shot_id": "s1", "output": str(good)}])
        assert compare_pixel_reports(before, after)["status"] == "unchanged"


class TestFinalMix:
    def _reel(self, tmp_path: Path, name: str, audio: str) -> Path:
        path = tmp_path / name
        _ffmpeg(["-f", "lavfi", "-i", "color=c=gray:s=64x36:r=10:d=1.0", "-f", "lavfi", "-i", audio,
                 "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)])
        return path

    def test_tone_mix_passes_or_gaps_and_reports_layers(self, tmp_path: Path) -> None:
        reel = self._reel(tmp_path, "tone.mp4", "sine=frequency=440:duration=1")
        result = verify_final_mix(reel, mix_receipt={"layers_mixed": ["dialogue", "music_bed"]},
                                  planned_layers=["dialogue", "music_bed"])
        assert result["verdict"] in ("PASS", "PASS_WITH_GAP")
        assert result["measurement"]["status"] == "MEASURED"
        assert result["missing_layers"] == []
        gapped = verify_final_mix(reel, mix_receipt={"layers_mixed": ["dialogue"]},
                                  planned_layers=["dialogue", "action_sound"])
        assert gapped["verdict"] == "PASS_WITH_GAP"
        assert gapped["missing_layers"] == ["action_sound"]

    def test_silent_mix_fails(self, tmp_path: Path) -> None:
        reel = self._reel(tmp_path, "silent.mp4", "anullsrc=r=44100:cl=mono")
        result = verify_final_mix(reel)
        assert result["verdict"] == "FAIL"
        assert "near_silent_mix" in result["flags"]

    def test_missing_audio_and_missing_file(self, tmp_path: Path) -> None:
        video_only = tmp_path / "video-only.mp4"
        _ffmpeg(["-f", "lavfi", "-i", "color=c=gray:s=64x36:r=10:d=1", "-c:v", "libx264", str(video_only)])
        assert verify_final_mix(video_only)["verdict"] == "FAIL"
        assert verify_final_mix(tmp_path / "absent.mp4")["verdict"] == "UNAVAILABLE"


class TestEvaluationHarnesses:
    def test_director_increment_is_measured_on_the_synthetic_corpus_only(self) -> None:
        corpus = build_e01_e16_positive_negative_corpus()
        cases = []
        for code in ("E01", "E02", "E05", "E15"):
            spec = corpus[code]
            cases.append({"case_id": code, "brief": spec["brief"], "pool": spec["pool"],
                          "director_shots": spec["positive_shots"], "host_shots": spec["negative_shots"]})
        report = evaluate_director_increment(cases)
        assert report["status"] == "measured_synthetic"
        assert report["case_count"] == 4
        assert report["cases_regressed"] == 0
        assert report["real_footage_status"] == "UNCHECKED"
        assert evaluate_director_increment([])["status"] == "UNCHECKED"

    def test_subject_visibility_needs_real_observations(self) -> None:
        assert evaluate_subject_visibility(None)["status"] == "UNCHECKED"
        measured = evaluate_subject_visibility([
            {"shot_id": "a", "subject_ids_expected": ["mia"], "subject_ids_visible": ["mia"], "occluded_ratio": 0.0},
            {"shot_id": "a", "subject_ids_expected": ["mia"], "subject_ids_visible": [], "occluded_ratio": 1.0},
            {"shot_id": "b", "subject_ids_expected": ["mia"], "subject_ids_visible": ["mia"], "occluded_ratio": 0.0},
        ])
        assert measured["status"] == "measured"
        assert measured["shots"][0]["mean_visible_ratio"] == 0.5
        assert measured["shots_with_subject_lost"] == ["a"]

    def test_reprojection_benchmark_reports_local_numbers_with_boundary(self) -> None:
        report = benchmark_reprojection_cache(frames=4, repeats=2)
        assert report["status"] == "measured_synthetic_frames"
        assert report["cold_median_ms"] > 0 and report["warm_median_ms"] > 0
        assert "external gates" in report["boundary"]
