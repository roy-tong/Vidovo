from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from agent360.storyboard import SCHEMA, load_storyboard, shot_payloads, validate_storyboard

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "ovo-lab" / "examples" / "storyboard-handoff.json"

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
    fixture_path = tmp_path / "storyboard-handoff.json"
    fixture_path.write_text(json.dumps(EMBEDDED_HANDOFF, ensure_ascii=False), encoding="utf-8")
    document = load_storyboard(fixture_path)
    assert document["schema"] == SCHEMA
    assert document["approval"]["actor"]
    payloads = shot_payloads(document)
    assert len(payloads) == len(document["shots"])
    assert payloads[0]["shot_id"] == document["shots"][0]["shot_id"]
    if EXAMPLE.is_file():
        sibling_doc = load_storyboard(EXAMPLE)
        assert sibling_doc["schema"] == SCHEMA
        assert len(shot_payloads(sibling_doc)) == len(sibling_doc["shots"])


def test_rejects_a_handoff_without_approval():
    document = copy.deepcopy(EMBEDDED_HANDOFF)
    document.pop("approval")
    with pytest.raises(ValueError, match="approval"):
        validate_storyboard(document)
