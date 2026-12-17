"""Cinematography Quality Evaluation Harness (P1-4).

Measures the six creator-centric cinematography KPIs:
1. Highlight event recall
2. Subject continuous visibility rate
3. Preferred viewpoint acceptance rate (stays UNCHECKED without real human sessions)
4. Horizon & camera motion stability
5. User revision count
6. Time to first usable preview (seconds)

Also provides a deterministic 20-task cinematography intent & scene benchmark covering
motorcycle riding, skiing, travel, family, POV, and multi-angle directives.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Sequence

from agent360.intent import parse_editing_intent
from agent360.jobs import OutputTarget


@dataclass(frozen=True)
class CinematographyTaskSpec:
    task_id: str
    prompt: str
    expected_scene: Optional[str]
    expected_events: tuple[str, ...]
    expected_subject_focus: Optional[str]
    expected_viewpoint: Optional[str]
    expected_camera_action: Optional[str] = None
    expected_aspect_ratio: str = "16:9"


TWENTY_TASK_CINEMATOGRAPHY_SUITE: tuple[CinematographyTaskSpec, ...] = (
    CinematographyTaskSpec(
        "C01", "跟随骑手，保留最精彩的弯道", "cycling", ("turn",), "rider", "rider_follow", "Follow"
    ),
    CinematographyTaskSpec(
        "C02", "只看前方道路，保留所有弯道，9:16 竖屏", None, ("turn",), "road_ahead", "road_pov", None, "9:16"
    ),
    CinematographyTaskSpec(
        "C03", "摩托车骑行压弯高光，避免仪表盘遮挡，12秒竖屏", "cycling", ("turn",), "rider", "rider_follow", None, "9:16"
    ),
    CinematographyTaskSpec(
        "C04", "找出摩托车超车和过弯瞬间", "cycling", ("turn", "overtake"), "rider", "rider_follow"
    ),
    CinematographyTaskSpec(
        "C05", "第三人称环境视角记录摩旅风景", "cycling", (), "environment", "third_person_env"
    ),
    CinematographyTaskSpec(
        "C06", "骑行拉远揭示山谷公路", "cycling", (), "environment", "dynamic_reveal", "Reveal"
    ),
    CinematographyTaskSpec(
        "C07", "第一人称道路视角看前方公路急弯", "pov", ("turn",), "road_ahead", "road_pov"
    ),
    CinematographyTaskSpec(
        "C08", "滑雪跳跃和落地瞬间，跟拍滑手", "ski", ("jump", "landing"), "skier", "rider_follow", "Follow"
    ),
    CinematographyTaskSpec(
        "C09", "滑雪大回转过弯，竖屏短视频", "ski", ("turn",), None, None, None, "9:16"
    ),
    CinematographyTaskSpec(
        "C10", "滑雪起跳腾空，不要旋转镜头", "ski", ("jump",), None, None
    ),
    CinematographyTaskSpec(
        "C11", "旅行景观揭示，拉远展现海岸线", "travel", ("scenery_reveal",), "environment", "dynamic_reveal", "Reveal"
    ),
    CinematographyTaskSpec(
        "C12", "旅行记录，保留到达登顶的瞬间", "travel", ("arrival",), None, None
    ),
    CinematographyTaskSpec(
        "C13", "旅拍风景，固定机位观察山景", "travel", (), "environment", "third_person_env", "Static"
    ),
    CinematographyTaskSpec(
        "C14", "家庭亲子互动与拥抱，温馨回忆", "family", ("interaction", "embrace"), None, None
    ),
    CinematographyTaskSpec(
        "C15", "宠物奔跑和玩耍的精彩瞬间", "pets", ("play",), None, None
    ),
    CinematographyTaskSpec(
        "C16", "Follow the rider through the best corners, vertical 9:16", "cycling", ("turn",), "rider", "rider_follow", "Follow", "9:16"
    ),
    CinematographyTaskSpec(
        "C17", "Road ahead POV only, capture every curve", "pov", ("turn",), "road_ahead", "road_pov"
    ),
    CinematographyTaskSpec(
        "C18", "Ski jump and landing action reel", "ski", ("jump", "landing"), None, None
    ),
    CinematographyTaskSpec(
        "C19", "Pull-back reveal of mountain scenery during travel", "travel", (), "environment", "dynamic_reveal", "Reveal"
    ),
    CinematographyTaskSpec(
        "C20", "Bike ride overtake and finish, stable follow", "cycling", ("overtake", "finish"), "rider", "rider_follow", "Follow"
    ),
)


def evaluate_twenty_task_intent_suite() -> dict[str, Any]:
    """Run all 20 cinematography tasks through parse_editing_intent and score exact semantic alignment."""
    rows: list[dict[str, Any]] = []
    full_match = 0
    partial_match = 0
    mismatch = 0
    for spec in TWENTY_TASK_CINEMATOGRAPHY_SUITE:
        parsed = parse_editing_intent(spec.prompt, {}, OutputTarget())
        checks = {
            "scene": spec.expected_scene is None or parsed.scene == spec.expected_scene,
            "events": all(ev in parsed.requested_events for ev in spec.expected_events),
            "subject_focus": spec.expected_subject_focus is None or parsed.subject_focus == spec.expected_subject_focus,
            "viewpoint": spec.expected_viewpoint is None or parsed.viewpoint_preference == spec.expected_viewpoint,
            "camera_action": spec.expected_camera_action is None or parsed.camera_action == spec.expected_camera_action,
            "aspect_ratio": parsed.aspect_ratio == spec.expected_aspect_ratio,
        }
        passed_count = sum(1 for ok in checks.values() if ok)
        if all(checks.values()):
            verdict = "FULL_MATCH"
            full_match += 1
        elif passed_count >= 4:
            verdict = "PARTIAL_MATCH"
            partial_match += 1
        else:
            verdict = "MISMATCH"
            mismatch += 1
        rows.append(
            {
                "task_id": spec.task_id,
                "prompt": spec.prompt,
                "verdict": verdict,
                "checks": checks,
                "parsed": {
                    "scene": parsed.scene,
                    "requested_events": parsed.requested_events,
                    "subject_focus": parsed.subject_focus,
                    "viewpoint_preference": parsed.viewpoint_preference,
                    "camera_action": parsed.camera_action,
                    "aspect_ratio": parsed.aspect_ratio,
                    "framing_constraints": parsed.framing_constraints,
                    "motion_guidance": parsed.motion_guidance,
                },
            }
        )
    return {
        "total_tasks": len(rows),
        "full_match": full_match,
        "partial_match": partial_match,
        "mismatch": mismatch,
        "full_match_rate": round(full_match / max(1, len(rows)), 4),
        "tasks": rows,
        "boundary_note": (
            "Measures deterministic intent/event/subject/viewpoint decomposition; "
            "end-to-end visual quality on real footage requires human creator blind review."
        ),
    }


def compute_cinematography_kpis(
    *,
    event_recalls: Sequence[float] = (),
    subject_visibility_rates: Sequence[float] = (),
    horizon_pass_flags: Sequence[bool] = (),
    motion_smooth_flags: Sequence[bool] = (),
    revision_counts: Sequence[int] = (),
    time_to_first_preview_s: Sequence[float] = (),
    human_preferred_viewpoint_accepted: Sequence[bool] = (),
    human_blind_mos_scores: Sequence[float] = (),
) -> dict[str, Any]:
    """Aggregate the 6 creator cinematography KPIs while keeping unmeasured human gates UNCHECKED."""

    def _mean(values: Sequence[float]) -> Optional[float]:
        return round(sum(values) / len(values), 4) if values else None

    def _rate(flags: Sequence[bool]) -> Optional[float]:
        return round(sum(1 for f in flags if f) / len(flags), 4) if flags else None

    horizon_rate = _rate(horizon_pass_flags)
    motion_rate = _rate(motion_smooth_flags)
    stability_combined = (
        round(0.5 * (horizon_rate + motion_rate), 4)
        if horizon_rate is not None and motion_rate is not None
        else (horizon_rate if horizon_rate is not None else motion_rate)
    )
    return {
        "kpis": {
            "highlight_event_recall": {
                "value": _mean(event_recalls),
                "sample_count": len(event_recalls),
                "status": "MEASURED" if event_recalls else "UNCHECKED",
            },
            "subject_continuous_visibility": {
                "value": _mean(subject_visibility_rates),
                "sample_count": len(subject_visibility_rates),
                "status": "MEASURED" if subject_visibility_rates else "UNCHECKED",
            },
            "preferred_viewpoint_acceptance_rate": {
                "value": _rate(human_preferred_viewpoint_accepted),
                "sample_count": len(human_preferred_viewpoint_accepted),
                "status": "MEASURED" if human_preferred_viewpoint_accepted else "UNCHECKED",
                "requires_human_session": True,
            },
            "horizon_and_motion_stability": {
                "value": stability_combined,
                "horizon_level_rate": horizon_rate,
                "motion_smooth_rate": motion_rate,
                "sample_count": max(len(horizon_pass_flags), len(motion_smooth_flags)),
                "status": "MEASURED" if stability_combined is not None else "UNCHECKED",
            },
            "user_revision_count": {
                "value": _mean([float(x) for x in revision_counts]),
                "sample_count": len(revision_counts),
                "status": "MEASURED" if revision_counts else "UNCHECKED",
            },
            "time_to_first_usable_preview_s": {
                "value": _mean(time_to_first_preview_s),
                "sample_count": len(time_to_first_preview_s),
                "status": "MEASURED" if time_to_first_preview_s else "UNCHECKED",
            },
        },
        "creator_blind_mos": {
            "value": _mean(human_blind_mos_scores),
            "sample_count": len(human_blind_mos_scores),
            "status": "MEASURED" if human_blind_mos_scores else "UNCHECKED",
        },
    }
