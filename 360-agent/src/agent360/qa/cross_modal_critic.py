"""E18 Cross-Modal Consistency Critic (`Scene/Emotion x Camera Motion x Audio Intensity`)."""

from __future__ import annotations

from typing import Sequence

from agent360.director_v2.creative_director import CreativeBrief
from agent360.director_v2.rhythm_and_sound import FiveAxisRhythmAndSoundPlan
from agent360.v2.contracts import CandidateShotV2
from agent360.v2.recipes import QuaternionTrajectory


def detect_cross_modal_mismatch_e18(
    shots: Sequence[CandidateShotV2],
    brief: CreativeBrief,
    rhythm_plan: FiveAxisRhythmAndSoundPlan | None = None,
) -> list[dict[str, object]]:
    """Detect E18 conflicts where calm/warm/contemplative tone collides with violent camera whips or loud audio."""
    calm_domains = {"family", "family_memory", "documentary"}
    is_calm_intent = (
        brief.pacing_curve == "contemplative"
        or brief.subject_domain in calm_domains
        or any(k in (brief.emotional_arc or "").lower() for k in ("warm", "calm", "gentle", "quiet", "温馨", "静谧", "治愈"))
    )
    flagged: list[str] = []
    reasons: list[str] = []

    audio_by_shot = {
        pt.shot_id: pt.audio_intensity
        for pt in (rhythm_plan.points if rhythm_plan is not None else ())
    }

    for s in shots:
        if "cross_modal_mismatch" in s.risk_flags:
            flagged.append(s.shot_id)
            reasons.append(f"{s.shot_id}: flagged cross_modal_mismatch")
            continue
        if is_calm_intent:
            spd = s.motion_recipe.max_angular_speed_deg_s if isinstance(s.motion_recipe, QuaternionTrajectory) else 0.0
            aud = audio_by_shot.get(s.shot_id, 0.0)
            if spd >= 45.0:
                flagged.append(s.shot_id)
                reasons.append(f"{s.shot_id}: calm/warm intent paired with rapid {spd:.1f} deg/s camera whip")
            elif aud >= 0.88 and spd >= 30.0:
                flagged.append(s.shot_id)
                reasons.append(f"{s.shot_id}: calm/warm intent paired with aggressive audio ({aud:.2f}) and fast motion")

    if not flagged:
        return []
    return [
        {
            "code": "E18",
            "level": "L4",
            "severity": "warning",
            "shot_ids": list(dict.fromkeys(flagged)),
            "message": "; ".join(reasons[:3]),
            "remedy": "Align camera angular speed (<= 20 deg/s) and audio intensity with the calm/warm scene mood",
        }
    ]
