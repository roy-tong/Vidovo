"""Multimodal tiered event discovery (L1-L4), Scene Graph, Event Graph and audio cues."""

from __future__ import annotations

import math
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

import av
import numpy as np
from pydantic import Field

from agent360.editorial import (
    DIMENSIONS,
    EVENT_TAXONOMY,
    SCENE_ALIASES,
    AssetEvents,
    EditorialInput,
    EditorialModel,
    HighlightEvidence,
    Scene,
)
from agent360.spatial.cinematography import assess_spherical_hazards
from agent360.spatial.graph import SpatialGraph
from uep.evaluation import temporal_iou
from uep.vlm import VLMTask, VLMTaskRouter


class SceneSubjectSummary(EditorialModel):
    subject_id: str
    observation_count: int
    time_range_ns: tuple[int, int]
    mean_angular_speed_rad_s: float
    peak_angular_speed_rad_s: float
    mean_angular_radius_rad: float
    min_spherical_safety: float


class SubjectRelationSummary(EditorialModel):
    subject_a: str
    subject_b: str
    relation: Literal["co_present", "interaction_candidate", "approaching", "diverging"]
    min_angle_deg: float
    overlap_duration_ns: int


class SceneGraphDocument(EditorialModel):
    schema_: Literal["org.ovolab.vidovo.scene-graph/1"] = Field(
        default="org.ovolab.vidovo.scene-graph/1", alias="schema"
    )
    asset_id: str
    sphere_sha256: str
    scene: Scene
    environment_hint: str
    audio_status: Literal["AVAILABLE", "UNAVAILABLE"]
    audio_cue_types: list[str] = Field(default_factory=list)
    beat_times_ns: list[int] = Field(default_factory=list)
    subjects: list[SceneSubjectSummary] = Field(default_factory=list)
    relations: list[SubjectRelationSummary] = Field(default_factory=list)


class EventGraphNode(EditorialModel):
    event_id: str
    scene: Scene
    event_type: str
    source_range_ns: tuple[int, int]
    phases: dict[str, tuple[int, int]]
    subject_ids: list[str] = Field(default_factory=list)
    audio_cues: list[str] = Field(default_factory=list)
    imu_supported: bool = False
    vlm_verified: bool = False
    renderability: Literal["UNKNOWN", "VIABLE", "LIMITED", "UNUSABLE"]
    confidence: float = Field(ge=0.0, le=1.0)
    next_event_id: Optional[str] = None
    relation_to_next: Optional[Literal["continuation", "reaction_followup", "cut_next"]] = None


class EventGraphDocument(EditorialModel):
    schema_: Literal["org.ovolab.vidovo.event-graph/1"] = Field(
        default="org.ovolab.vidovo.event-graph/1", alias="schema"
    )
    asset_id: str
    sphere_sha256: str
    discovery_mode: Literal["MULTIMODAL_HEURISTIC", "MULTIMODAL_WITH_VLM"]
    layer_stats: dict[str, int]
    events: list[EventGraphNode] = Field(default_factory=list)


def analyze_audio_editorial_cues(source_path: Path, window_ns: int = 200_000_000) -> dict[str, Any]:
    """Extract Section 5.5 audio cues: voice/cheer/ambient energy bands and beat peaks."""
    windows: dict[int, list[np.ndarray]] = {}
    sample_rate = 48000
    sample_count = 0
    try:
        with av.open(str(source_path)) as container:
            if not container.streams.audio:
                return {
                    "status": "UNAVAILABLE",
                    "sample_rate": None,
                    "windows": [],
                    "beat_times_ns": [],
                    "cues": [],
                    "cue_types": [],
                }
            audio = container.streams.audio[0]
            sample_rate = int(audio.sample_rate or 48000)
            for frame in container.decode(audio=0):
                values = frame.to_ndarray()
                if np.issubdtype(values.dtype, np.integer):
                    values = values.astype(np.float64) / max(1, np.iinfo(values.dtype).max)
                else:
                    values = values.astype(np.float64)
                mono = values.mean(axis=0) if values.ndim > 1 else values
                sample_count += mono.shape[-1]
                if frame.pts is not None and frame.time_base is not None:
                    media_time_ns = round(Fraction(frame.pts) * Fraction(frame.time_base) * 1_000_000_000)
                else:
                    media_time_ns = round(sample_count / sample_rate * 1_000_000_000)
                windows.setdefault(media_time_ns // window_ns, []).append(mono.reshape(-1))
    except av.AVError:
        return {
            "status": "UNAVAILABLE",
            "sample_rate": None,
            "windows": [],
            "beat_times_ns": [],
            "cues": [],
            "cue_types": [],
        }

    records = []
    for idx, chunks in sorted(windows.items()):
        sig = np.concatenate(chunks)
        if sig.size < 16:
            continue
        rms = float(np.sqrt(np.mean(np.square(sig))))
        zcr = float(np.mean(np.abs(np.diff(np.signbit(sig)))))
        spectrum = np.abs(np.fft.rfft(sig))
        freqs = np.fft.rfftfreq(sig.size, d=1.0 / sample_rate)
        total_e = float(np.sum(spectrum) + 1e-12)
        low_ratio = float(np.sum(spectrum[freqs < 300.0]) / total_e)
        voice_ratio = float(np.sum(spectrum[(freqs >= 300.0) & (freqs <= 3400.0)]) / total_e)
        high_ratio = float(np.sum(spectrum[freqs > 3400.0]) / total_e)
        records.append(
            {
                "media_time_ns": idx * window_ns,
                "rms": rms,
                "zcr": zcr,
                "low_ratio": low_ratio,
                "voice_ratio": voice_ratio,
                "high_ratio": high_ratio,
            }
        )

    rms_values = np.asarray([r["rms"] for r in records], dtype=np.float64)
    median_rms = float(np.median(rms_values)) if rms_values.size else 0.0
    mad_rms = float(np.median(np.abs(rms_values - median_rms))) if rms_values.size else 0.0
    peak_threshold = max(1e-4, median_rms + 2.5 * mad_rms)

    beat_times_ns: list[int] = []
    cues: list[dict[str, Any]] = []
    for i, rec in enumerate(records):
        prev_rms = records[i - 1]["rms"] if i > 0 else 0.0
        next_rms = records[i + 1]["rms"] if i + 1 < len(records) else 0.0
        is_local_peak = rec["rms"] >= peak_threshold and rec["rms"] >= prev_rms and rec["rms"] >= next_rms
        if is_local_peak:
            beat_times_ns.append(rec["media_time_ns"])
            if rec["high_ratio"] >= 0.25 and rec["zcr"] >= 0.08:
                cue_type = "cheer_or_applause"
            elif rec["voice_ratio"] >= 0.45:
                cue_type = "speech_or_voice"
            else:
                cue_type = "impact_or_action_sound"
            cues.append(
                {
                    "cue_type": cue_type,
                    "source_range_ns": [rec["media_time_ns"], rec["media_time_ns"] + window_ns],
                    "rms": round(rec["rms"], 6),
                    "evidence_kind": "AUDIO_HEURISTIC",
                }
            )
        elif rec["low_ratio"] >= 0.65 and rec["rms"] > 1e-4:
            cues.append(
                {
                    "cue_type": "ambient_or_wind",
                    "source_range_ns": [rec["media_time_ns"], rec["media_time_ns"] + window_ns],
                    "rms": round(rec["rms"], 6),
                    "evidence_kind": "AUDIO_HEURISTIC",
                }
            )

    return {
        "status": "AVAILABLE",
        "sample_rate": sample_rate,
        "windows": records,
        "beat_times_ns": beat_times_ns,
        "cues": cues,
        "cue_types": sorted({c["cue_type"] for c in cues}),
    }


def _subject_motion_stats(graph: SpatialGraph) -> tuple[list[SceneSubjectSummary], list[SubjectRelationSummary]]:
    summaries: list[SceneSubjectSummary] = []
    tracks_by_subject: dict[str, list[tuple[int, np.ndarray, float]]] = {}
    for obj in graph.objects:
        obs = sorted(
            (o for track in obj.tracks for o in track.observations),
            key=lambda item: item.media_time_ns,
        )
        if not obs:
            continue
        speeds = []
        safeties = []
        pts = []
        for idx, item in enumerate(obs):
            vec = np.asarray(item.direction_xyz, dtype=np.float64)
            vec /= max(1e-12, float(np.linalg.norm(vec)))
            pts.append((item.media_time_ns, vec, item.angular_radius_rad))
            safeties.append(assess_spherical_hazards(vec, item.angular_radius_rad)["spherical_safety_score"])
            if idx > 0:
                dt = (item.media_time_ns - obs[idx - 1].media_time_ns) / 1_000_000_000
                if dt > 1e-6:
                    prev_vec = pts[idx - 1][1]
                    ang = math.acos(max(-1.0, min(1.0, float(np.dot(prev_vec, vec)))))
                    speeds.append(ang / dt)
        tracks_by_subject[obj.object_id] = pts
        summaries.append(
            SceneSubjectSummary(
                subject_id=obj.object_id,
                observation_count=len(obs),
                time_range_ns=(obs[0].media_time_ns, obs[-1].media_time_ns),
                mean_angular_speed_rad_s=round(float(np.mean(speeds)) if speeds else 0.0, 4),
                peak_angular_speed_rad_s=round(float(max(speeds)) if speeds else 0.0, 4),
                mean_angular_radius_rad=round(float(np.mean([p[2] for p in pts])), 4),
                min_spherical_safety=round(float(min(safeties)) if safeties else 1.0, 4),
            )
        )

    relations: list[SubjectRelationSummary] = []
    subject_ids = sorted(tracks_by_subject.keys())
    for i in range(len(subject_ids)):
        for j in range(i + 1, len(subject_ids)):
            a_id, b_id = subject_ids[i], subject_ids[j]
            pts_a, pts_b = tracks_by_subject[a_id], tracks_by_subject[b_id]
            start = max(pts_a[0][0], pts_b[0][0])
            end = min(pts_a[-1][0], pts_b[-1][0])
            if end <= start:
                continue
            angles = []
            for t_a, v_a, _ in pts_a:
                if not (start <= t_a <= end):
                    continue
                nearest_b = min(pts_b, key=lambda p: abs(p[0] - t_a))
                if abs(nearest_b[0] - t_a) <= 500_000_000:
                    ang = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(v_a, nearest_b[1]))))))
                    angles.append(ang)
            if not angles:
                continue
            min_ang = min(angles)
            rel: Literal["co_present", "interaction_candidate", "approaching", "diverging"] = "co_present"
            if len(angles) >= 2 and angles[-1] - angles[0] <= -10.0:
                rel = "approaching"
            elif len(angles) >= 2 and angles[-1] - angles[0] >= 10.0:
                rel = "diverging"
            elif min_ang <= 40.0:
                rel = "interaction_candidate"
            relations.append(
                SubjectRelationSummary(
                    subject_a=a_id,
                    subject_b=b_id,
                    relation=rel,
                    min_angle_deg=round(min_ang, 3),
                    overlap_duration_ns=end - start,
                )
            )
    return summaries, relations


def _merge_l1_windows(
    candidates: Sequence[dict],
    source_duration_ns: int,
    merge_gap_ns: int = 400_000_000,
) -> list[dict]:
    """Merge overlapping or near-adjacent L1 signal windows into consolidated event candidates."""
    valid = []
    for item in candidates:
        rng = item.get("source_range_ns")
        if not rng or rng[1] <= rng[0]:
            continue
        start = max(0, int(rng[0]))
        end = min(source_duration_ns, int(rng[1]))
        if end > start:
            valid.append((start, end, item))
    if not valid:
        return []
    valid.sort(key=lambda x: (x[0], x[1]))
    merged = []
    cur_start, cur_end, items = valid[0][0], valid[0][1], [valid[0][2]]
    for start, end, item in valid[1:]:
        if start <= cur_end + merge_gap_ns:
            cur_end = max(cur_end, end)
            items.append(item)
        else:
            merged.append({"range_ns": (cur_start, cur_end), "items": items})
            cur_start, cur_end, items = start, end, [item]
    merged.append({"range_ns": (cur_start, cur_end), "items": items})
    return merged


def _segment_five_phases(start_ns: int, end_ns: int, peak_center_ns: int) -> dict[str, tuple[int, int]]:
    """Segment an event window into ordered, disjoint phases inside [start_ns, end_ns]."""
    dur = end_ns - start_ns
    if dur < 300_000_000:
        return {"peak": (start_ns, end_ns)}
    peak_half = max(100_000_000, int(dur * 0.22))
    peak_l = max(start_ns, min(end_ns - 100_000_000, peak_center_ns - peak_half))
    peak_r = min(end_ns, max(peak_l + 100_000_000, peak_center_ns + peak_half))
    phases: dict[str, tuple[int, int]] = {}
    if peak_l - start_ns >= 200_000_000:
        mid_pre = start_ns + (peak_l - start_ns) // 2
        if mid_pre > start_ns:
            phases["prelude"] = (start_ns, mid_pre)
        if peak_l > mid_pre:
            phases["build_up"] = (mid_pre, peak_l)
    elif peak_l > start_ns:
        phases["build_up"] = (start_ns, peak_l)
    phases["peak"] = (peak_l, peak_r)
    if end_ns - peak_r >= 200_000_000:
        mid_post = peak_r + (end_ns - peak_r) // 2
        if mid_post > peak_r:
            phases["reaction"] = (peak_r, mid_post)
        if end_ns > mid_post:
            phases["resolution"] = (mid_post, end_ns)
    elif end_ns > peak_r:
        phases["reaction"] = (peak_r, end_ns)
    return phases


def _infer_scene(intent_scene: Optional[str], subjects: list[SceneSubjectSummary], relations: list[SubjectRelationSummary]) -> Scene:
    canonical = SCENE_ALIASES.get(intent_scene, intent_scene) if intent_scene else None
    if canonical in EVENT_TAXONOMY:
        return canonical  # type: ignore[return-value]
    if not subjects:
        return "travel"
    peak_speed = max(s.peak_angular_speed_rad_s for s in subjects)
    if peak_speed >= 0.8:
        return "sports"
    if any(r.relation == "interaction_candidate" for r in relations):
        return "social"
    return "pov"


def _infer_event_type(
    scene: Scene,
    peak_speed: float,
    has_interaction: bool,
    has_cheer: bool,
    *,
    direction_change_deg: float = 0.0,
) -> str:
    if scene == "sports":
        return "turn" if direction_change_deg >= 12.0 else "other"
    if scene == "family":
        return "interaction" if has_interaction else "reaction"
    if scene == "travel":
        return "scenery_reveal" if peak_speed < 0.4 else "exploration"
    if scene == "pets":
        return "play" if peak_speed >= 0.5 else "interaction"
    if scene == "social":
        return "celebration" if has_cheer else "interaction"
    if scene == "performance":
        return "applause" if has_cheer else "climax"
    return "turn" if (peak_speed >= 0.6 or direction_change_deg >= 12.0) else "scenery_reveal"


def discover_editorial_understanding(
    *,
    asset_id: str,
    sphere_sha256: str,
    source_duration_ns: int,
    graph: SpatialGraph,
    visual_candidates: Sequence[dict],
    motion_candidates: Sequence[dict],
    audio_analysis: dict[str, Any],
    intent_scene: Optional[str] = None,
    vlm_router: Optional[VLMTaskRouter] = None,
    evidence_frame_refs: Optional[Sequence[str]] = None,
) -> tuple[SceneGraphDocument, EventGraphDocument, EditorialInput]:
    """Run L1-L4 tiered understanding and emit SceneGraph, EventGraph and EditorialInput."""
    subject_summaries, relations = _subject_motion_stats(graph)
    scene = _infer_scene(intent_scene, subject_summaries, relations)

    audio_available = audio_analysis.get("status") == "AVAILABLE"
    audio_cues = audio_analysis.get("cues", [])
    audio_l1 = [
        {
            "candidate_id": f"audio_cue_{idx:04d}",
            "source_range_ns": cue["source_range_ns"],
            "event": {"type": cue["cue_type"]},
            "signal_strength": cue["rms"],
        }
        for idx, cue in enumerate(audio_cues)
        if cue["cue_type"] != "ambient_or_wind"
    ]

    l1_all = [*visual_candidates, *motion_candidates, *audio_l1]
    windows = _merge_l1_windows(l1_all, source_duration_ns)
    if not windows and source_duration_ns > 0:
        windows = [{"range_ns": (0, source_duration_ns), "items": []}]

    scene_graph = SceneGraphDocument(
        asset_id=asset_id,
        sphere_sha256=sphere_sha256,
        scene=scene,
        environment_hint="multi_subject" if len(subject_summaries) >= 2 else (
            "single_subject" if len(subject_summaries) == 1 else "landscape_or_pov"
        ),
        audio_status="AVAILABLE" if audio_available else "UNAVAILABLE",
        audio_cue_types=audio_analysis.get("cue_types", []),
        beat_times_ns=audio_analysis.get("beat_times_ns", []),
        subjects=subject_summaries,
        relations=relations,
    )

    event_nodes: list[EventGraphNode] = []
    evidence_events: list[HighlightEvidence] = []
    vlm_calls_succeeded = 0

    for idx, window in enumerate(windows):
        start_ns, end_ns = window["range_ns"]
        items = window["items"]
        event_id = f"auto_{idx + 1:03d}"

        # L2: find overlapping subjects, compute trajectory peak time, heading change & spherical safety.
        active_subjects: list[str] = []
        peak_speed = 0.0
        max_direction_change_deg = 0.0
        peak_time_ns = (start_ns + end_ns) // 2
        start_dir: Optional[tuple[float, float, float]] = None
        end_dir: Optional[tuple[float, float, float]] = None
        min_safety = 1.0

        for obj in graph.objects:
            obs = sorted(
                (o for t in obj.tracks for o in t.observations if start_ns <= o.media_time_ns <= end_ns),
                key=lambda item: item.media_time_ns,
            )
            if not obs:
                continue
            active_subjects.append(obj.object_id)
            if start_dir is None:
                start_dir = obs[0].direction_xyz
                end_dir = obs[-1].direction_xyz
            if len(obs) >= 2:
                d_start = np.asarray(obs[0].direction_xyz, dtype=np.float64)
                d_end = np.asarray(obs[-1].direction_xyz, dtype=np.float64)
                n0, n1 = float(np.linalg.norm(d_start)), float(np.linalg.norm(d_end))
                if n0 > 1e-9 and n1 > 1e-9:
                    cos_ang = max(-1.0, min(1.0, float(np.dot(d_start / n0, d_end / n1))))
                    max_direction_change_deg = max(max_direction_change_deg, math.degrees(math.acos(cos_ang)))
            for o_idx, item in enumerate(obs):
                safety = assess_spherical_hazards(item.direction_xyz, item.angular_radius_rad)["spherical_safety_score"]
                min_safety = min(min_safety, safety)
                if o_idx > 0:
                    dt = (item.media_time_ns - obs[o_idx - 1].media_time_ns) / 1_000_000_000
                    if dt > 1e-6:
                        v0 = np.asarray(obs[o_idx - 1].direction_xyz, dtype=np.float64)
                        v1 = np.asarray(item.direction_xyz, dtype=np.float64)
                        ang_rad = math.acos(max(-1.0, min(1.0, float(np.dot(v0, v1)))))
                        max_direction_change_deg = max(max_direction_change_deg, math.degrees(ang_rad))
                        sp = ang_rad / dt
                        if sp > peak_speed:
                            peak_speed = sp
                            peak_time_ns = item.media_time_ns

        matching_cues = [
            cue["cue_type"]
            for cue in audio_cues
            if temporal_iou((start_ns, end_ns), tuple(cue["source_range_ns"])) > 0
            and cue["cue_type"] != "ambient_or_wind"
        ]
        imu_supported = any(
            temporal_iou((start_ns, end_ns), tuple(m["source_range_ns"])) > 0
            for m in motion_candidates
            if m.get("source_range_ns")
        )
        has_interaction = len(active_subjects) >= 2 and any(
            r.subject_a in active_subjects and r.subject_b in active_subjects
            for r in relations
        )
        has_cheer = any(c in ("cheer_or_applause", "speech_or_voice") for c in matching_cues)
        event_type = _infer_event_type(
            scene,
            peak_speed,
            has_interaction,
            has_cheer,
            direction_change_deg=max_direction_change_deg,
        )

        # L3: optional VLM semantic refinement strictly bounded by router budget and consent.
        vlm_verified = False
        vlm_scores: dict[str, float] = {}
        if vlm_router is not None and evidence_frame_refs:
            judgment = vlm_router.analyze(
                VLMTask(
                    task_type="event_semantics",
                    candidate_id=event_id,
                    asset_id=asset_id,
                    source_range_ns=[start_ns, end_ns],
                    evidence_refs=list(evidence_frame_refs),
                    evidence_kind="frames",
                )
            )
            if judgment.status in ("VERIFIED", "UNVERIFIED") and judgment.error is None:
                vlm_calls_succeeded += 1
                vlm_verified = judgment.status == "VERIFIED"
                if judgment.event_type in EVENT_TAXONOMY[scene]:
                    event_type = judgment.event_type
                vlm_scores = {
                    k: max(0.0, min(5.0, float(v)))
                    for k, v in judgment.scores.items()
                    if k in DIMENSIONS
                }

        phases = _segment_five_phases(start_ns, end_ns, peak_time_ns)
        max_sig = max((float(it.get("signal_strength") or 0.0) for it in items), default=0.0)
        action_score = min(5.0, 2.2 + min(2.0, peak_speed * 1.4) + (0.8 if imu_supported else 0.0))
        emotion_score = min(5.0, 2.0 + (1.4 if has_interaction else 0.0) + (1.2 if has_cheer else 0.0))
        readability_score = round(max(1.5, min(5.0, 2.0 + 3.0 * min_safety)), 3)
        completeness_score = round(min(5.0, 2.5 + 0.5 * len(phases)), 3)
        uniqueness_score = round(min(5.0, 2.5 + min(2.0, max_sig * 0.5) + (0.5 if has_interaction else 0.0)), 3)
        quality_score = round(max(2.0, min(5.0, 2.5 + 2.5 * min_safety)), 3)

        dims: dict[str, float] = {
            "goal_relevance": 4.0,
            "action_change": round(action_score, 3),
            "emotion_interaction": round(emotion_score, 3),
            "visual_readability": readability_score,
            "uniqueness": uniqueness_score,
            "narrative_completeness": completeness_score,
            "source_quality": quality_score,
        }
        if audio_available:
            dims["audio_evidence"] = round(min(5.0, 2.0 + 1.5 * len(set(matching_cues))), 3)
        dims.update(vlm_scores)

        renderability: Literal["UNKNOWN", "VIABLE", "LIMITED", "UNUSABLE"] = (
            "VIABLE" if min_safety >= 0.6 else "LIMITED" if min_safety >= 0.25 else "UNUSABLE"
        )
        confidence = round(min(0.92, 0.45 + (0.15 if active_subjects else 0.0) + (0.1 if imu_supported else 0.0)
                               + (0.1 if matching_cues else 0.0) + (0.15 if vlm_verified else 0.0)), 3)
        refs = [f"multimodal:{asset_id}:{event_id}"]
        if evidence_frame_refs and vlm_verified:
            refs.extend(list(evidence_frame_refs)[:2])

        event_nodes.append(
            EventGraphNode(
                event_id=event_id,
                scene=scene,
                event_type=event_type,
                source_range_ns=(start_ns, end_ns),
                phases=phases,
                subject_ids=active_subjects,
                audio_cues=sorted(set(matching_cues)),
                imu_supported=imu_supported,
                vlm_verified=vlm_verified,
                renderability=renderability,
                confidence=confidence,
            )
        )
        evidence_events.append(
            HighlightEvidence(
                event_id=event_id,
                scene=scene,
                event_type=event_type,
                source_range_ns=(start_ns, end_ns),
                phases=phases,  # type: ignore[arg-type]
                subject_ids=active_subjects,
                viewport_start_direction_xyz=start_dir or (0.0, 0.0, 1.0),
                viewport_end_direction_xyz=end_dir if (start_dir and end_dir and end_dir != start_dir) else None,
                dimensions=dims,
                confidence=confidence,
                renderability=renderability,
                evidence_refs=refs,
            )
        )

    # Link consecutive event nodes to capture temporal/narrative relations.
    for i in range(len(event_nodes) - 1):
        curr, nxt = event_nodes[i], event_nodes[i + 1]
        gap_ns = nxt.source_range_ns[0] - curr.source_range_ns[1]
        rel_kind: Literal["continuation", "reaction_followup", "cut_next"] = (
            "reaction_followup"
            if nxt.event_type in ("reaction", "group_reaction", "applause", "celebration") and gap_ns <= 3_000_000_000
            else "continuation" if gap_ns <= 1_500_000_000 else "cut_next"
        )
        event_nodes[i] = curr.model_copy(update={"next_event_id": nxt.event_id, "relation_to_next": rel_kind})

    event_graph = EventGraphDocument(
        asset_id=asset_id,
        sphere_sha256=sphere_sha256,
        discovery_mode="MULTIMODAL_WITH_VLM" if vlm_calls_succeeded > 0 else "MULTIMODAL_HEURISTIC",
        layer_stats={
            "l1_raw_candidates": len(l1_all),
            "l1_merged_windows": len(windows),
            "l2_tracked_subjects": len(subject_summaries),
            "l3_vlm_judgments": vlm_calls_succeeded,
            "l4_fused_events": len(event_nodes),
        },
        events=event_nodes,
    )
    editorial_input = EditorialInput(
        schema="org.ovolab.vidovo.editorial-input/1",
        provenance="vidovo:multimodal-understand-v1",
        source_kind="MODEL",
        assets=[
            AssetEvents(
                asset_id=asset_id,
                sphere_sha256=sphere_sha256,
                events=evidence_events,
            )
        ],
    )
    return scene_graph, event_graph, editorial_input
