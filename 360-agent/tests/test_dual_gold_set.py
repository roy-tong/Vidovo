"""Unit tests for VID-01 Dual-Engine Gold Set registry & blind-review evaluation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent360.eval_v2.gold_set import (
    DUAL_GOLD_SET_SCHEMA,
    catalog_local_real_artifacts,
    compute_inter_rater_agreement,
    create_gold_entry,
    evaluate_gold_set_readiness,
)


def _sample_rater(rater_id: str, decisions: list[str], *, rater_kind: str = "HUMAN", reviewed_at: str | None = "2026-12-15T00:00:00Z") -> dict:
    segs = []
    for idx, dec in enumerate(decisions):
        seg = {
            "segment_id": f"{rater_id}_s{idx}",
            "start_ns": idx * 5_000_000_000,
            "end_ns": idx * 5_000_000_000 + 3_000_000_000,
            "decision": dec,
            "camera_or_crop_quality": 4.5 if dec == "keep" else 2.0,
            "excitement_rating": 4.2 if dec == "keep" else 1.8,
            "reject_reasons": [] if dec == "keep" else ["weak_motion"],
        }
        segs.append(seg)
    return {
        "rater_id": rater_id,
        "rater_kind": rater_kind,
        "blind_review": True,
        "reviewed_at": reviewed_at,
        "segments": segs,
    }


def test_create_gold_entry_dual_rater_and_rejects_inflated_tier():
    ra = _sample_rater("human_a", ["keep", "reject", "keep", "reject"])
    rb = _sample_rater("human_b", ["keep", "reject", "keep", "reject"])

    entry = create_gold_entry(
        asset_id="ski_001",
        engine_kind="panoramic",
        media_meta={"duration_s": 30.0, "is_synthetic": False, "camera": "insta360_x5"},
        rater_annotations=[ra, rb],
    )
    assert entry["verification_tier"] == "dual_rater_verified"
    assert entry["verified_human_rater_count"] == 2
    assert entry["inter_rater_agreement"]["cohens_kappa"] == 1.0
    assert entry["inter_rater_agreement"]["temporal_f1"] == 1.0

    # Single rater cannot be inflated to dual_rater_verified
    with pytest.raises(ValueError, match="cannot claim verification_tier"):
        create_gold_entry(
            asset_id="flat_001",
            engine_kind="planar",
            media_meta={"is_synthetic": False},
            rater_annotations=[ra],
            verification_tier="dual_rater_verified",
        )

    # Duplicate rater_id is rejected
    with pytest.raises(ValueError, match="duplicate rater_id"):
        create_gold_entry(
            asset_id="flat_dup",
            engine_kind="planar",
            media_meta={"is_synthetic": False},
            rater_annotations=[ra, ra],
        )

    # Rejected segment without reject_reasons fails schema validation
    bad_rater = _sample_rater("human_c", ["reject"])
    bad_rater["segments"][0]["reject_reasons"] = []
    with pytest.raises(ValueError, match="reject_reason"):
        create_gold_entry(
            asset_id="bad_seg",
            engine_kind="planar",
            media_meta={"is_synthetic": False},
            rater_annotations=[bad_rater],
        )


def test_compute_inter_rater_agreement_partial_overlap_and_kappa():
    ra = _sample_rater("a", ["keep", "keep", "reject", "reject"])
    rb = _sample_rater("b", ["keep", "reject", "reject", "reject"])
    # Slightly shift rb segment 0 by 0.5s (still IoU = 2.5 / 3.5 = 0.7143 >= 0.5)
    rb["segments"][0]["start_ns"] += 500_000_000
    rb["segments"][0]["end_ns"] += 500_000_000

    agr = compute_inter_rater_agreement(ra, rb, iou_threshold=0.5)
    assert agr["matched_count"] == 4
    assert agr["temporal_f1"] == 1.0
    assert 0.85 < agr["mean_temporal_iou"] < 1.0
    assert agr["decision_agreement_rate"] == 0.75
    assert 0.45 <= agr["cohens_kappa"] <= 0.55
    assert agr["confusion_matrix"] == {
        "keep_keep": 1,
        "keep_reject": 1,
        "reject_keep": 0,
        "reject_reject": 2,
    }


def test_catalog_local_real_artifacts_never_fabricates_dual_rater(tmp_path: Path):
    pkg = tmp_path / "gold-review" / "real-unreviewed"
    pkg.mkdir(parents=True)
    (pkg / "review-receipt.json").write_text(json.dumps({"status": "BLOCKED"}), encoding="utf-8")
    (pkg / "adjudication.json").write_text(json.dumps({"status": "UNREVIEWED"}), encoding="utf-8")
    for rev in ("reviewer-a", "reviewer-b"):
        (pkg / f"{rev}.json").write_text(
            json.dumps({
                "reviewer": rev,
                "reviewer_kind": "HUMAN",
                "reviewed_at": None,
                "events": [{"event_id": "e1", "event_type": None, "highlight_level": None}],
            }),
            encoding="utf-8",
        )

    dataset = catalog_local_real_artifacts(tmp_path)
    assert dataset["schema"] == DUAL_GOLD_SET_SCHEMA
    assert dataset["counts_by_tier"]["dual_rater_verified"] == 0
    assert dataset["dual_rater_verified_by_engine"] == {"panoramic": 0, "planar": 0}

    readiness = evaluate_gold_set_readiness(dataset)
    assert readiness["verdict"] == "UNPROVEN"
    assert readiness["check_verdict"] == "UNCHECKED"


def test_evaluate_gold_set_readiness_pass_and_gap():
    ra = _sample_rater("human_a", ["keep", "reject", "keep", "reject"])
    rb = _sample_rater("human_b", ["keep", "reject", "keep", "reject"])
    pano = [
        create_gold_entry(f"p_{i}", "panoramic", {"is_synthetic": False}, [ra, rb])
        for i in range(2)
    ]
    planar = [
        create_gold_entry(f"f_{i}", "planar", {"is_synthetic": False}, [ra, rb])
        for i in range(2)
    ]

    # Meets min_dual_rater_per_engine=2 -> PASS
    passed = evaluate_gold_set_readiness({"entries": pano + planar}, min_dual_rater_per_engine=2)
    assert passed["verdict"] == "PASS"
    assert passed["totals"]["dual_rater_verified"] == 4

    # Below target min_dual_rater_per_engine=5 -> PASS_WITH_GAP
    gap = evaluate_gold_set_readiness({"entries": pano + planar}, min_dual_rater_per_engine=5)
    assert gap["verdict"] == "PASS_WITH_GAP"

    # Missing planar track -> UNPROVEN
    missing = evaluate_gold_set_readiness({"entries": pano}, min_dual_rater_per_engine=2)
    assert missing["verdict"] == "UNPROVEN"


def test_catalog_actual_repo_artifacts_keeps_dual_rater_zero():
    repo_artifacts = Path(__file__).resolve().parents[2] / "artifacts"
    if not repo_artifacts.is_dir():
        pytest.skip("local artifacts directory not present")
    dataset = catalog_local_real_artifacts(repo_artifacts)
    assert dataset["schema"] == DUAL_GOLD_SET_SCHEMA
    assert dataset["counts_by_tier"]["dual_rater_verified"] == 0
    readiness = evaluate_gold_set_readiness(dataset)
    assert readiness["verdict"] == "UNPROVEN"
