"""Event understanding: spherical tracking, multi-modal windows, phases and categories."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

import numpy as np

from agent360.highlight.contracts import (
    EventCandidate,
    EventPhaseRange,
    SignalEvidence,
)
from agent360.highlight.taxonomy import (
    HIGHLIGHT_CATEGORIES,
    MIN_PHASE_NS,
    PHASE_RATIOS,
    EventPhase,
    HighlightCategory,
    SceneProfile,
    canonical_scene,
    category_for_event_type,
    phase_ratios,
)
from agent360.spatial.cinematography import assess_spherical_hazards
from agent360.spatial.graph import Observation, SpatialGraph

SIGNAL_KINDS = {
    "visual_change": "visual_change",
    "visual": "visual_change",
    "motion_peak": "motion_peak",
    "motion": "motion_peak",
    "audio_peak": "audio_peak",
    "audio": "audio_peak",
    "pose_change": "pose_change",
    "pose": "pose_change",
    "scene_change": "scene_change",
    "scene": "scene_change",
    "imu": "imu",
    "semantic": "semantic",
}
SEAM_DOT_THRESHOLD = -0.95
MAX_TRACK_GAP_NS = 1_500_000_000


@dataclass
class SubjectKinematics:
    subject_id: str
    observations: list[Observation]
    peak_speed_rad_s: float = 0.0
    mean_speed_rad_s: float = 0.0
    peak_time_ns: int = 0
    peak_direction_xyz: tuple[float, float, float] = (0.0, 0.0, 1.0)
    start_direction_xyz: tuple[float, float, float] = (0.0, 0.0, 1.0)
    end_direction_xyz: tuple[float, float, float] = (0.0, 0.0, 1.0)
    mean_angular_radius_rad: float = 0.0
    max_angular_radius_rad: float = 0.0
    min_spherical_safety: float = 1.0
    seam_crossed: bool = False
    max_gap_ns: int = 0
    path_length_rad: float = 0.0
    direction_change_deg: float = 0.0
    speed_series: list[tuple[int, float]] = field(default_factory=list)

    @property
    def observation_count(self) -> int:
        return len(self.observations)


def _normalize(vector: Sequence[float]) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float64)
    magnitude = float(np.linalg.norm(array))
    if not np.isfinite(magnitude) or magnitude < 1e-12:
        raise ValueError("direction must be a finite non-zero vector")
    return array / magnitude


def _angle_deg(left: Sequence[float], right: Sequence[float]) -> float:
    return math.degrees(
        math.acos(max(-1.0, min(1.0, float(np.dot(_normalize(left), _normalize(right))))))
    )


def _slerp_direction(start: Sequence[float], end: Sequence[float], fraction: float) -> np.ndarray:
    first = _normalize(start)
    second = _normalize(end)
    dot = max(-1.0, min(1.0, float(np.dot(first, second))))
    if dot > 0.999999:
        return _normalize(first + fraction * (second - first))
    if dot < -0.999999:
        helper = np.array([0.0, 1.0, 0.0])
        if abs(float(np.dot(first, helper))) > 0.9:
            helper = np.array([1.0, 0.0, 0.0])
        axis = _normalize(np.cross(first, helper))
        return _normalize(first * math.cos(math.pi * fraction) + axis * math.sin(math.pi * fraction))
    angle = math.acos(dot)
    sine = math.sin(angle)
    return _normalize(
        (math.sin((1.0 - fraction) * angle) * first + math.sin(fraction * angle) * second) / sine
    )


def interpolate_direction(observations: Sequence[Observation], media_time_ns: int) -> np.ndarray:
    """Interpolate a tracked subject on the sphere, never in ERP image coordinates."""
    ordered = sorted(observations, key=lambda item: item.media_time_ns)
    if not ordered:
        raise ValueError("subject track has no observations")
    if media_time_ns <= ordered[0].media_time_ns:
        return _normalize(ordered[0].direction_xyz)
    if media_time_ns >= ordered[-1].media_time_ns:
        return _normalize(ordered[-1].direction_xyz)
    for start, end in zip(ordered, ordered[1:]):
        if start.media_time_ns <= media_time_ns <= end.media_time_ns:
            span = max(1, end.media_time_ns - start.media_time_ns)
            fraction = (media_time_ns - start.media_time_ns) / span
            return _slerp_direction(start.direction_xyz, end.direction_xyz, fraction)
    raise AssertionError("unreachable interpolation state")


def _arc_angle(start: Sequence[float], end: Sequence[float]) -> float:
    return math.acos(max(-1.0, min(1.0, float(np.dot(_normalize(start), _normalize(end))))))


def subject_kinematics(
    graph: SpatialGraph,
    start_ns: int,
    end_ns: int,
) -> dict[str, SubjectKinematics]:
    """Compute spherical kinematics per subject inside a time window."""
    result: dict[str, SubjectKinematics] = {}
    for obj in graph.objects:
        observations = sorted(
            (
                observation
                for track in obj.tracks
                for observation in track.observations
                if start_ns <= observation.media_time_ns <= end_ns
            ),
            key=lambda item: item.media_time_ns,
        )
        if not observations:
            continue
        speeds: list[tuple[int, float]] = []
        seam_crossed = False
        path_length = 0.0
        direction_change = 0.0
        max_gap = 0
        safety = 1.0
        for index, observation in enumerate(observations):
            hazard = assess_spherical_hazards(
                observation.direction_xyz, observation.angular_radius_rad
            )
            safety = min(safety, float(hazard["spherical_safety_score"]))
            if index == 0:
                continue
            previous = observations[index - 1]
            dt = (observation.media_time_ns - previous.media_time_ns) / 1_000_000_000
            max_gap = max(max_gap, observation.media_time_ns - previous.media_time_ns)
            if dt <= 1e-6:
                continue
            angle = _arc_angle(previous.direction_xyz, observation.direction_xyz)
            path_length += angle
            direction_change = max(direction_change, math.degrees(angle))
            if float(np.dot(_normalize(previous.direction_xyz), _normalize(observation.direction_xyz))) < SEAM_DOT_THRESHOLD:
                seam_crossed = True
            speeds.append((observation.media_time_ns, angle / dt))
        peak_time_ns, peak_speed = max(speeds, key=lambda item: item[1]) if speeds else (
            observations[len(observations) // 2].media_time_ns,
            0.0,
        )
        result[obj.object_id] = SubjectKinematics(
            subject_id=obj.object_id,
            observations=observations,
            peak_speed_rad_s=peak_speed,
            mean_speed_rad_s=float(np.mean([speed for _, speed in speeds])) if speeds else 0.0,
            peak_time_ns=peak_time_ns,
            peak_direction_xyz=tuple(interpolate_direction(observations, peak_time_ns).tolist()),
            start_direction_xyz=observations[0].direction_xyz,
            end_direction_xyz=observations[-1].direction_xyz,
            mean_angular_radius_rad=float(
                np.mean([observation.angular_radius_rad for observation in observations])
            ),
            max_angular_radius_rad=max(observation.angular_radius_rad for observation in observations),
            min_spherical_safety=safety,
            seam_crossed=seam_crossed,
            max_gap_ns=max_gap,
            path_length_rad=path_length,
            direction_change_deg=direction_change,
            speed_series=speeds,
        )
    return result


def _signal_kind(value: str) -> str:
    return SIGNAL_KINDS.get(str(value).casefold(), "visual_change")


def _signal_event_type(item: dict | SignalEvidence) -> Optional[str]:
    if isinstance(item, SignalEvidence):
        return item.event_type
    event = item.get("event")
    if isinstance(event, dict):
        value = event.get("type")
        if value:
            return str(value)
    for key in ("event_type", "type", "kind"):
        value = item.get(key)
        if value:
            return str(value)
    return None


def normalize_signals(
    signals: Iterable[dict],
    source_duration_ns: int,
) -> list[SignalEvidence]:
    normalized: list[SignalEvidence] = []
    for index, item in enumerate(signals):
        raw_range = item.get("source_range_ns")
        if not raw_range or len(raw_range) != 2:
            continue
        start_ns = max(0, int(raw_range[0]))
        end_ns = min(source_duration_ns, int(raw_range[1]))
        if end_ns <= start_ns:
            continue
        kind = _signal_kind(str(item.get("kind") or item.get("event_kind") or _signal_event_type(item) or "visual_change"))
        status = str(item.get("status") or "INFERRED")
        if status not in ("OBSERVED", "INFERRED", "UNKNOWN", "CONFLICTED", "HUMAN_VERIFIED"):
            status = "INFERRED"
        normalized.append(
            SignalEvidence(
                signal_id=str(item.get("signal_id") or item.get("candidate_id") or f"signal_{index:04d}"),
                kind=kind,  # type: ignore[arg-type]
                source_range_ns=(start_ns, end_ns),
                strength=max(0.0, float(item.get("signal_strength") or item.get("strength") or 0.0)),
                event_type=_signal_event_type(item),
                description=str(item.get("description") or ""),
                status=status,  # type: ignore[arg-type]
            )
        )
    return normalized


def merge_signal_windows(
    signals: Sequence[SignalEvidence],
    *,
    merge_gap_ns: int = 400_000_000,
) -> list[list[SignalEvidence]]:
    if not signals:
        return []
    ordered = sorted(signals, key=lambda item: (item.source_range_ns[0], item.source_range_ns[1]))
    windows: list[list[SignalEvidence]] = [[ordered[0]]]
    for signal in ordered[1:]:
        current_end = max(item.source_range_ns[1] for item in windows[-1])
        if signal.source_range_ns[0] <= current_end + merge_gap_ns:
            windows[-1].append(signal)
        else:
            windows.append([signal])
    return windows


def segment_phases(
    start_ns: int,
    end_ns: int,
    peak_center_ns: int,
    *,
    category: HighlightCategory = "action",
) -> list[EventPhaseRange]:
    """Split an event into ordered, disjoint five-stage ranges around its peak."""
    if end_ns <= start_ns:
        raise ValueError("event range must be non-empty")
    duration_ns = end_ns - start_ns
    if duration_ns < 5 * MIN_PHASE_NS:
        return [EventPhaseRange(phase="peak", start_ns=start_ns, end_ns=end_ns)]

    ratios = phase_ratios(category)
    peak_duration = max(MIN_PHASE_NS, int(round(duration_ns * ratios["peak"])))
    peak_start = int(round(peak_center_ns - peak_duration / 2))
    peak_start = max(start_ns + MIN_PHASE_NS, min(end_ns - MIN_PHASE_NS - peak_duration, peak_start))
    peak_end = min(end_ns - MIN_PHASE_NS, peak_start + peak_duration)
    if peak_end - peak_start < MIN_PHASE_NS:
        peak_start = max(start_ns, end_ns - MIN_PHASE_NS)
        peak_end = end_ns

    pre_total = peak_start - start_ns
    post_total = end_ns - peak_end
    phases: list[EventPhaseRange] = []

    def add(phase: EventPhase, left: int, right: int) -> None:
        if right - left >= MIN_PHASE_NS:
            phases.append(EventPhaseRange(phase=phase, start_ns=left, end_ns=right))

    if pre_total >= 2 * MIN_PHASE_NS:
        prelude_share = ratios["prelude"] / max(1e-9, ratios["prelude"] + ratios["build_up"])
        prelude_end = start_ns + max(MIN_PHASE_NS, int(round(pre_total * prelude_share)))
        prelude_end = min(peak_start - MIN_PHASE_NS, prelude_end)
        add("prelude", start_ns, prelude_end)
        add("build_up", prelude_end, peak_start)
    elif pre_total > 0:
        add("build_up", start_ns, peak_start)

    phases.append(EventPhaseRange(phase="peak", start_ns=peak_start, end_ns=peak_end))

    if post_total >= 2 * MIN_PHASE_NS:
        reaction_share = ratios["reaction"] / max(1e-9, ratios["reaction"] + ratios["resolution"])
        reaction_end = peak_end + max(MIN_PHASE_NS, int(round(post_total * reaction_share)))
        reaction_end = min(end_ns - MIN_PHASE_NS, reaction_end)
        add("reaction", peak_end, reaction_end)
        add("resolution", reaction_end, end_ns)
    elif post_total > 0:
        add("reaction", peak_end, end_ns)
    return phases


def _category_multilabel(
    *,
    scene: SceneProfile,
    event_type: Optional[str],
    kinematics: Sequence[SubjectKinematics],
    signals: Sequence[SignalEvidence],
    relations: dict[tuple[str, str], float],
    audio_cues: Sequence[dict],
) -> list[HighlightCategory]:
    categories: set[HighlightCategory] = set()
    if event_type:
        categories.add(category_for_event_type(event_type))

    peak_speed = max((item.peak_speed_rad_s for item in kinematics), default=0.0)
    max_radius = max((item.mean_angular_radius_rad for item in kinematics), default=0.0)
    kinds = {signal.kind for signal in signals}
    strengths = {signal.kind: signal.strength for signal in signals}
    cue_types = {
        str(cue.get("cue_type") or cue.get("type") or "").casefold()
        for cue in audio_cues
        if cue
    }
    has_voice = any("voice" in cue or "speech" in cue for cue in cue_types)
    has_cheer = any("cheer" in cue or "applause" in cue or "laugh" in cue for cue in cue_types)
    close_pair = any(angle <= 40.0 for angle in relations.values())

    if peak_speed >= 0.45 or "motion_peak" in kinds or "imu" in kinds:
        categories.add("action")
    if scene in ("travel", "diving") and peak_speed < 0.45:
        categories.add("scenery")
    if "scene_change" in kinds and strengths.get("scene_change", 0.0) >= 0.25:
        categories.add("scenery")
    if has_voice or has_cheer or event_type in {"reaction", "embrace", "celebration", "applause"}:
        categories.add("emotion")
    if len(kinematics) >= 2 and close_pair:
        categories.add("interaction")
    if event_type in {"interaction", "group_reaction", "play", "first_time"}:
        categories.add("interaction")
    if scene in ("travel", "diving") and (
        event_type in {"exploration", "terrain_change", "scenery_reveal", "arrival"}
        or "scene_change" in kinds
    ):
        categories.add("discovery")
    if event_type in {"unexpected_action", "entrance", "obstacle"} or (
        "visual_change" in kinds and strengths.get("visual_change", 0.0) >= 0.55
    ):
        categories.add("surprise")
    if event_type in {"finish", "arrival", "celebration"}:
        categories.add("achievement")
    if not categories:
        categories.add("action" if peak_speed >= 0.3 else "scenery")
    if max_radius > 1.15:
        categories.discard("action")
        categories.add("scenery")
    return [category for category in HIGHLIGHT_CATEGORIES if category in categories]


def _relations_between(
    kinematics: dict[str, SubjectKinematics],
) -> dict[tuple[str, str], float]:
    relations: dict[tuple[str, str], float] = {}
    subject_ids = sorted(kinematics)
    for index, left_id in enumerate(subject_ids):
        for right_id in subject_ids[index + 1:]:
            left = kinematics[left_id]
            right = kinematics[right_id]
            start = max(left.observations[0].media_time_ns, right.observations[0].media_time_ns)
            end = min(left.observations[-1].media_time_ns, right.observations[-1].media_time_ns)
            if end <= start:
                continue
            angles = []
            for observation in left.observations:
                if not start <= observation.media_time_ns <= end:
                    continue
                nearest = min(
                    right.observations,
                    key=lambda item: abs(item.media_time_ns - observation.media_time_ns),
                )
                if abs(nearest.media_time_ns - observation.media_time_ns) <= 500_000_000:
                    angles.append(_angle_deg(observation.direction_xyz, nearest.direction_xyz))
            if angles:
                relations[(left_id, right_id)] = min(angles)
    return relations


def _infer_scene(
    explicit: Optional[SceneProfile],
    categories: Sequence[HighlightCategory],
    kinematics: Sequence[SubjectKinematics],
) -> SceneProfile:
    if explicit:
        return canonical_scene(explicit)
    # Never guess a specific sport (such as "ski") purely from angular speed;
    # fall back to the neutral "event" profile when high-speed action has no explicit sport evidence.
    if "action" in categories and max((item.peak_speed_rad_s for item in kinematics), default=0.0) >= 0.45:
        return "event"
    if "interaction" in categories and len(kinematics) >= 2:
        return "group" if len(kinematics) >= 3 else "family"
    if "emotion" in categories:
        return "family"
    if "discovery" in categories:
        return "travel"
    return "travel"


def _event_confidence(
    signals: Sequence[SignalEvidence],
    kinematics: Sequence[SubjectKinematics],
    *,
    audio_available: bool,
) -> float:
    kinds = {signal.kind for signal in signals}
    confidence = 0.36
    confidence += min(0.24, 0.06 * len(kinds))
    confidence += 0.10 if kinematics else 0.0
    confidence += 0.06 if any(item.seam_crossed for item in kinematics) else 0.0
    confidence += 0.08 if audio_available else 0.0
    if any(item.max_gap_ns > MAX_TRACK_GAP_NS for item in kinematics):
        confidence -= 0.12
    return round(max(0.05, min(0.95, confidence)), 4)


def _renderability(kinematics: Sequence[SubjectKinematics]) -> str:
    if not kinematics:
        return "UNKNOWN"
    safety = min(item.min_spherical_safety for item in kinematics)
    if safety >= 0.6:
        return "VIABLE"
    if safety >= 0.25:
        return "LIMITED"
    return "UNUSABLE"


def _value_hints(
    *,
    categories: Sequence[HighlightCategory],
    kinematics: Sequence[SubjectKinematics],
    signals: Sequence[SignalEvidence],
    relations: dict[tuple[str, str], float],
    confidence: float,
) -> dict[str, float]:
    peak_speed = max((item.peak_speed_rad_s for item in kinematics), default=0.0)
    max_strength = max((signal.strength for signal in signals), default=0.0)
    kinds = len({signal.kind for signal in signals})
    close_pair = min(relations.values(), default=180.0) <= 40.0
    intensity = min(
        5.0,
        2.2
        + min(2.2, peak_speed * 2.0)
        + min(1.1, max_strength * 0.9)
        + (0.6 if "action" in categories else 0.0),
    )
    importance = min(
        5.0,
        2.6
        + 2.4 * confidence
        + (0.5 if "achievement" in categories else 0.0)
        + (0.4 if "surprise" in categories else 0.0),
    )
    completeness = min(5.0, 2.6 + 0.50 * kinds + (0.4 if len(kinematics) >= 2 else 0.0))
    novelty = min(
        5.0,
        2.4
        + 0.38 * kinds
        + (0.6 if "surprise" in categories else 0.0)
        + (0.4 if "discovery" in categories else 0.0),
    )
    environment = min(
        5.0,
        2.6
        + (0.9 if "scenery" in categories else 0.0)
        + (0.6 if "discovery" in categories else 0.0)
        + (0.5 if close_pair else 0.0),
    )
    return {
        "event_importance": round(importance, 4),
        "action_emotion_intensity": round(intensity, 4),
        "narrative_completeness": round(completeness, 4),
        "rarity_novelty": round(novelty, 4),
        "subject_environment": round(environment, 4),
        "evidence_confidence": round(confidence * 5.0, 4),
    }


def discover_events(
    graph: SpatialGraph,
    signals: Sequence[dict],
    *,
    source_duration_ns: int,
    scene_profile: Optional[SceneProfile] = None,
    goal_categories: Sequence[HighlightCategory] = (),
    audio_cues: Sequence[dict] = (),
    merge_gap_ns: int = 400_000_000,
) -> list[EventCandidate]:
    """Discover high-recall event candidates from multi-modal signals and spherical tracks."""
    if source_duration_ns <= 0:
        raise ValueError("source duration must be positive")
    normalized = normalize_signals(signals, source_duration_ns)
    windows = merge_signal_windows(normalized, merge_gap_ns=merge_gap_ns)
    if not windows:
        return []

    events: list[EventCandidate] = []
    for index, window in enumerate(windows):
        start_ns = min(signal.source_range_ns[0] for signal in window)
        end_ns = max(signal.source_range_ns[1] for signal in window)
        kinematics = subject_kinematics(graph, start_ns, end_ns)
        relations = _relations_between(kinematics)
        event_type = next(
            (value for value in (_signal_event_type(item) for item in window) if value),
            None,
        )
        hint_categories: list[HighlightCategory] = (
            [category_for_event_type(event_type)] if event_type else []
        )
        scene = _infer_scene(scene_profile, hint_categories, list(kinematics.values()))
        categories = _category_multilabel(
            scene=scene,
            event_type=event_type,
            kinematics=list(kinematics.values()),
            signals=window,
            relations=relations,
            audio_cues=audio_cues,
        )
        scene = _infer_scene(scene_profile, categories, list(kinematics.values()))
        categories = _category_multilabel(
            scene=scene,
            event_type=event_type,
            kinematics=list(kinematics.values()),
            signals=window,
            relations=relations,
            audio_cues=audio_cues,
        )
        peak_candidates = [
            (max(signal.strength, 1e-9), signal.source_range_ns[0]) for signal in window
        ]
        peak_candidates.extend(
            (item.peak_speed_rad_s * 10.0, item.peak_time_ns) for item in kinematics.values()
        )
        _, peak_time_ns = max(peak_candidates, key=lambda item: item[0])
        peak_time_ns = max(start_ns, min(end_ns - 1, peak_time_ns))
        phases = segment_phases(
            start_ns,
            end_ns,
            peak_time_ns,
            category=categories[0],
        )
        confidence = _event_confidence(
            window,
            list(kinematics.values()),
            audio_available=bool(audio_cues),
        )
        hints = _value_hints(
            categories=categories,
            kinematics=list(kinematics.values()),
            signals=window,
            relations=relations,
            confidence=confidence,
        )
        subjects = []
        for subject_index, item in enumerate(kinematics.values()):
            subjects.append(
                {
                    "subject_id": item.subject_id,
                    "role": "primary" if subject_index == 0 else "secondary",
                    "confidence": round(min(1.0, 0.4 + item.observation_count / 20.0), 4),
                }
            )
        events.append(
            EventCandidate(
                event_id=f"event_{index + 1:03d}",
                asset_id=graph.asset_id,
                categories=categories,
                scene_profile=scene,
                source_range_ns=(start_ns, end_ns),
                phases=phases,
                subjects=subjects,  # type: ignore[arg-type]
                description=f"{categories[0]} event candidate ({event_type or 'multimodal'})",
                signals=window,
                value_hints=hints,  # type: ignore[arg-type]
                confidence=confidence,
                status=(
                    "HUMAN_VERIFIED"
                    if any(signal.status == "HUMAN_VERIFIED" for signal in window)
                    else "INFERRED"
                ),
                renderability=_renderability(list(kinematics.values())),  # type: ignore[arg-type]
                evidence_refs=[f"multimodal:{graph.asset_id}:event_{index + 1:03d}"],
            )
        )
    return events


def subject_visibility_summary(
    graph: SpatialGraph,
    event: EventCandidate,
) -> dict[str, dict]:
    """Summarize each subject's spherical motion and safety over an event."""
    kinematics = subject_kinematics(graph, *event.source_range_ns)
    return {
        subject_id: {
            "observation_count": item.observation_count,
            "peak_speed_rad_s": round(item.peak_speed_rad_s, 6),
            "mean_speed_rad_s": round(item.mean_speed_rad_s, 6),
            "peak_time_ns": item.peak_time_ns,
            "mean_angular_radius_rad": round(item.mean_angular_radius_rad, 6),
            "min_spherical_safety": round(item.min_spherical_safety, 6),
            "seam_crossed": item.seam_crossed,
            "max_gap_ns": item.max_gap_ns,
            "direction_change_deg": round(item.direction_change_deg, 4),
        }
        for subject_id, item in kinematics.items()
    }
