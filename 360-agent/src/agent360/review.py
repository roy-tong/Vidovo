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


def plans_to_render(
    candidates: list[ShotCandidatePlan],
    sequence_plan=None,
) -> list[ShotCandidatePlan]:
    selected = [candidate for candidate in candidates if candidate.selected]
    if sequence_plan is not None:
        cuts = (
            sequence_plan.cuts
            if hasattr(sequence_plan, "cuts")
            else sequence_plan.get("cuts", [])
        )
        order = {cut.shot_id if hasattr(cut, "shot_id") else cut["shot_id"]: index
                 for index, cut in enumerate(cuts)}
        selected_ids = {candidate.plan.shot_id for candidate in selected}
        missing = sorted(set(order) - selected_ids)
        extra = sorted(selected_ids - set(order))
        if missing or extra:
            raise ValueError(
                "sequence plan and shot selection disagree; "
                f"missing={missing}, extra={extra}"
            )
        selected.sort(key=lambda candidate: order[candidate.plan.shot_id])
    elif selected and all(candidate.plan.editorial for candidate in selected):
        asset_order = {asset_id: index for index, asset_id in enumerate(
            dict.fromkeys(candidate.plan.asset_id for candidate in selected)
        )}
        selected.sort(key=lambda candidate: (
            asset_order[candidate.plan.asset_id], candidate.plan.source_range_ns,
        ))
    return selected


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
