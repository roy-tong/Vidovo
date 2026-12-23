from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
from pathlib import Path

import pytest

from agent360.storyboard import (
    CONFIRMATION_SCHEMA,
    SCHEMA,
    build_folovo_media_result,
    load_storyboard,
    plan_from_storyboard,
    shot_payloads,
    storyboard_material_report,
    storyboard_shots_to_candidates,
    validate_storyboard,
)

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "ovo-lab" / "examples" / "storyboard-handoff.json"
TEST_SECRET = b"0123456789abcdef0123456789abcdef"


def _signed_handoff(secret: bytes = TEST_SECRET) -> dict:
    doc = copy.deepcopy(EMBEDDED_HANDOFF)
    payload = {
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
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    sig = hmac.new(secret, body.encode("ascii"), hashlib.sha256).hexdigest()
    doc["approval"]["confirmation_token"] = f"{body}.{sig}"
    doc["approval"]["approval_signature"] = f"hmac-sha256:{sig}"
    return doc

EMBEDDED_HANDOFF = {
    "schema": "ovo.storyboard-handoff/1",
    "handoff_id": "folovo-demo-D1-storyboard",
    "created_at": "2026-12-10T10:00:00Z",
    "source": {
        "product": "folovo",
        "project_id": "demo",
        "draft_id": "D1",
        "content_sha256": "sha256:" + "0" * 64,
        "review_id": "R-demo",
        "source_task_id": "ct_demo",
    },
    "storyboard": {
        "title": "一条从证据到成稿的论证线",
        "format": "16:9",
        "logline": "把已批准稿件中的证据、判断与下一步拍成一组可剪辑镜头。",
        "duration_seconds": 45,
    },
    "shots": [
        {
            "shot_id": "S01",
            "index": 1,
            "description": "封面：标题与一句结论，镜头缓慢推进。",
            "camera": {"move": "dolly", "yaw_deg": 0, "pitch_deg": 0, "fov_deg": 50},
            "text_blocks": [{"block_id": "b-title", "text": "一条从证据到成稿的论证线", "role": "title"}],
            "media": [],
            "sources": [{"ref": "E01", "url": "https://example.org/report", "title": "来源报告"}],
        },
        {
            "shot_id": "S02",
            "index": 2,
            "description": "证据页：两条事实与引用编号，固定机位。",
            "camera": {"move": "static", "yaw_deg": 0, "pitch_deg": 0, "fov_deg": 50},
            "text_blocks": [{"block_id": "b-claim", "text": "公司于 2026 年发布 Product X。", "role": "claim"}],
            "media": [],
            "sources": [{"ref": "E01", "url": "https://example.org/report", "title": "来源报告"}],
        },
    ],
    "approval": {
        "actor": "roy",
        "approved_at": "2026-12-10T09:59:00Z",
        "content_sha256": "sha256:" + "0" * 64,
        "review_id": "R-demo",
    },
    "boundary": "分镜只承接已批准稿件的事实与媒体引用；拍摄、剪辑与 NLE 宿主验证仍是独立验收。",
}


def test_reads_the_folovo_handoff_fixture(tmp_path: Path):
    signed = _signed_handoff()
    fixture_path = tmp_path / "storyboard-handoff.json"
    fixture_path.write_text(json.dumps(signed, ensure_ascii=False), encoding="utf-8")
    document = load_storyboard(fixture_path, secret=TEST_SECRET)
    assert document["schema"] == SCHEMA
    assert document["approval"]["actor"]
    payloads = shot_payloads(document)
    assert len(payloads) == len(document["shots"])
    assert payloads[0]["shot_id"] == document["shots"][0]["shot_id"]
    if EXAMPLE.is_file():
        # Static schema example without live HMAC secret validates structurally when verify_signature=False
        sibling_doc = load_storyboard(EXAMPLE, verify_signature=False)
        assert sibling_doc["schema"] == SCHEMA
        assert len(shot_payloads(sibling_doc)) == len(sibling_doc["shots"])


def test_rejects_a_handoff_without_approval_or_with_forged_signature():
    document = copy.deepcopy(EMBEDDED_HANDOFF)
    document.pop("approval")
    with pytest.raises(ValueError, match="approval"):
        validate_storyboard(document, secret=TEST_SECRET)

    # Bare actor/review_id without confirmation_token must be rejected
    with pytest.raises(ValueError, match="confirmation_token"):
        validate_storyboard(copy.deepcopy(EMBEDDED_HANDOFF), secret=TEST_SECRET)

    # Tampered content_sha256 must be rejected
    tampered = _signed_handoff()
    tampered["source"]["content_sha256"] = "sha256:" + "1" * 64
    with pytest.raises(ValueError, match="content_sha256"):
        validate_storyboard(tampered, secret=TEST_SECRET)

    # Wrong HMAC secret must be rejected
    with pytest.raises(ValueError, match="signature"):
        validate_storyboard(_signed_handoff(), secret=b"fedcba9876543210fedcba9876543210")


def test_storyboard_without_real_media_is_blocked_and_creates_no_candidates(tmp_path: Path):
    document = _signed_handoff()
    report = storyboard_material_report(document)
    candidates = storyboard_shots_to_candidates(document)

    assert candidates == []
    assert len(report["material_gaps"]) == 2
    assert all("media_reference_missing" in gap["reasons"] for gap in report["material_gaps"])
    assert all(slot["program_range_ns"] != slot["source_range_ns"] for slot in report["intent_slots"])

    path = tmp_path / "handoff.json"
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    plan = plan_from_storyboard(path, secret=TEST_SECRET)
    assert plan["delivery_status"] == "BLOCKED"
    assert plan["auto_render_allowed"] is False
    assert plan["director_plan"] is None


def test_storyboard_media_uses_source_time_and_marks_unknown_quality(tmp_path: Path):
    document = _signed_handoff()
    media = tmp_path / "real-media.mp4"
    media.write_bytes(b"local media fixture")
    document["shots"][0]["media"] = [
        {
            "path": str(media),
            "asset_id": "asset_real",
            "source_range_ns": [5_000_000_000, 9_000_000_000],
            "evidence_refs": ["media-observation-1"],
        }
    ]

    candidates = storyboard_shots_to_candidates(document)
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.source_range.start_ns == 5_000_000_000
    assert candidate.source_range.end_ns == 9_000_000_000
    assert candidate.motion_recipe.keyframes[0].media_time_ns == 5_000_000_000
    assert candidate.event_value == 0.0 and candidate.shot_quality == 0.0
    assert candidate.field_provenance["event_value"] == "UNKNOWN"
    assert candidate.quality_evidence_refs == ["media-observation-1"]

    report = storyboard_material_report(document)
    assert report["intent_slots"][0]["program_range_ns"] != report["intent_slots"][0]["source_range_ns"]
    assert len(report["material_gaps"]) == 1


def test_build_folovo_media_result_computes_real_sha256_and_fails_on_missing_file(tmp_path: Path):
    clip = tmp_path / "renders" / "take-s01.mp4"
    clip.parent.mkdir(parents=True, exist_ok=True)
    clip.write_bytes(b"rendered vidovo take bytes")
    expected = "sha256:" + hashlib.sha256(b"rendered vidovo take bytes").hexdigest()

    result = build_folovo_media_result(
        job_id="vid-job-99",
        storyboard_handoff_id="folovo-demo-D1-storyboard",
        base_dir=tmp_path,
        take_exports=[
            {
                "asset_id": "A-S01",
                "path": "renders/take-s01.mp4",
                "kind": "mp4",
                "shot_id": "S01",
                "take_id": "take-2",
                "slide_id": "03",
                "claim_ids": ["C01"],
            }
        ],
    )
    assert result["deliverables"][0]["sha256"] == expected
    assert result["deliverables"][0]["size_bytes"] == len(b"rendered vidovo take bytes")
    assert result["deliverables"][0]["path"] == "renders/take-s01.mp4"
    absolute = build_folovo_media_result(
        job_id="vid-job-absolute", storyboard_handoff_id="folovo-demo-D1-storyboard",
        base_dir=tmp_path, take_exports=[{"path": str(clip), "shot_id": "S01"}],
    )
    assert absolute["deliverables"][0]["path"] == "renders/take-s01.mp4"
    assert result["host_verified"] is False
    assert result["bindings"] == [
        {"asset_id": "A-S01", "target_kind": "slide", "target_id": "03", "shot_id": "S01", "claim_ids": ["C01"]}
    ]

    with pytest.raises(FileNotFoundError):
        build_folovo_media_result(
            job_id="vid-job-100",
            storyboard_handoff_id="folovo-demo-D1-storyboard",
            base_dir=tmp_path,
            take_exports=[{"path": "renders/missing.mp4", "shot_id": "S01"}],
        )
