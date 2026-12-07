from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from agent360.intent import EditingIntent
from uep.review import review_candidates as review_uep_candidates


SELECTION_ALGORITHM_VERSION = "highlight-selection-v1"


def apply_human_candidate_review(pool_path: Path, decisions: dict) -> dict:
    pool = json.loads(pool_path.read_text(encoding="utf-8"))
    review_to_local = {
        candidate.get("review_id", candidate["candidate_id"]): candidate["candidate_id"]
        for candidate in pool["candidates"]
    }
    local_decisions = {
        review_to_local.get(review_id, review_id): decision
        for review_id, decision in decisions.items()
    }
    report = review_uep_candidates(pool_path, local_decisions)
    by_id = {candidate["candidate_id"]: candidate for candidate in report["candidates"]}
    for review_id, decision in decisions.items():
        candidate = by_id[review_to_local.get(review_id, review_id)]
        candidate["review_kind"] = "HUMAN_VERIFIED"
        if decision == "SELECTED":
            candidate["selection_kind"] = "HUMAN_VERIFIED"
    pool_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _overlaps(left: dict, right: dict) -> bool:
    left_start, left_end = left["source_range_ns"]
    right_start, right_end = right["source_range_ns"]
    return left_start < right_end and right_start < left_end


def _duration_ns(candidate: dict) -> int:
    start_ns, end_ns = candidate["source_range_ns"]
    return end_ns - start_ns


def _unique_source_duration_ns(candidates: list[dict]) -> int:
    ranges = sorted(candidate["source_range_ns"] for candidate in candidates)
    if not ranges:
        return 0
    duration_ns = 0
    current_start, current_end = ranges[0]
    for start_ns, end_ns in ranges[1:]:
        if start_ns <= current_end:
            current_end = max(current_end, end_ns)
        else:
            duration_ns += current_end - current_start
            current_start, current_end = start_ns, end_ns
    return duration_ns + current_end - current_start


def _graph_observations(candidate: dict, graph) -> tuple[int, float]:
    observations = [
        observation
        for obj in graph.objects
        for track in obj.tracks
        for observation in track.observations
    ]
    start_ns, end_ns = candidate["source_range_ns"]
    overlapping = sum(start_ns <= observation.media_time_ns < end_ns for observation in observations)
    coverage_ratio = overlapping / len(observations) if observations else 0.0
    return overlapping, coverage_ratio


def select_highlights(pool: dict, intent: EditingIntent, graph) -> dict:
    selected_pool = deepcopy(pool)
    metrics = {}
    for candidate in selected_pool["candidates"]:
        observation_count, coverage_ratio = _graph_observations(candidate, graph)
        metrics[candidate["candidate_id"]] = {
            "source_duration_ns": _duration_ns(candidate),
            "graph_observation_count": observation_count,
            "graph_observation_coverage_ratio": coverage_ratio,
        }

    def rank(candidate):
        candidate_metrics = metrics[candidate["candidate_id"]]
        duration_ns = candidate_metrics["source_duration_ns"]
        duration_key = duration_ns if intent.pace == "fast" else -duration_ns if intent.pace == "slow" else 0
        return (
            -float(candidate.get("signal_strength", 0)),
            -candidate_metrics["graph_observation_count"],
            duration_key,
            candidate["candidate_id"],
        )

    ranked = sorted(selected_pool["candidates"], key=rank)
    highlights = []
    duration_exclusions = []
    selected_duration_ns = 0
    for candidate in ranked:
        if len(highlights) >= intent.max_shots:
            break
        if any(_overlaps(candidate, highlight) for highlight in highlights):
            continue
        candidate_metrics = metrics[candidate["candidate_id"]]
        candidate_duration_ns = candidate_metrics["source_duration_ns"]
        combined_duration_ns = _unique_source_duration_ns([*highlights, candidate])
        requires_trim = bool(
            intent.target_duration_ns is not None
            and candidate_duration_ns > intent.target_duration_ns
            and not highlights
        )
        if (
            intent.target_duration_ns is not None
            and combined_duration_ns > intent.target_duration_ns
            and not requires_trim
        ):
            duration_exclusions.append(candidate["candidate_id"])
            continue
        strength = float(candidate.get("signal_strength", 0))
        reasons = [
            f"signal_strength={strength:.6g}",
            "lower-strength overlapping candidates are excluded",
        ]
        if intent.pace == "fast":
            reasons.append(f"fast pace prefers shorter source duration={candidate_duration_ns}ns as a tie-break")
        elif intent.pace == "slow":
            reasons.append(f"slow pace prefers longer source duration={candidate_duration_ns}ns as a tie-break")
        if candidate_metrics["graph_observation_count"]:
            reasons.append(
                f"{candidate_metrics['graph_observation_count']} overlapping subject observations; "
                f"coverage_ratio={candidate_metrics['graph_observation_coverage_ratio']:.6g}"
            )
        if requires_trim:
            reasons.append("target_duration_ns requires downstream trim; source duration is not claimed to satisfy the target")
        candidate.update(
            {
                "status": "SELECTED",
                "selection_kind": "INFERRED",
                "score": strength,
                "score_components": {
                    "signal_strength": strength,
                    **candidate_metrics,
                },
                "reason": "; ".join(reasons),
                "spatial_graph_id": graph.graph_id,
                "graph_revision": graph.graph_revision,
            }
        )
        if requires_trim:
            candidate["requires_downstream_trim"] = True
            candidate["downstream_trim_ns"] = candidate_duration_ns - intent.target_duration_ns
        highlights.append(candidate)
        selected_duration_ns = combined_duration_ns
    trim_candidate_ids = [
        candidate["candidate_id"] for candidate in highlights if candidate.get("requires_downstream_trim")
    ]
    target_duration_ns = intent.target_duration_ns
    selected_pool["selected_highlights"] = highlights
    selected_pool["selection_status"] = "INFERRED"
    selected_pool["selection_algorithm_version"] = SELECTION_ALGORITHM_VERSION
    selected_pool["editing_intent"] = intent.model_dump(mode="json")
    selected_pool["unverified_event_requests"] = list(intent.unverified_event_requests)
    selected_pool["unfulfilled_capabilities"] = [
        f"event_detection:{event}" for event in intent.unverified_event_requests
    ]
    selected_pool["selection_receipt"] = {
        "algorithm_version": SELECTION_ALGORITHM_VERSION,
        "candidate_intent_fields": ["max_shots", "target_duration_ns", "pace"],
        "planning_intent_fields": ["camera_action", "style", "aspect_ratio"],
        "unchecked_intent_fields": ["scene", "requested_events", "unverified_event_requests"],
        "pace": {
            "value": intent.pace,
            "duration_tie_break": (
                "SHORTER_FIRST" if intent.pace == "fast" else "LONGER_FIRST" if intent.pace == "slow" else "NONE"
            ),
        },
        "duration": {
            "target_duration_ns": target_duration_ns,
            "selected_source_duration_ns": selected_duration_ns,
            "status": (
                "NOT_SET"
                if target_duration_ns is None
                else "REQUIRES_DOWNSTREAM_TRIM"
                if trim_candidate_ids
                else "SATISFIED"
            ),
            "excluded_candidate_ids": duration_exclusions,
            "trim_candidate_ids": trim_candidate_ids,
        },
        "graph_coverage": {
            "metric": "OVERLAPPING_SUBJECT_OBSERVATION_COUNT",
            "coverage_ratio_definition": "candidate overlapping subject observations / all graph subject observations",
        },
    }
    return selected_pool
