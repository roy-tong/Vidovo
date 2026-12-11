import json
from copy import deepcopy
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent360.cli import app
from agent360.editorial import DIMENSIONS, EditorialInput, requested_event_coverage, score_event
from agent360.editorial_benchmark import BenchmarkInput, evaluate_editorial_benchmark
from agent360.spatial.cinematography import fov_endpoints, vertical_fov
from uep.project import sha256_file
from uep.synthetic import create_synthetic_video


def _event(ident, start, end, event_type="scenery_reveal", renderability="VIABLE"):
    return {
        "event_id": ident, "scene": "travel", "event_type": event_type,
        "source_range_ns": [start, end],
        "phases": {"peak": [end - 400_000_000, end - 200_000_000]},
        "dimensions": {name: 4.5 for name in DIMENSIONS if name != "audio_evidence"},
        "evidence_refs": ["fixture:annotation"], "confidence": 0.8,
        "renderability": renderability,
        "viewport_start_direction_xyz": [0, 0, 1], "viewport_end_direction_xyz": [1, 0, 1],
    }


def _input(asset_id="sphere", source_hash="a" * 64, events=None):
    return {
        "schema": "org.ovolab.vidovo.editorial-input/1",
        "source_kind": "SYNTHETIC_FIXTURE",
        "provenance": "engineering fixture",
        "assets": [{"asset_id": asset_id, "sphere_sha256": source_hash,
                    "events": events or [_event("entrance", 0, 1_000_000_000)]}],
    }


def test_event_grading_excludes_missing_audio_and_applies_task_intent():
    event = EditorialInput.model_validate(_input()).assets[0].events[0]
    matched = score_event(event, "travel", ["scenery_reveal"])
    unmatched = score_event(event, "family", ["interaction"])
    assert matched["event_value"] == 90
    assert not matched["audio_scored"]
    assert matched["grade"] == "S"
    assert unmatched["event_value"] < matched["event_value"]
    assert not unmatched["matches_requested_event"]
    assert not unmatched["matches_requested_scene"]


def test_missing_requested_event_is_reported_even_when_another_rendered():
    evidence = EditorialInput.model_validate(_input())
    coverage = requested_event_coverage(
        evidence, ["scenery_reveal", "interaction"],
        [{"plan": {"asset_id": "sphere", "local_candidate_id": "event_entrance"}}],
    )
    assert coverage["rendered"] == ["scenery_reveal"]
    assert coverage["missing"] == ["interaction"]
    assert coverage["status"] == "FAIL"


def test_invalid_phase_order_cannot_enter_plan():
    event = _event("ordering", 0, 1_000_000_000)
    event["phases"]["reaction"] = [100_000_000, 200_000_000]
    with pytest.raises(ValueError, match="phases must be ordered"):
        EditorialInput.model_validate(_input(events=[event]))


def test_stitched_edit_selects_evidenced_scene_and_keeps_peak(tmp_path, monkeypatch):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=160, height=80, frame_rate=5,
                           duration_ns=3_000_000_000, cut_frame_index=3)
    metadata = tmp_path / "events.json"
    metadata.write_text(json.dumps(_input(source.stem, sha256_file(source), events=[
        _event("reveal", 0, 2_000_000_000),
        _event("unusable", 2_000_000_000, 3_000_000_000, renderability="UNUSABLE"),
    ])), encoding="utf-8")
    runtime = tmp_path / "runtime"
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(runtime))
    result = CliRunner().invoke(app, [
        "edit", str(source), "--task", "旅行景观揭示", "--aspect-ratio", "9:16",
        "--target-duration-seconds", "1", "--editorial-input", str(metadata),
    ])
    assert result.exit_code == 0, result.output
    job = json.loads(result.stdout.split("\n", 1)[1])
    assert job["status"] == "DELIVERED"
    stage = runtime / job["job_id"]
    pool_ref = next(item for item in job["artifacts"] if item["kind"] == "candidate_pool")
    pool = json.loads(Path(pool_ref["uri"]).read_text(encoding="utf-8"))
    assert pool["selection_receipt"]["editorial_exclusions"]["event_unusable"] == "UNUSABLE"
    assert [item["candidate_id"] for item in pool["selected_highlights"]] == ["event_reveal"]
    shot_plans = json.loads(Path(job["stage_refs"]["shot_plans"]).read_text(encoding="utf-8"))
    plan = next(item["plan"] for item in shot_plans["candidates"] if item["selected"])
    assert plan["camera_action"] == "Reveal"
    assert plan["editorial"]["event_id"] == "reveal"
    assert plan["editorial"]["peak_range_ns"] == [1_600_000_000, 1_800_000_000]
    assert plan["sampling_qa"]["output_dimensions"] == [1080, 1920]
    assert plan["sampling_qa"]["status"] == "PASS_WITH_GAP"
    delivery = json.loads((stage / "delivery.json").read_text(encoding="utf-8"))
    assert delivery["reel_duration_ns"] <= 1_000_000_000
    assert delivery["requested_event_coverage"]["rendered"] == ["scenery_reveal"]

    exported = CliRunner().invoke(app, ["benchmark-run", job["job_id"], "--version-label", "fixture"])
    assert exported.exit_code == 0, exported.output
    draft = json.loads(exported.output)
    assert [item["candidate_id"] for item in draft["selected"]] == ["event_reveal"]
    assert draft["selected"][0]["range_ns"][0] <= 1_600_000_000
    assert draft["selected"][0]["range_ns"][1] >= 1_800_000_000
    assert draft["technical"] is None and not draft["reviews"]


def test_source_fov_estimate_handles_portrait_and_landscape():
    for aspect in ("16:9", "9:16"):
        wide, narrow = fov_endpoints("Zoom", (7680, 3840), aspect)
        assert wide > narrow
    narrow, _ = fov_endpoints("Static", (7680, 3840), "16:9")
    assert 1.56 < narrow < 1.58
    assert vertical_fov(narrow, 1080, 1920) > vertical_fov(narrow, 1920, 1080)


def _benchmark(synthetic=False):
    reference = {"event_id": "gold", "event_type": "jump", "grade": "S",
                 "acceptable_ranges_ns": [[0, 100], [10, 110]]}
    correct = {"candidate_id": "c1", "event_type": "jump", "range_ns": [10, 110]}
    duplicate = {**correct, "candidate_id": "c2"}
    reviewers = [
        {"reviewer_id": role, "role": role, "blind": True, "evidence_ref": f"panel:{role}",
         "film_mos": 4, "film_dimensions": [4] * 6,
         "shot_ratings": {"shot1": {"mos": 4, "dimensions": [4] * 7}}, "hard_failures": []}
        for role in ("EXPERT", "TARGET_USER", "INDEPENDENT")
    ]
    return {"schema": "org.ovolab.vidovo.editorial-benchmark/1", "dataset_version": "unit",
            "cases": [{
                "case_id": "case1", "session_id": "session1", "scene": "sports",
                "intent": "jump", "source_kind": "SYNTHETIC_FIXTURE" if synthetic else "REAL_WORLD_GOLD",
                "source_sha256": "a" * 64, "source_duration_ns": 1_000,
                "target_duration_ns": 200, "source_has_audio": True, "aspect_ratio": "16:9",
                "reference_reviewers": ["reviewer1", "reviewer2"], "adjudication_ref": "adjudication",
                "source_authorization_ref": "source-rights", "events": [reference],
                "required_event_ids": ["gold"],
                "runs": [{
                    "method": "VIDOVO", "version": "one", "artifact_ref": "output:vidovo",
                    "candidates": [correct, duplicate], "selected": [correct, duplicate],
                    "shots": [{"shot_id": "shot1", "motion": "Follow", "peak_visible_ratio": 1.0,
                               "evidence_ref": "inspection:visibility"}],
                    "reviews": reviewers,
                    "technical": {"evidence_ref": "technical", "major_defects": [], "hard_failures": [],
                                  "av_sync_error_frames": 0.25},
                }],
            }]}


def test_benchmark_penalizes_duplicate_selections_and_compares_frozen_cases():
    document = _benchmark()
    first = evaluate_editorial_benchmark(BenchmarkInput.model_validate(document))
    run = first["cases"][0]["runs"][0]
    assert run["candidate_recall"]["value"] == 1
    assert run["selected_precision"]["value"] == 0.5
    assert run["status"] == "FAIL"
    document["cases"][0]["runs"][0]["selected"].pop()
    second = evaluate_editorial_benchmark(BenchmarkInput.model_validate(document), first)
    assert second["cases"][0]["runs"][0]["status"] == "PASS"
    assert second["comparison"][0]["metric_deltas"]["selected_precision"] == 0.5
    assert second["status"] == "UNCHECKED"
    document["cases"][0]["intent"] = "landing"
    changed = evaluate_editorial_benchmark(BenchmarkInput.model_validate(document), first)
    assert changed["comparison"][0]["status"] == "UNCHECKED"


def test_synthetic_never_satisfies_real_gates_and_pairs_require_independence():
    document = _benchmark(synthetic=True)
    case = document["cases"][0]
    report = evaluate_editorial_benchmark(BenchmarkInput.model_validate(document))
    assert report["status"] == "UNCHECKED"
    assert not report["cases"][0]["gold_ready"]
    assert all(gate["status"] == "UNCHECKED" for gate in report["cases"][0]["runs"][0]["gates"].values())
    other = deepcopy(case)
    other.update(case_id="case2", split="TRAIN")
    document["cases"].append(other)
    with pytest.raises(ValueError, match="cannot cross splits"):
        BenchmarkInput.model_validate(document)


def test_explicit_required_event_omission_overrides_editorial_scores():
    document = _benchmark()
    document["cases"][0]["runs"][0]["selected"] = []
    run = evaluate_editorial_benchmark(BenchmarkInput.model_validate(document))["cases"][0]["runs"][0]
    assert run["film_score"] == 80
    assert run["status"] == "FAIL"
    assert run["hard_failures"] == ["required_event_missing"]
