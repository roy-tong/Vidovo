"""Unit tests for VID-02 panoramic quality metrics and OVO-05 storyboard -> director_v2 wiring."""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
from pathlib import Path

import pytest

from agent360.director_v2 import plan_from_storyboard
from agent360.highlight.quality_metrics import (
    PANORAMIC_QUALITY_SCHEMA,
    camera_smoothness,
    candidate_recall,
    evaluate_panoramic_quality,
    excitement_score,
    framing_score,
    subject_visibility,
)
from agent360.storyboard import CONFIRMATION_SCHEMA, SCHEMA

TEST_SECRET = b"0123456789abcdef0123456789abcdef"


def test_candidate_recall_metrics():
    preds = [
        {"segment_id": "p1", "start_ns": 0, "end_ns": 4_000_000_000},
        {"segment_id": "p2", "start_ns": 10_000_000_000, "end_ns": 14_000_000_000},
        {"segment_id": "p3", "start_ns": 30_000_000_000, "end_ns": 33_000_000_000},
    ]
    refs = [
        {"segment_id": "r1", "start_ns": 500_000_000, "end_ns": 4_500_000_000},
        {"segment_id": "r2", "start_ns": 10_000_000_000, "end_ns": 14_000_000_000},
    ]
    res = candidate_recall(preds, refs, iou_threshold=0.5)
    assert res["recall"] == 1.0
    assert res["precision"] == round(2 / 3, 4)
    assert res["matched_count"] == 2
    assert len(res["matched_pairs"]) == 2
    assert res["f1"] == round(2 * 1.0 * (2 / 3) / (1.0 + 2 / 3), 4)


def test_framing_and_smoothness_distinguish_good_vs_bad_trajectories():
    good_kfs = [
        {"media_time_ns": i * 1_000_000_000, "yaw_deg": float(i * 15), "pitch_deg": 2.0, "roll_deg": 0.5, "hfov_deg": 85.0, "subject_offset_xy": (0.1, 0.05)}
        for i in range(5)
    ]
    bad_kfs = [
        {"media_time_ns": 0, "yaw_deg": 0.0, "pitch_deg": 75.0, "roll_deg": 35.0, "hfov_deg": 150.0, "subject_offset_xy": (0.95, 0.9), "edge_clipped": True},
        {"media_time_ns": 200_000_000, "yaw_deg": 120.0, "pitch_deg": -70.0, "roll_deg": -30.0, "hfov_deg": 20.0, "edge_clipped": True},
        {"media_time_ns": 400_000_000, "yaw_deg": -90.0, "pitch_deg": 65.0, "roll_deg": 28.0, "hfov_deg": 155.0, "edge_clipped": True},
        {"media_time_ns": 600_000_000, "yaw_deg": 140.0, "pitch_deg": -60.0, "roll_deg": -25.0, "hfov_deg": 22.0, "edge_clipped": True},
    ]
    assert framing_score(good_kfs) >= 0.90
    assert framing_score(bad_kfs) < 0.35
    assert camera_smoothness(good_kfs) >= 0.95
    assert camera_smoothness(bad_kfs) < 0.45


def test_subject_visibility_handles_180_degree_seam_crossing():
    # Subject smoothly crosses from +170 deg -> -175 deg -> -160 deg while camera tracks across seam
    kfs = [
        {"time_s": 0.0, "yaw_deg": 170.0, "pitch_deg": 0.0, "hfov_deg": 80.0},
        {"time_s": 1.0, "yaw_deg": -175.0, "pitch_deg": 0.0, "hfov_deg": 80.0},
        {"time_s": 2.0, "yaw_deg": -160.0, "pitch_deg": 0.0, "hfov_deg": 80.0},
    ]
    tracks = [
        {
            "track_id": "t1",
            "observations": [
                {"time_s": 0.0, "yaw_deg": 172.0, "pitch_deg": 0.0},
                {"time_s": 1.0, "yaw_deg": -174.0, "pitch_deg": 0.0},
                {"time_s": 2.0, "yaw_deg": -158.0, "pitch_deg": 0.0},
            ],
        }
    ]
    assert subject_visibility(tracks, kfs) == 1.0

    # Camera stuck at yaw=0 loses the subject across the seam
    bad_kfs = [{"time_s": t, "yaw_deg": 0.0, "pitch_deg": 0.0, "hfov_deg": 80.0} for t in (0.0, 1.0, 2.0)]
    assert subject_visibility(tracks, bad_kfs) == 0.0


def test_excitement_and_evaluate_panoramic_quality_verdicts():
    segs = [
        {"segment_id": "s1", "start_s": 0.0, "end_s": 2.5, "motion_energy": 0.85, "saliency_delta": 0.80},
        {"segment_id": "s2", "start_s": 4.0, "end_s": 8.5, "motion_energy": 0.78, "saliency_delta": 0.75},
        {"segment_id": "s3", "start_s": 10.0, "end_s": 12.2, "motion_energy": 0.90, "saliency_delta": 0.88},
    ]
    kfs = [
        {"time_s": float(i), "yaw_deg": float(i * 10), "pitch_deg": 0.0, "roll_deg": 0.0, "hfov_deg": 85.0}
        for i in range(4)
    ]
    tracks = [{"time_s": float(i), "yaw_deg": float(i * 10), "pitch_deg": 0.0} for i in range(4)]

    assert excitement_score(segs) >= 0.75

    # Without reference_segments -> honest UNPROVEN (UNCHECKED)
    unreferenced = evaluate_panoramic_quality(segs, kfs, tracks)
    assert unreferenced["schema"] == PANORAMIC_QUALITY_SCHEMA
    assert unreferenced["scores"]["candidate_recall"] is None
    assert unreferenced["verdict"] == "UNPROVEN"
    assert unreferenced["check_verdict"] == "UNCHECKED"

    # With matching reference_segments -> PASS
    referenced = evaluate_panoramic_quality(segs, kfs, tracks, reference_segments=segs)
    assert referenced["scores"]["candidate_recall"] == 1.0
    assert referenced["verdict"] == "PASS"


def test_plan_from_storyboard_drives_director_v2(tmp_path: Path):
    doc = {
        "schema": SCHEMA,
        "handoff_id": "folovo-vidovo-wiring-01",
        "created_at": "2026-12-15T00:00:00Z",
        "source": {
            "product": "folovo",
            "project_id": "demo-wiring",
            "draft_id": "D1",
            "content_sha256": "sha256:" + "a" * 64,
            "review_id": "R-01",
        },
        "storyboard": {
            "title": "Spatial cinematography proof",
            "format": "16:9",
            "logline": "Connect Folovo approved storyboard shots directly into Vidovo Director V2.",
            "duration_seconds": 16,
        },
        "shots": [
            {
                "shot_id": "S01",
                "index": 1,
                "description": "Opening dolly shot",
                "camera": {"move": "dolly", "yaw_deg": 0, "pitch_deg": 0, "fov_deg": 65},
                "text_blocks": [{"block_id": "b1", "text": "Title line", "role": "title"}],
                "media": [],
                "sources": [{"ref": "E01", "url": "https://example.org/e1"}],
            },
            {
                "shot_id": "S02",
                "index": 2,
                "description": "Evidence follow shot",
                "camera": {"move": "follow", "yaw_deg": 35, "pitch_deg": 5, "fov_deg": 75},
                "text_blocks": [{"block_id": "b2", "text": "Key finding", "role": "claim"}],
                "media": [],
                "sources": [{"ref": "E02", "url": "https://example.org/e2"}],
            },
        ],
        "approval": {
            "actor": "reviewer",
            "approved_at": "2026-12-15T00:00:00Z",
            "content_sha256": "sha256:" + "a" * 64,
            "review_id": "R-01",
        },
        "boundary": "Storyboard planning only; desktop host and editorial acceptance remain separate.",
    }
    media_path = tmp_path / "storyboard-source.mp4"
    media_path.write_bytes(b"storyboard media fixture")
    for index, shot in enumerate(doc["shots"]):
        shot["media"] = [{
            "path": str(media_path),
            "asset_id": "asset_storyboard",
            "source_range_ns": [index * 8_000_000_000, (index + 1) * 8_000_000_000],
        }]
    token_payload = {
        "schema": CONFIRMATION_SCHEMA,
        "project_id": doc["source"]["project_id"],
        "draft_id": doc["source"]["draft_id"],
        "review_id": doc["source"]["review_id"],
        "content_sha256": doc["source"]["content_sha256"],
        "review_verdict": "PASS",
        "actor": doc["approval"]["actor"],
        "issued_at": doc["approval"]["approved_at"],
        "channel": "cli",
    }
    body = base64.urlsafe_b64encode(
        json.dumps(token_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    sig = hmac.new(TEST_SECRET, body.encode("ascii"), hashlib.sha256).hexdigest()
    doc["approval"]["confirmation_token"] = f"{body}.{sig}"
    doc["approval"]["approval_signature"] = f"hmac-sha256:{sig}"

    sb_path = tmp_path / "storyboard.json"
    sb_path.write_text(json.dumps(doc), encoding="utf-8")

    result = plan_from_storyboard(sb_path, secret=TEST_SECRET)
    assert result["handoff_id"] == "folovo-vidovo-wiring-01"
    assert result["approval"]["actor"] == "reviewer"
    plan = result["director_plan"]
    assert plan["schema"] == "org.ovolab.vidovo.director-sequence-plan/2"
    assert len(plan["shots"]) == 2
    assert {s["shot_id"] for s in plan["shots"]} == {"S01", "S02"}
    assert plan["spatial_shot_count"] == 2

    # Planar mode also works without mixing recipes
    planar_result = plan_from_storyboard(sb_path, secret=TEST_SECRET, default_engine="PLANAR")
    assert planar_result["director_plan"]["planar_shot_count"] == 2

    # Bad signature still rejected
    bad_doc = copy.deepcopy(doc)
    bad_doc["approval"]["confirmation_token"] = f"{body}.{'0' * 64}"
    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps(bad_doc), encoding="utf-8")
    with pytest.raises(ValueError, match="signature"):
        plan_from_storyboard(bad_path, secret=TEST_SECRET)
