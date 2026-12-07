from __future__ import annotations

from agent360.spatial.planning import ShotCandidatePlan, ShotPlanV2


def apply_shot_decisions(candidates: list[ShotCandidatePlan], decisions: dict) -> list[ShotCandidatePlan]:
    by_id = {candidate.plan.shot_id for candidate in candidates}
    unknown = set(decisions) - by_id
    if unknown:
        raise ValueError(f"unknown shot candidates: {sorted(unknown)}")
    invalid = set(decisions.values()) - {"SELECTED", "REJECTED", "UNVERIFIED"}
    if invalid:
        raise ValueError(f"unsupported shot decisions: {sorted(invalid)}")
    return [
        candidate.model_copy(
            update={
                "selected": decisions.get(candidate.plan.shot_id) == "SELECTED"
                if candidate.plan.shot_id in decisions
                else candidate.selected
            }
        )
        for candidate in candidates
    ]


def plans_to_render(candidates: list[ShotCandidatePlan]) -> list[ShotCandidatePlan]:
    return [candidate for candidate in candidates if candidate.selected]


def modify_shot_candidate(candidates: list[ShotCandidatePlan], shot_id: str, changes: dict) -> list[ShotCandidatePlan]:
    allowed = {"aspect_ratio", "camera_action", "narrative_intent", "handle_before_ns", "handle_after_ns"}
    unknown_fields = set(changes) - allowed
    if unknown_fields:
        raise ValueError(f"unsupported shot modifications: {sorted(unknown_fields)}")
    result = []
    found = False
    for candidate in candidates:
        if candidate.plan.shot_id != shot_id:
            result.append(candidate)
            continue
        found = True
        plan_data = candidate.plan.model_dump(by_alias=True)
        plan_data.update(changes)
        plan_data["plan_revision"] = candidate.plan.plan_revision + 1
        plan_data["display_name"] = (
            f"{plan_data['camera_action']} · {plan_data['target_subject']}"
        )
        plan = ShotPlanV2.model_validate(plan_data)
        result.append(candidate.model_copy(update={"plan": plan, "selected": False}))
    if not found:
        raise ValueError(f"unknown shot candidate: {shot_id}")
    return result
