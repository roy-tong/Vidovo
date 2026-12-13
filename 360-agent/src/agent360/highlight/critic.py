"""Shot and sequence critic with bounded rework routing."""

from __future__ import annotations

from typing import Optional, Sequence

from agent360.highlight.contracts import (
    CriticCheck,
    EditPlan,
    HighlightCritic,
    ShotCritic,
    ShotDesign,
)
from agent360.highlight.directing import temporal_completeness
from agent360.highlight.taxonomy import DEFAULT_MOTION_LIMITS, MotionLimits


def _check(
    name: str,
    value: Optional[float],
    *,
    minimum: Optional[float] = None,
    maximum: Optional[float] = None,
) -> CriticCheck:
    if value is None:
        return CriticCheck(name=name, status="PASS_WITH_GAP", detail="not measured")
    if minimum is not None and value < minimum:
        return CriticCheck(
            name=name,
            status="FAIL" if value < minimum * 0.85 else "PASS_WITH_GAP",
            value=round(value, 6),
            limit=minimum,
            detail=f"below minimum {minimum}",
        )
    if maximum is not None and value > maximum:
        return CriticCheck(
            name=name,
            status="FAIL" if value > maximum * 1.15 else "PASS_WITH_GAP",
            value=round(value, 6),
            limit=maximum,
            detail=f"above maximum {maximum}",
        )
    return CriticCheck(name=name, status="PASS", value=round(float(value), 6))


def critique_shot(
    shot: ShotDesign,
    *,
    limits: MotionLimits = DEFAULT_MOTION_LIMITS,
    event=None,
) -> ShotCritic:
    if shot.camera_path is None:
        return ShotCritic(
            shot_id=shot.shot_id,
            event_id=shot.event_id,
            status="FAIL",
            checks=[
                CriticCheck(
                    name="camera_path",
                    status="FAIL",
                    detail="shot has no compiled camera path",
                )
            ],
            rework_route="REBUILD_SHOT",
            reasons=["camera path missing"],
        )
    path = shot.camera_path
    completeness = temporal_completeness(event, path) if event is not None else 1.0
    checks = [
        _check("subject_visibility", shot.viewpoint.subject_visibility, minimum=limits.min_subject_visibility),
        _check("action_legibility", shot.viewpoint.action_readability, minimum=0.60),
        _check("composition", shot.viewpoint.composition_score, minimum=0.60),
        _check("angular_speed", path.max_angular_speed_deg_s, maximum=limits.max_speed_deg_s),
        _check(
            "angular_acceleration",
            path.max_angular_acceleration_deg_s2,
            maximum=limits.max_acceleration_deg_s2,
        ),
        _check("angular_jerk", path.max_angular_jerk_deg_s3, maximum=limits.max_jerk_deg_s3),
        _check("peak_stability", path.peak_stability_deg_s, maximum=limits.peak_speed_deg_s),
        _check("fov_stability", path.max_fov_speed_deg_s, maximum=limits.max_fov_speed_deg_s),
        _check("horizon", path.horizon_error_deg, maximum=limits.horizon_tolerance_deg),
        _check("sampling", shot.viewpoint.sampling_ratio, minimum=limits.min_sampling_ratio),
        _check("spherical_safety", shot.viewpoint.spherical_safety, minimum=limits.min_spherical_safety),
        _check("temporal_completeness", completeness, minimum=0.80),
    ]
    hard_failures = [check for check in checks if check.status == "FAIL"]
    gaps = [check for check in checks if check.status == "PASS_WITH_GAP"]
    failing_names = {check.name for check in hard_failures}
    if not hard_failures:
        status = "PASS_WITH_GAP" if gaps else "PASS"
    else:
        status = "FAIL"
    reasons = [f"{check.name}: {check.detail}" for check in [*hard_failures, *gaps]]
    if failing_names & {"subject_visibility", "action_legibility", "composition"}:
        route = "ADJUST_VIEWPOINT"
    elif failing_names & {"angular_speed", "angular_acceleration", "angular_jerk", "peak_stability", "fov_stability", "horizon"}:
        route = "SMOOTH_MOTION"
    elif "sampling" in failing_names or "spherical_safety" in failing_names:
        route = "WIDEN_FOV"
    elif "temporal_completeness" in failing_names:
        route = "RETIME"
    elif hard_failures:
        route = "REBUILD_SHOT"
    else:
        route = "NONE"
    return ShotCritic(
        shot_id=shot.shot_id,
        event_id=shot.event_id,
        status=status,  # type: ignore[arg-type]
        checks=checks,
        rework_route=route,  # type: ignore[arg-type]
        reasons=reasons,
    )


def _duplicate_events(edit_plan: EditPlan) -> list[str]:
    counts: dict[str, int] = {}
    for cut in edit_plan.cuts:
        counts[cut.event_id] = counts.get(cut.event_id, 0) + 1
    return sorted(event_id for event_id, count in counts.items() if count > 1)


def critique_sequence(
    shots: Sequence[ShotDesign],
    edit_plan: EditPlan,
    *,
    limits: MotionLimits = DEFAULT_MOTION_LIMITS,
    events: Optional[Sequence] = None,
) -> HighlightCritic:
    event_by_id = {event.event_id: event for event in (events or [])}
    reports = [
        critique_shot(
            shot,
            limits=limits,
            event=event_by_id.get(shot.event_id),
        )
        for shot in shots
        if shot.status in ("SELECTED", "CANDIDATE", "REWORK_REQUIRED")
    ]
    unresolved = [report.shot_id for report in reports if report.status == "FAIL"]
    duplicates = _duplicate_events(edit_plan) if edit_plan.cuts else []
    notes: list[str] = []
    if duplicates:
        notes.append("The same event appears in more than one cut; keep one primary shot or mark one as a reaction.")
    if edit_plan.diversity_ratio < 0.5 and edit_plan.shot_count >= 3:
        notes.append("Category diversity below 0.5; the reel may feel repetitive.")
    if edit_plan.status == "SHORTER_THAN_TARGET":
        notes.append("Edit is shorter than the target because no additional shot met the quality floor.")
    if any(report.status == "FAIL" for report in reports):
        status = "FAIL"
    elif any(report.status == "PASS_WITH_GAP" for report in reports) or duplicates or notes:
        status = "PASS_WITH_GAP"
    else:
        status = "PASS"
    return HighlightCritic(
        status=status,  # type: ignore[arg-type]
        shot_reports=reports,
        duplicate_events=duplicates,
        unresolved_shot_ids=unresolved,
        notes=notes,
    )


def apply_rework(
    shots: Sequence[ShotDesign],
    critic: HighlightCritic,
) -> tuple[list[ShotDesign], HighlightCritic, list[dict]]:
    """Replace failed shots with the next acceptable candidate for the same event."""
    updated = [shot.model_copy(deep=True) for shot in shots]
    receipts: list[dict] = []
    failed_ids = {
        report.shot_id
        for report in critic.shot_reports
        if report.status == "FAIL"
    }
    for report in critic.shot_reports:
        if report.shot_id not in failed_ids:
            continue
        failed = next((shot for shot in updated if shot.shot_id == report.shot_id), None)
        if failed is None:
            continue
        alternatives = [
            shot
            for shot in updated
            if shot.event_id == failed.event_id
            and shot.shot_id != failed.shot_id
            and shot.status == "CANDIDATE"
            and shot.quality is not None
            and shot.quality.grade in ("preferred", "acceptable")
        ]
        if not alternatives:
            continue
        alternative = max(alternatives, key=lambda shot: shot.quality.score if shot.quality else 0.0)
        updated = [
            shot.model_copy(update={"status": "REJECTED"}) if shot.shot_id == failed.shot_id else shot
            for shot in updated
        ]
        updated = [
            shot.model_copy(update={"status": "SELECTED"}) if shot.shot_id == alternative.shot_id else shot
            for shot in updated
        ]
        receipts.append(
            {
                "replaced_shot_id": failed.shot_id,
                "replacement_shot_id": alternative.shot_id,
                "event_id": failed.event_id,
                "rework_route": report.rework_route,
                "reasons": report.reasons,
            }
        )
        failed_ids.discard(failed.shot_id)
        failed_ids.discard(alternative.shot_id)
    selected_reports = [
        report for report in critic.shot_reports if report.shot_id not in {
            receipt["replaced_shot_id"] for receipt in receipts
        }
    ]
    unresolved = [report.shot_id for report in selected_reports if report.status == "FAIL"]
    status = "FAIL" if unresolved else "PASS_WITH_GAP" if receipts else critic.status
    updated_critic = critic.model_copy(
        update={
            "status": status,
            "shot_reports": selected_reports,
            "unresolved_shot_ids": unresolved,
            "rework_receipts": [*critic.rework_receipts, *receipts],
        }
    )
    return updated, updated_critic, receipts
