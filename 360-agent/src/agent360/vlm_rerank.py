"""Opt-in VLM candidate reranking on derived viewport frames."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent360.intent import EditingIntent
from agent360.vlm_editorial import OpenAICompatibleVLMProvider


def rerank_pool_with_vlm(
    pool: dict,
    intent: EditingIntent,
    provider: OpenAICompatibleVLMProvider,
    *,
    receipt_path: Path | None = None,
    workspace_asset: Path | None = None,
    max_candidates: int = 8,
) -> dict:
    """Rank a bounded candidate set with an authorized vision model.

    The response is advisory evidence (``vlm_score``), never human verification. On
    any provider or parsing failure the deterministic pool order is preserved.
    """
    candidates = sorted(
        pool.get("candidates", []),
        key=lambda item: float(item.get("signal_strength") or 0.0),
        reverse=True,
    )[:max_candidates]
    usable = [c for c in candidates if c.get("evidence_refs")]
    if not usable:
        return pool
    asset_id = str(pool.get("asset_id") or "")
    lines = [
        f"用户需求：{intent.model_dump(mode='json')}",
        f"素材 asset_id={asset_id}",
        "请只根据附上的候选视口帧，选出最能满足需求且主体清晰、跟随关系明确的候选，按最佳到最差排序。",
        "不要猜测人物身份，不要把未显示的动作写成事实。",
        "返回 JSON：{\"ranked_candidate_ids\":[\"candidate_0001\"],\"reason\":\"...\"}",
        "候选：",
    ]
    image_paths: list[Path] = []
    for candidate in usable:
        lines.append(
            f"- {candidate['candidate_id']}: {candidate['source_range_ns']}, "
            f"signal_strength={candidate.get('signal_strength')}"
        )
        ref = candidate["evidence_refs"][0]
        path = Path(ref)
        if not path.is_absolute():
            path = (workspace_asset or Path.cwd()) / ref
        image_paths.append(path)
    if not all(path.is_file() for path in image_paths):
        return pool
    try:
        response = provider._call_chat_completions("\n".join(lines), image_paths)
    except Exception:
        return pool
    ranked = response.get("ranked_candidate_ids") if isinstance(response, dict) else None
    if not isinstance(ranked, list):
        return pool
    known = {candidate["candidate_id"] for candidate in usable}
    ordered = [str(item) for item in ranked if str(item) in known]
    if not ordered:
        return pool
    by_id = {candidate["candidate_id"]: candidate for candidate in usable}
    for index, candidate_id in enumerate(ordered):
        candidate = by_id[candidate_id]
        candidate["vlm_score"] = float(len(ordered) - index)
        candidate["vlm_reason"] = str(response.get("reason") or "")[:500]
        candidate["vlm_status"] = "UNVERIFIED"
    pool["vlm_rerank"] = {
        "status": "APPLIED",
        "provider": provider.name,
        "model": provider.model,
        "candidate_ids": ordered,
        "reason": str(response.get("reason") or "")[:500],
        "evidence_kind": "derived_viewport_frames",
    }
    if receipt_path is not None:
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text(
            json.dumps(pool["vlm_rerank"], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return pool
