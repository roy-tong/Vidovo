from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from agent360.intent import EditingIntent
from uep.perception import visual_similarity
from uep.review import review_candidates as review_uep_candidates


SELECTION_ALGORITHM_VERSION = "highlight-selection-v1"
VISUAL_DUPLICATE_THRESHOLD = 0.92
MIN_REAL_CLIP_DURATION_NS = 3_000_000_000
DEFAULT_EXPANDED_CLIP_NS = 3_600_000_000
LONG_SOURCE_THRESHOLD_NS = 8_000_000_000


def expand_short_signal_range(
    candidate: dict,
    source_duration_ns: int,
    *,
    target_min_ns: int = DEFAULT_EXPANDED_CLIP_NS,
    existing_ranges: list[list[int]] | None = None,
) -> tuple[int, int]:
    """Expand sub-second signal spikes on real-length footage into watchable shot windows."""
    start, end = int(candidate["source_range_ns"][0]), int(candidate["source_range_ns"][1])
    if source_duration_ns < LONG_SOURCE_THRESHOLD_NS or end - start >= MIN_REAL_CLIP_DURATION_NS:
        return start, end
    center = (start + end) // 2
    half = target_min_ns // 2
    new_start = max(0, center - half)
    new_end = min(source_duration_ns, new_start + target_min_ns)
    new_start = max(0, new_end - target_min_ns)
    for other_start, other_end in (existing_ranges or []):
        if new_start < other_end and other_start < new_end:
            if center >= other_end:
                new_start = max(new_start, other_end)
            elif center <= other_start:
                new_end = min(new_end, other_start)
    if new_end <= new_start:
        return start, end
    return new_start, new_end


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


def _max_subject_radius(candidate: dict, graph) -> float:
    start_ns, end_ns = candidate["source_range_ns"]
    return max(
        (
            observation.angular_radius_rad
            for obj in graph.objects
            for track in obj.tracks
            for observation in track.observations
            if start_ns <= observation.media_time_ns < end_ns
        ),
        default=0.0,
    )


def editorial_range_for_budget(candidate: dict, target_duration_ns: int | None) -> tuple[int, int] | None:
    start, end = candidate["source_range_ns"]
    editorial = candidate.get("editorial")
    if target_duration_ns is None or end - start <= target_duration_ns or editorial is None:
        return start, end
    core = editorial["phases"].get("peak")
    if core is None or core[1] - core[0] > target_duration_ns:
        return None
    buffer_ns = target_duration_ns - (core[1] - core[0])
    left = max(start, min(core[0] - buffer_ns // 2, end - target_duration_ns))
    return left, left + target_duration_ns


def select_highlights(pool: dict, intent: EditingIntent, graph) -> dict:
    selected_pool = deepcopy(pool)
    has_editorial_evidence = "editorial_evidence" in selected_pool
    algorithm_version = "highlight-selection-v2" if has_editorial_evidence else SELECTION_ALGORITHM_VERSION
    editorial_exclusions = {}
    metrics = {}
    for candidate in selected_pool["candidates"]:
        observation_count, coverage_ratio = _graph_observations(candidate, graph)
        metrics[candidate["candidate_id"]] = {
            "source_duration_ns": _duration_ns(candidate),
            "graph_observation_count": observation_count,
            "graph_observation_coverage_ratio": coverage_ratio,
            "max_subject_radius_rad": _max_subject_radius(candidate, graph),
        }

    def rank(candidate):
        candidate_metrics = metrics[candidate["candidate_id"]]
        duration_ns = candidate_metrics["source_duration_ns"]
        duration_key = duration_ns if intent.pace == "fast" else -duration_ns if intent.pace == "slow" else 0
        editorial = candidate.get("editorial")
        return (
            -int(bool(editorial and editorial["matches_requested_event"])),
            -(editorial["event_value"] if editorial else -1.0),
            -float(candidate.get("vlm_score", 0.0)),
            -candidate_metrics["max_subject_radius_rad"],
            -float(candidate.get("signal_strength", 0)),
            -candidate_metrics["graph_observation_count"],
            duration_key,
            candidate["candidate_id"],
        )

    ranked = sorted(selected_pool["candidates"], key=rank)
    has_exact_event_match = any(
        bool((c.get("editorial") or {}).get("matches_requested_event")) for c in ranked
    )
    highlights = []
    duration_exclusions = []
    selected_duration_ns = 0
    candidate_limit = (
        len(ranked) if has_editorial_evidence and intent.selection_goal == "coverage"
        and not intent.max_shots_pinned else intent.max_shots
    )
    for candidate in ranked:
        if len(highlights) >= candidate_limit:
            break
        editorial = candidate.get("editorial")
        if has_editorial_evidence:
            if editorial is None:
                editorial_exclusions[candidate["candidate_id"]] = "SIGNAL_ONLY"
                continue
            if editorial["renderability"] == "UNUSABLE":
                editorial_exclusions[candidate["candidate_id"]] = "UNUSABLE"
                continue
            require_event_match = bool(
                intent.requested_events
                and (editorial.get("source_kind") == "HUMAN" or has_exact_event_match)
            )
            if not editorial["matches_requested_scene"] or (
                require_event_match and not editorial["matches_requested_event"]
            ):
                editorial_exclusions[candidate["candidate_id"]] = "OUT_OF_SCOPE"
                continue
            if editorial["grade"] == "C" or (
                editorial["grade"] == "B" and (
                    intent.selection_goal == "curated"
                    or intent.edit_goal in ("curated", "social_short", "sports_reel")
                )
            ):
                editorial_exclusions[candidate["candidate_id"]] = "BELOW_EDITORIAL_THRESHOLD"
                continue
        if any(_overlaps(candidate, highlight) for highlight in highlights):
            continue
        pool_fps = selected_pool.get("visual_fingerprints") or {}
        fp = candidate.get("visual_fingerprint") or pool_fps.get(candidate["candidate_id"])
        if fp and any(
            (h.get("visual_fingerprint") or pool_fps.get(h["candidate_id"]))
            and visual_similarity(fp, h.get("visual_fingerprint") or pool_fps[h["candidate_id"]])
            >= VISUAL_DUPLICATE_THRESHOLD
            for h in highlights
        ):
            editorial_exclusions[candidate["candidate_id"]] = "VISUAL_DUPLICATE"
            continue
        source_duration_ns = int(selected_pool.get("source_duration_ns") or 0)
        if editorial is None and source_duration_ns >= LONG_SOURCE_THRESHOLD_NS:
            exp_start, exp_end = expand_short_signal_range(
                candidate,
                source_duration_ns,
                existing_ranges=[h["source_range_ns"] for h in highlights],
            )
            if [exp_start, exp_end] != candidate["source_range_ns"]:
                candidate["raw_signal_range_ns"] = list(candidate["source_range_ns"])
                candidate["source_range_ns"] = [exp_start, exp_end]
                metrics[candidate["candidate_id"]]["source_duration_ns"] = exp_end - exp_start
        candidate_metrics = metrics[candidate["candidate_id"]]
        candidate_duration_ns = candidate_metrics["source_duration_ns"]
        planning_candidate = candidate
        if editorial:
            remaining = None if intent.target_duration_ns is None else (
                intent.target_duration_ns - selected_duration_ns
            )
            planned_range = editorial_range_for_budget(candidate, remaining)
            if planned_range is None:
                duration_exclusions.append(candidate["candidate_id"])
                continue
            candidate["planned_source_range_ns"] = list(planned_range)
            planning_candidate = {**candidate, "source_range_ns": planned_range}
        combined_duration_ns = (
            selected_duration_ns + _duration_ns(planning_candidate) if editorial
            else _unique_source_duration_ns([*highlights, candidate])
        )
        requires_trim = bool(
            intent.target_duration_ns is not None
            and candidate_duration_ns > intent.target_duration_ns
            and not highlights
            and editorial is None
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
        if editorial:
            reasons = [
                f"event_value={editorial['event_value']} ({editorial['grade']})",
                f"renderability={editorial['renderability']}",
                "overlapping candidate ranges are excluded",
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
                "score": editorial["event_value"] if editorial else strength,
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
    if (
        len(highlights) == 1
        and intent.target_duration_ns is not None
        and intent.max_shots > 1
    ):
        only = highlights[0]
        current_start, current_end = only["source_range_ns"]
        source_duration_ns = int(selected_pool.get("source_duration_ns") or 0)
        target_ns = min(intent.target_duration_ns, 15_000_000_000)
        if current_end - current_start < target_ns and source_duration_ns > current_end - current_start:
            center = (current_start + current_end) // 2
            expanded_start = max(0, min(source_duration_ns - target_ns, center - target_ns // 2))
            expanded_end = min(source_duration_ns, expanded_start + target_ns)
            if expanded_end - expanded_start > current_end - current_start:
                only.setdefault("raw_signal_range_ns", [current_start, current_end])
                only["source_range_ns"] = [expanded_start, expanded_end]
                only["target_window_expanded"] = True
                selected_duration_ns = expanded_end - expanded_start
    selected_pool["selected_highlights"] = highlights
    selected_pool["selection_status"] = "INFERRED"
    selected_pool["selection_algorithm_version"] = algorithm_version
    selected_pool["editing_intent"] = intent.model_dump(mode="json")
    evidenced_requests = {
        candidate["event"]["type"] for candidate in selected_pool["candidates"]
        if candidate.get("editorial", {}).get("source_kind") == "HUMAN"
        and candidate["editorial"]["matches_requested_scene"]
    }
    unverified_requests = [
        event for event in intent.unverified_event_requests if event not in evidenced_requests
    ]
    selected_pool["unverified_event_requests"] = unverified_requests
    selected_pool["unfulfilled_capabilities"] = [
        f"event_detection:{event}" for event in unverified_requests
    ]
    selected_pool["selection_receipt"] = {
        "algorithm_version": algorithm_version,
        "editorial_exclusions": editorial_exclusions,
        "candidate_intent_fields": ["max_shots", "target_duration_ns", "pace"] + (
            ["scene", "requested_events", "selection_goal"] if has_editorial_evidence else []
        ),
        "planning_intent_fields": ["camera_action", "style", "aspect_ratio"],
        "unchecked_intent_fields": ["unverified_event_requests"] if has_editorial_evidence else [
            "scene", "requested_events", "unverified_event_requests",
        ],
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
