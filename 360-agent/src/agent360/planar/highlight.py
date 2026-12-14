"""P2 Planar Highlight Evaluation & P5 Temporal Event Structure.

Implements:
- High-recall event candidate generation (including static scenic & dialogue shots)
- Scene-aware event phase & temporal boundary expansion (Section 8.10)
- Eight-dimension Planar Event Value scoring (Section 8.5), decoupled from Shot Quality
"""

from __future__ import annotations

from typing import Literal, Optional, Sequence

import numpy as np

from agent360.planar.understanding import PlanarRawShot, PlanarUnderstandingReport
from agent360.v2.contracts import (
    EventDescriptorV2,
    EventPhaseV2,
    EventValueScore,
    HighlightCategoryV2,
    HighlightDescriptorV2,
    TimeRangeV2,
    grade_from_score,
)

PlanarEventDimension = Literal[
    "goal_relevance",
    "action_event_change",
    "emotion_interaction",
    "visual_scene_value",
    "uniqueness",
    "event_completeness",
    "audio_value",
    "info_value",
]

PLANAR_EVENT_DIMENSIONS: tuple[PlanarEventDimension, ...] = (
    "goal_relevance",
    "action_event_change",
    "emotion_interaction",
    "visual_scene_value",
    "uniqueness",
    "event_completeness",
    "audio_value",
    "info_value",
)

# Section 8.5 initial scene-dependent weights (each sums to 1.0)
PLANAR_SCENE_WEIGHTS: dict[str, dict[PlanarEventDimension, float]] = {
    "sports": {
        "goal_relevance": 0.20,
        "action_event_change": 0.30,
        "emotion_interaction": 0.08,
        "visual_scene_value": 0.05,
        "uniqueness": 0.08,
        "event_completeness": 0.14,
        "audio_value": 0.10,
        "info_value": 0.05,
    },
    "family": {
        "goal_relevance": 0.18,
        "action_event_change": 0.12,
        "emotion_interaction": 0.30,
        "visual_scene_value": 0.08,
        "uniqueness": 0.08,
        "event_completeness": 0.12,
        "audio_value": 0.08,
        "info_value": 0.04,
    },
    "travel": {
        "goal_relevance": 0.18,
        "action_event_change": 0.10,
        "emotion_interaction": 0.10,
        "visual_scene_value": 0.30,
        "uniqueness": 0.12,
        "event_completeness": 0.10,
        "audio_value": 0.05,
        "info_value": 0.05,
    },
    "aerial": {
        "goal_relevance": 0.18,
        "action_event_change": 0.12,
        "emotion_interaction": 0.02,
        "visual_scene_value": 0.36,
        "uniqueness": 0.12,
        "event_completeness": 0.14,
        "audio_value": 0.02,
        "info_value": 0.04,
    },
    "interview": {
        "goal_relevance": 0.20,
        "action_event_change": 0.04,
        "emotion_interaction": 0.16,
        "visual_scene_value": 0.04,
        "uniqueness": 0.08,
        "event_completeness": 0.14,
        "audio_value": 0.12,
        "info_value": 0.22,
    },
    "tutorial": {
        "goal_relevance": 0.20,
        "action_event_change": 0.12,
        "emotion_interaction": 0.02,
        "visual_scene_value": 0.06,
        "uniqueness": 0.06,
        "event_completeness": 0.18,
        "audio_value": 0.10,
        "info_value": 0.26,
    },
    "pets": {
        "goal_relevance": 0.18,
        "action_event_change": 0.22,
        "emotion_interaction": 0.26,
        "visual_scene_value": 0.08,
        "uniqueness": 0.10,
        "event_completeness": 0.10,
        "audio_value": 0.04,
        "info_value": 0.02,
    },
    "default": {
        "goal_relevance": 0.20,
        "action_event_change": 0.18,
        "emotion_interaction": 0.14,
        "visual_scene_value": 0.14,
        "uniqueness": 0.08,
        "event_completeness": 0.12,
        "audio_value": 0.08,
        "info_value": 0.06,
    },
}

# Section 9.2 default planar event duration windows (ns)
PLANAR_DURATION_WINDOWS_NS: dict[str, tuple[int, int]] = {
    "sports": (3_000_000_000, 7_000_000_000),
    "family": (4_000_000_000, 10_000_000_000),
    "travel": (4_000_000_000, 9_000_000_000),
    "aerial": (6_000_000_000, 15_000_000_000),
    "interview": (5_000_000_000, 30_000_000_000),
    "tutorial": (4_000_000_000, 20_000_000_000),
    "pets": (2_000_000_000, 7_000_000_000),
    "default": (3_000_000_000, 9_000_000_000),
}


def score_planar_event_value(
    dimensions: dict[str, float],
    *,
    scene_profile: str = "default",
    rationale: str = "",
) -> EventValueScore:
    """Compute weighted 0-100 Event Value score strictly independent of Shot Quality."""
    weights = PLANAR_SCENE_WEIGHTS.get(scene_profile, PLANAR_SCENE_WEIGHTS["default"])
    normalized_dims: dict[str, float] = {}
    total = 0.0
    for dim, weight in weights.items():
        val = max(0.0, min(100.0, float(dimensions.get(dim, 50.0))))
        normalized_dims[dim] = round(val, 2)
        total += val * weight
    total = round(max(0.0, min(100.0, total)), 2)
    return EventValueScore(
        score=total,
        grade=grade_from_score(total),
        dimensions=normalized_dims,
        weights=dict(weights),
        scene_profile=scene_profile,
        rationale=rationale or f"Planar 8-dim event value ({scene_profile}): {total:.1f}",
    )


def _expand_event_phases(
    start_ns: int,
    peak_ns: int,
    end_ns: int,
    *,
    scene_profile: str,
    max_duration_ns: int,
) -> tuple[int, int, list[EventPhaseV2]]:
    """Build setup -> peak -> outcome/reaction phases without truncating action or speech."""
    span = max(1, end_ns - start_ns)
    # Scene-aware padding around peak
    if scene_profile == "sports":
        setup_end = max(start_ns + 1, min(peak_ns, start_ns + int(span * 0.30)))
        peak_end = max(setup_end + 1, min(end_ns - 1, start_ns + int(span * 0.72)))
    elif scene_profile in ("family", "pets"):
        setup_end = max(start_ns + 1, min(peak_ns, start_ns + int(span * 0.25)))
        peak_end = max(setup_end + 1, min(end_ns - 1, start_ns + int(span * 0.65)))
    else:
        setup_end = max(start_ns + 1, start_ns + int(span * 0.25))
        peak_end = max(setup_end + 1, start_ns + int(span * 0.75))

    if end_ns <= peak_end:
        return start_ns, max(start_ns + 1, end_ns), [
            EventPhaseV2(phase="peak", start_ns=start_ns, end_ns=max(start_ns + 1, end_ns))
        ]
    phases = [
        EventPhaseV2(phase="setup", start_ns=start_ns, end_ns=setup_end),
        EventPhaseV2(phase="peak", start_ns=setup_end, end_ns=peak_end),
        EventPhaseV2(
            phase="reaction" if scene_profile in ("family", "pets") else "outcome",
            start_ns=peak_end,
            end_ns=end_ns,
        ),
    ]
    return start_ns, end_ns, phases


def _goal_keywords_match(user_goal: str, categories: Sequence[HighlightCategoryV2], text: str) -> float:
    if not user_goal.strip():
        return 75.0
    goal = user_goal.lower()
    score = 65.0
    if any(k in goal for k in ("action", "sport", "jump", "ski", "运动", "滑雪", "动作", "酷")) and "action" in categories:
        score += 25.0
    if any(k in goal for k in ("family", "kid", "daughter", "laugh", "家庭", "女儿", "笑", "感动")) and (
        "emotion" in categories or "interaction" in categories or "memory" in categories
    ):
        score += 25.0
    if any(k in goal for k in ("scenery", "sunset", "landscape", "drone", "风景", "航拍", "日落")) and "visual" in categories:
        score += 25.0
    if any(k in goal for k in ("talk", "interview", "quote", "访谈", "对话", "金句")) and "dialogue" in categories:
        score += 25.0
    if any(k in goal for k in ("tutorial", "step", "how", "教程", "步骤")) and "knowledge" in categories:
        score += 25.0
    if text and any(token in text.lower() for token in goal.split() if len(token) >= 2):
        score += 10.0
    return min(100.0, score)


def discover_planar_events(
    report: PlanarUnderstandingReport,
    *,
    user_goal: str = "",
) -> tuple[list[EventDescriptorV2], list[HighlightDescriptorV2]]:
    """PLN-207/208/209: Generate high-recall planar events with phases and 8-dim Event Value."""
    scene = report.scene_profile
    min_win_ns, max_win_ns = PLANAR_DURATION_WINDOWS_NS.get(scene, PLANAR_DURATION_WINDOWS_NS["default"])
    events: list[EventDescriptorV2] = []
    highlights: list[HighlightDescriptorV2] = []

    # 1. Utterance-driven dialogue / knowledge events (never cut mid-sentence!)
    for idx, utt in enumerate(report.utterances):
        start_ns = max(0, int(utt["start_ns"]))
        end_ns = min(report.duration_ns, max(start_ns + 500_000_000, int(utt["end_ns"])))
        text = str(utt.get("text", "")).strip()
        categories: list[HighlightCategoryV2] = ["dialogue"]
        if scene == "tutorial" or any(k in text.lower() for k in ("step", "key", "first", "步骤", "重点")):
            categories.append("knowledge")
        subjs = [
            t.subject_id
            for t in report.subject_tracks
            if any(start_ns <= obs.media_time_ns <= end_ns for obs in t.observations)
        ]
        dims = {
            "goal_relevance": _goal_keywords_match(user_goal, categories, text),
            "action_event_change": 45.0,
            "emotion_interaction": 72.0 if "!" in text or "?" in text else 60.0,
            "visual_scene_value": 58.0,
            "uniqueness": 70.0,
            "event_completeness": 92.0,  # Complete sentence boundary
            "audio_value": 85.0,
            "info_value": min(98.0, 65.0 + min(30.0, len(text) * 0.4)),
        }
        ev_val = score_planar_event_value(dims, scene_profile=scene, rationale=f"Complete utterance: {text[:60]}")
        ev_id = f"{report.asset_id}_utt_{idx + 1:03d}"
        _, _, phases = _expand_event_phases(
            start_ns, (start_ns + end_ns) // 2, end_ns, scene_profile=scene, max_duration_ns=max_win_ns
        )
        events.append(
            EventDescriptorV2(
                event_id=ev_id,
                asset_id=report.asset_id,
                engine="PLANAR",
                categories=categories,
                scene_profile=scene,
                source_range=TimeRangeV2(start_ns=start_ns, end_ns=end_ns),
                phases=phases,
                subject_ids=subjs,
                description=text or "Spoken dialogue segment",
                confidence=float(utt.get("confidence", 0.8)),
                evidence_refs=[f"asr.{utt.get('utterance_id', idx)}"],
                event_value=ev_val,
                utterance_text=text,
            )
        )

    # 2. Visual, action, camera-movement, and scenic events inside each raw shot
    # A long continuous raw shot can yield multiple events; calm scenic shots are NEVER discarded.
    for shot_idx, raw_shot in enumerate(report.raw_shots):
        shot_dur = raw_shot.end_ns - raw_shot.start_ns
        if shot_dur < 500_000_000:
            continue
        sub_ranges: list[tuple[int, int]] = []
        if shot_dur <= max_win_ns:
            sub_ranges.append((raw_shot.start_ns, raw_shot.end_ns))
        else:
            cursor = raw_shot.start_ns
            step_ns = max(min_win_ns, min(max_win_ns, shot_dur // max(2, int(round(shot_dur / max_win_ns)))))
            while cursor < raw_shot.end_ns:
                seg_end = min(raw_shot.end_ns, cursor + step_ns)
                if seg_end - cursor >= 800_000_000 or not sub_ranges:
                    sub_ranges.append((cursor, seg_end))
                cursor = seg_end

        for seg_idx, (seg_start, seg_end) in enumerate(sub_ranges):
            seg_motion = [
                m for m in report.motion_samples if seg_start <= m.media_time_ns < seg_end
            ]
            local_vals = [m.local_motion for m in seg_motion]
            global_vals = [m.global_speed for m in seg_motion]
            subject_motion_frames = sum(1 for m in seg_motion if m.motion_class == "SUBJECT_MOTION")
            intentional_cam_frames = sum(1 for m in seg_motion if m.motion_class == "INTENTIONAL_CAMERA_MOTION")
            shaky_frames = sum(1 for m in seg_motion if m.motion_class == "ACCIDENTAL_CAMERA_MOTION")
            env_frames = sum(1 for m in seg_motion if m.motion_class == "ENVIRONMENTAL_MOTION")
            total_m = max(1, len(seg_motion))

            mean_local = float(np.mean(local_vals)) if local_vals else 0.0
            peak_idx = int(np.argmax(local_vals)) if local_vals else 0
            peak_ns = seg_motion[peak_idx].media_time_ns if seg_motion else (seg_start + seg_end) // 2

            audio_peaks_in_seg = [
                t for t in report.audio_peak_times_ns if seg_start <= t <= seg_end
            ]
            ocr_in_seg = [
                r for r in report.ocr_regions if seg_start <= int(r["media_time_ns"]) <= seg_end
            ]
            subjs = [
                t.subject_id
                for t in report.subject_tracks
                if any(seg_start <= obs.media_time_ns <= seg_end for obs in t.observations)
            ]

            categories = []
            if subject_motion_frames / total_m >= 0.25 or mean_local >= 0.04:
                categories.append("action")
            if len(subjs) >= 2:
                categories.append("interaction")
            if intentional_cam_frames / total_m >= 0.30 or env_frames / total_m >= 0.25 or not subjs:
                categories.append("visual")
            if audio_peaks_in_seg:
                categories.append("sensory" if not subjs else "emotion")
            if ocr_in_seg:
                categories.append("knowledge")
            if not categories:
                categories.append("visual")
            # Preserve unique order
            categories = list(dict.fromkeys(categories))

            # NOTE: Technical defects (like shakiness) are NOT used to zero out Event Value!
            # Event Value evaluates content/action/emotion/visual scene value independently.
            action_score = min(100.0, 42.0 + mean_local * 550.0 + (15.0 if subject_motion_frames / total_m >= 0.3 else 0.0))
            visual_score = min(
                100.0,
                50.0
                + raw_shot.exposure_score * 25.0
                + (15.0 if intentional_cam_frames / total_m >= 0.3 else 0.0)
                + (10.0 if env_frames / total_m >= 0.2 else 0.0),
            )
            emotion_score = min(
                100.0,
                45.0
                + (20.0 if len(subjs) >= 2 else (10.0 if subjs else 0.0))
                + (18.0 if audio_peaks_in_seg else 0.0),
            )
            audio_score = min(100.0, 45.0 + len(audio_peaks_in_seg) * 20.0)
            info_score = min(100.0, 40.0 + len(ocr_in_seg) * 22.0)
            completeness = 88.0 if (seg_end - seg_start) >= min(min_win_ns, 2_000_000_000) else 65.0
            uniqueness = 76.0 if (seg_idx == 0 or mean_local >= 0.06 or intentional_cam_frames > 0) else 62.0

            dims = {
                "goal_relevance": _goal_keywords_match(user_goal, categories, ""),
                "action_event_change": action_score,
                "emotion_interaction": emotion_score,
                "visual_scene_value": visual_score,
                "uniqueness": uniqueness,
                "event_completeness": completeness,
                "audio_value": audio_score,
                "info_value": info_score,
            }
            ev_val = score_planar_event_value(
                dims,
                scene_profile=scene,
                rationale=(
                    f"Planar segment ({raw_shot.native_camera_motion}, "
                    f"local_motion={mean_local:.3f}, shaky_ratio={shaky_frames/total_m:.2f})"
                ),
            )
            _, _, phases = _expand_event_phases(
                seg_start, peak_ns, seg_end, scene_profile=scene, max_duration_ns=max_win_ns
            )
            ev_id = f"{report.asset_id}_ev_{shot_idx + 1:02d}_{seg_idx + 1:02d}"
            events.append(
                EventDescriptorV2(
                    event_id=ev_id,
                    asset_id=report.asset_id,
                    engine="PLANAR",
                    categories=categories,
                    scene_profile=scene,
                    source_range=TimeRangeV2(start_ns=seg_start, end_ns=seg_end),
                    phases=phases,
                    subject_ids=subjs,
                    description=f"Planar {', '.join(categories)} event ({raw_shot.native_camera_motion})",
                    confidence=round(min(0.95, 0.55 + 0.35 * (ev_val.score / 100.0)), 4),
                    evidence_refs=[raw_shot.raw_shot_id],
                    event_value=ev_val,
                )
            )

    # Convert events to Layer 2 HighlightDescriptorV2
    for idx, ev in enumerate(events):
        assert ev.event_value is not None
        score = ev.event_value.score
        retention = "strong" if score >= 80.0 else ("normal" if score >= 62.0 else "general")
        highlights.append(
            HighlightDescriptorV2(
                highlight_id=f"hl_{ev.event_id}",
                event_id=ev.event_id,
                asset_id=ev.asset_id,
                engine="PLANAR",
                categories=list(ev.categories),
                event_value=ev.event_value,
                retention=retention,  # type: ignore[arg-type]
                selected=score >= 55.0 or idx == 0,
                reason=ev.event_value.rationale,
            )
        )
    return events, highlights
