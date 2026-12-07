from __future__ import annotations

from typing import Optional


def evaluate_discovery_efficiency(
    baseline_manual_seconds: float,
    assisted_seconds: float,
    candidate_count: int,
    selected_count: int,
    returned_to_source_for_more: bool,
    trust_score: float,
    *,
    total_task_seconds: Optional[float] = None,
    first_preview_seconds: Optional[float] = None,
    edit_count: Optional[int] = None,
    reuse_count: Optional[int] = None,
    share_count: Optional[int] = None,
) -> dict:
    if baseline_manual_seconds <= 0 or assisted_seconds < 0:
        raise ValueError("discovery timing is invalid")
    if candidate_count <= 0 or not 0 <= selected_count <= candidate_count:
        raise ValueError("discovery selection counts are invalid")
    if not 1 <= trust_score <= 5:
        raise ValueError("trust score must be between 1 and 5")
    if total_task_seconds is not None and total_task_seconds < 0:
        raise ValueError("total task seconds must be non-negative")
    if first_preview_seconds is not None and first_preview_seconds < 0:
        raise ValueError("first preview seconds must be non-negative")
    if edit_count is not None and edit_count < 0:
        raise ValueError("edit count must be non-negative")
    if reuse_count is not None and reuse_count < 0:
        raise ValueError("reuse count must be non-negative")
    if share_count is not None and share_count < 0:
        raise ValueError("share count must be non-negative")
    return {
        "schema": "agent360.discovery-efficiency/1",
        "time_saved_seconds": baseline_manual_seconds - assisted_seconds,
        "time_saved_ratio": (baseline_manual_seconds - assisted_seconds) / baseline_manual_seconds,
        "candidate_retention_rate": selected_count / candidate_count,
        "returned_to_source_for_more": returned_to_source_for_more,
        "trust_score": trust_score,
        "total_task_seconds": total_task_seconds,
        "first_preview_seconds": first_preview_seconds,
        "edit_count": edit_count,
        "reuse_count": reuse_count,
        "share_count": share_count,
    }
