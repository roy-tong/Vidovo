"""P1 Planar Shot & Event Understanding: shot boundaries, adaptive sampling, subject tracking, audio/OCR/ASR."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional, Sequence

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from agent360.planar.motion_analysis import (
    FrameMotionSample,
    analyze_planar_motion,
    summarize_native_camera_motion,
)
from agent360.v2.perception import (
    DetectedSubjectBox,
    OCRRegion,
    SampledFrame,
    SharedPerceptionBundle,
    UtteranceSegment,
    extract_shared_audio_features,
    sample_video_frames,
)


class TrackedObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_time_ns: int
    x: float
    y: float
    w: float
    h: float
    confidence: float


class PlanarSubjectTrack(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject_id: str
    label: str
    observations: list[TrackedObservation] = Field(default_factory=list)
    appearance_embedding: list[float] = Field(default_factory=list)

    @property
    def mean_area(self) -> float:
        if not self.observations:
            return 0.0
        return float(np.mean([obs.w * obs.h for obs in self.observations]))


class PlanarRawShot(BaseModel):
    """A continuous native camera take separated by hard cuts or gradual transitions."""

    model_config = ConfigDict(extra="forbid")

    raw_shot_id: str
    start_ns: int
    end_ns: int
    boundary_in_kind: Literal["start_of_media", "hard_cut", "gradual_transition"] = "start_of_media"
    boundary_out_kind: Literal["end_of_media", "hard_cut", "gradual_transition"] = "end_of_media"
    native_camera_motion: str = "static"
    shot_scale: str = "MS"
    mean_sharpness: float = 0.0
    mean_local_motion: float = 0.0
    mean_global_motion: float = 0.0
    shaky_ratio: float = 0.0
    exposure_score: float = 0.8


class PlanarUnderstandingReport(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["org.ovolab.vidovo.planar-understanding/1"] = Field(
        default="org.ovolab.vidovo.planar-understanding/1", alias="schema"
    )
    asset_id: str
    source_path: str
    width: int
    height: int
    duration_ns: int
    scene_profile: str
    raw_shots: list[PlanarRawShot] = Field(default_factory=list)
    subject_tracks: list[PlanarSubjectTrack] = Field(default_factory=list)
    motion_samples: list[FrameMotionSample] = Field(default_factory=list)
    audio_peak_times_ns: list[int] = Field(default_factory=list)
    utterances: list[dict] = Field(default_factory=list)
    ocr_regions: list[dict] = Field(default_factory=list)


def _bbox_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 1e-9 else 0.0


def _infer_shot_scale(tracks: Sequence[PlanarSubjectTrack], start_ns: int, end_ns: int) -> str:
    areas = [
        obs.w * obs.h
        for track in tracks
        for obs in track.observations
        if start_ns <= obs.media_time_ns <= end_ns
    ]
    if not areas:
        return "WS"
    median_area = float(np.median(areas))
    if median_area >= 0.45:
        return "CU"
    if median_area >= 0.25:
        return "MCU"
    if median_area >= 0.12:
        return "MS"
    if median_area >= 0.04:
        return "MLS"
    return "WS"


def _exposure_score(frames: Sequence[SampledFrame]) -> float:
    if not frames:
        return 0.5
    scores = []
    for f in frames:
        luma = 0.299 * f.rgb[:, :, 0] + 0.587 * f.rgb[:, :, 1] + 0.114 * f.rgb[:, :, 2]
        clipped_hi = float(np.mean(luma >= 248.0))
        clipped_lo = float(np.mean(luma <= 8.0))
        mean_luma = float(np.mean(luma)) / 255.0
        balance = 1.0 - min(1.0, abs(mean_luma - 0.5) * 1.6)
        clip_pen = min(0.8, (clipped_hi + clipped_lo) * 2.0)
        scores.append(max(0.0, min(1.0, balance - clip_pen)))
    return round(float(np.mean(scores)), 4)


def detect_shot_boundaries(
    frames: Sequence[SampledFrame],
    motion_samples: Sequence[FrameMotionSample],
    duration_ns: int,
) -> list[tuple[int, int, str, str]]:
    """PLN-201: Detect hard cuts and gradual transitions; distinguish raw shots from events."""
    if not frames:
        return [(0, max(1, duration_ns), "start_of_media", "end_of_media")]

    diffs = np.asarray([m.frame_diff for m in motion_samples], dtype=np.float64)
    median = float(np.median(diffs)) if len(diffs) else 0.0
    mad = float(np.median(np.abs(diffs - median))) if len(diffs) else 0.0
    hard_thresh = max(0.24, median + 6.0 * mad)

    cuts: list[tuple[int, str]] = []
    for idx in range(1, len(frames)):
        t_ns = frames[idx].media_time_ns
        if diffs[idx] >= hard_thresh or motion_samples[idx].motion_class == "TRANSITION_MOTION":
            if not cuts or t_ns - cuts[-1][0] >= 500_000_000:
                cuts.append((t_ns, "hard_cut"))
        elif idx >= 2:
            # Gradual dissolve/fade: sustained histogram/luminance shift across 3 consecutive frames
            mean_prev = float(np.mean(frames[idx - 2].rgb))
            mean_curr = float(np.mean(frames[idx].rgb))
            if abs(mean_curr - mean_prev) >= 38.0 and diffs[idx] >= 0.08:
                if not cuts or t_ns - cuts[-1][0] >= 800_000_000:
                    cuts.append((t_ns, "gradual_transition"))

    if not cuts:
        return [(0, max(duration_ns, frames[-1].media_time_ns + 1), "start_of_media", "end_of_media")]

    total_end = max(duration_ns, frames[-1].media_time_ns + 1)
    boundaries: list[tuple[int, str]] = [(0, "start_of_media"), *cuts, (total_end, "end_of_media")]
    raw_shots: list[tuple[int, int, str, str]] = []
    for (start_ns, in_kind), (end_ns, out_kind) in zip(boundaries, boundaries[1:]):
        if end_ns > start_ns:
            raw_shots.append((start_ns, end_ns, in_kind, out_kind))
    return raw_shots or [(0, total_end, "start_of_media", "end_of_media")]


def track_planar_subjects(
    frames: Sequence[SampledFrame],
    bundle: SharedPerceptionBundle,
) -> list[PlanarSubjectTrack]:
    """PLN-203: Multi-frame subject detection + IoU tracking with persistent subject IDs."""
    tracks: list[PlanarSubjectTrack] = []
    for frame in frames:
        detections: list[DetectedSubjectBox] = bundle.detector.detect(frame)
        for det in detections:
            best_track: Optional[PlanarSubjectTrack] = None
            best_iou = 0.0
            for track in tracks:
                if not track.observations:
                    continue
                last = track.observations[-1]
                if frame.media_time_ns - last.media_time_ns > 1_500_000_000:
                    continue
                iou = _bbox_iou((last.x, last.y, last.w, last.h), (det.x, det.y, det.w, det.h))
                if iou > best_iou:
                    best_iou = iou
                    best_track = track
            obs = TrackedObservation(
                media_time_ns=frame.media_time_ns,
                x=det.x,
                y=det.y,
                w=det.w,
                h=det.h,
                confidence=det.confidence,
            )
            if best_track is not None and best_iou >= 0.20:
                best_track.observations.append(obs)
            else:
                new_id = f"subj_{len(tracks) + 1:03d}"
                tracks.append(
                    PlanarSubjectTrack(
                        subject_id=new_id,
                        label=det.label,
                        observations=[obs],
                        appearance_embedding=list(det.appearance_embedding),
                    )
                )
    return tracks


def understand_planar_asset(
    source_path: Path,
    *,
    asset_id: str,
    scene_profile: str = "default",
    perception: Optional[SharedPerceptionBundle] = None,
    sample_interval_ns: int = 250_000_000,
    duration_ns_hint: Optional[int] = None,
    utterances: Optional[Sequence[UtteranceSegment]] = None,
    ocr_regions: Optional[Sequence[OCRRegion]] = None,
) -> PlanarUnderstandingReport:
    """Run full P1 planar understanding: adaptive sampling, cuts, tracks, motion, audio, OCR/ASR."""
    bundle = perception or SharedPerceptionBundle()
    frames = sample_video_frames(source_path, interval_ns=sample_interval_ns)
    width = frames[0].source_width if frames else 0
    height = frames[0].source_height if frames else 0
    inferred_dur = (frames[-1].media_time_ns + sample_interval_ns) if frames else 0
    duration_ns = duration_ns_hint if (duration_ns_hint and duration_ns_hint > 0) else max(inferred_dur, 1)

    motion_samples = analyze_planar_motion(frames)
    tracks = track_planar_subjects(frames, bundle)
    audio = extract_shared_audio_features(source_path)

    resolved_utterances = list(utterances) if utterances is not None else bundle.asr.transcribe(source_path)
    resolved_ocr: list[OCRRegion] = list(ocr_regions) if ocr_regions is not None else []
    if ocr_regions is None and frames:
        # Sample OCR on up to 5 frames to avoid redundant compute
        step = max(1, len(frames) // 5)
        for f in frames[::step]:
            resolved_ocr.extend(bundle.ocr.detect_text(f))

    # Infer scene profile if left as default
    effective_scene = scene_profile
    if effective_scene == "default":
        if resolved_utterances:
            effective_scene = "interview"
        elif resolved_ocr:
            effective_scene = "tutorial"
        elif not tracks:
            effective_scene = "travel"

    raw_boundaries = detect_shot_boundaries(frames, motion_samples, duration_ns)
    raw_shots: list[PlanarRawShot] = []
    for idx, (start_ns, end_ns, in_kind, out_kind) in enumerate(raw_boundaries):
        shot_motion = [m for m in motion_samples if start_ns <= m.media_time_ns < end_ns]
        shot_frames = [f for f in frames if start_ns <= f.media_time_ns < end_ns]
        shaky = (
            sum(1 for m in shot_motion if m.motion_class == "ACCIDENTAL_CAMERA_MOTION") / len(shot_motion)
            if shot_motion
            else 0.0
        )
        raw_shots.append(
            PlanarRawShot(
                raw_shot_id=f"{asset_id}_raw_{idx + 1:03d}",
                start_ns=start_ns,
                end_ns=end_ns,
                boundary_in_kind=in_kind,  # type: ignore[arg-type]
                boundary_out_kind=out_kind,  # type: ignore[arg-type]
                native_camera_motion=summarize_native_camera_motion(shot_motion),
                shot_scale=_infer_shot_scale(tracks, start_ns, end_ns),
                mean_sharpness=round(float(np.mean([m.sharpness for m in shot_motion])), 3) if shot_motion else 0.0,
                mean_local_motion=round(float(np.mean([m.local_motion for m in shot_motion])), 5) if shot_motion else 0.0,
                mean_global_motion=round(float(np.mean([m.global_speed for m in shot_motion])), 5) if shot_motion else 0.0,
                shaky_ratio=round(shaky, 4),
                exposure_score=_exposure_score(shot_frames),
            )
        )

    return PlanarUnderstandingReport(
        asset_id=asset_id,
        source_path=str(source_path.resolve()),
        width=width,
        height=height,
        duration_ns=duration_ns,
        scene_profile=effective_scene,
        raw_shots=raw_shots,
        subject_tracks=tracks,
        motion_samples=motion_samples,
        audio_peak_times_ns=list(audio.get("peak_times_ns") or []),
        utterances=[
            {
                "utterance_id": u.utterance_id,
                "start_ns": u.start_ns,
                "end_ns": u.end_ns,
                "text": u.text,
                "speaker_id": u.speaker_id,
                "confidence": u.confidence,
            }
            for u in resolved_utterances
        ],
        ocr_regions=[
            {
                "media_time_ns": r.media_time_ns,
                "text": r.text,
                "x": r.x,
                "y": r.y,
                "w": r.w,
                "h": r.h,
                "confidence": r.confidence,
            }
            for r in resolved_ocr
        ],
    )
