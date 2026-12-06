from __future__ import annotations


def evaluate_discovery_efficiency(
    baseline_manual_seconds: float,
    assisted_seconds: float,
    candidate_count: int,
    selected_count: int,
    returned_to_source_for_more: bool,
    trust_score: float,
) -> dict:
    if baseline_manual_seconds <= 0 or assisted_seconds < 0:
        raise ValueError("discovery timing is invalid")
    if candidate_count <= 0 or not 0 <= selected_count <= candidate_count:
        raise ValueError("discovery selection counts are invalid")
    if not 1 <= trust_score <= 5:
        raise ValueError("trust score must be between 1 and 5")
    return {
        "schema": "agent360.discovery-efficiency/1",
        "time_saved_seconds": baseline_manual_seconds - assisted_seconds,
        "time_saved_ratio": (baseline_manual_seconds - assisted_seconds) / baseline_manual_seconds,
        "candidate_retention_rate": selected_count / candidate_count,
        "returned_to_source_for_more": returned_to_source_for_more,
        "trust_score": trust_score,
    }
