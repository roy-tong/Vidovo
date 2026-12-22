from pathlib import Path

from agent360.intent import EditingIntent
from agent360.vlm_rerank import rerank_pool_with_vlm


class _FakeProvider:
    name = "fake"
    model = "test-model"

    def __init__(self, response):
        self.response = response

    def _call_chat_completions(self, prompt, image_paths):
        return self.response


def _pool(tmp_path):
    for name in ("a.jpg", "b.jpg", "c.jpg"):
        (tmp_path / name).write_bytes(b"jpg")
    return {
        "asset_id": "asset_1",
        "candidates": [
            {
                "candidate_id": f"candidate_{i:04d}",
                "source_range_ns": [i * 1_000_000_000, (i + 1) * 1_000_000_000],
                "signal_strength": 1.0 / (i + 1),
                "evidence_refs": [name],
            }
            for i, name in enumerate(("a.jpg", "b.jpg", "c.jpg"), start=1)
        ],
    }


def test_vlm_rerank_assigns_scores_and_records_receipt(tmp_path):
    pool = rerank_pool_with_vlm(
        _pool(tmp_path),
        EditingIntent(scene="ski", camera_action="Follow"),
        _FakeProvider({"ranked_candidate_ids": ["candidate_0002", "candidate_0001"], "reason": "clear subject"}),
        workspace_asset=tmp_path,
        receipt_path=tmp_path / "rerank.json",
    )

    assert pool["candidates"][0]["vlm_score"] == 1.0
    assert pool["candidates"][1]["vlm_score"] == 2.0
    assert pool["vlm_rerank"]["status"] == "APPLIED"
    assert (tmp_path / "rerank.json").is_file()


def test_vlm_rerank_failure_keeps_pool(tmp_path):
    class Failing(_FakeProvider):
        def _call_chat_completions(self, prompt, image_paths):
            raise RuntimeError("network")

    pool = _pool(tmp_path)
    assert rerank_pool_with_vlm(pool, EditingIntent(), Failing({}), workspace_asset=tmp_path) == pool
