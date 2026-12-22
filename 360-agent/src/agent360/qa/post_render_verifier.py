"""P0-3 (v1.23): Post-Render Pixel-Level Visual Verifier ("Watch Real Preview -> Detect -> Local Repair").

Closes the gap between metadata-only plan critique and actual rendered pixels:
Decodes sampled frames (start, midpoint/peak, end) from rendered MP4 files via PyAV + NumPy to verify:
1. Corrupt / black / blank frames (technical hard fail)
2. Severe highlight overexposure or shadow crush clipping
3. Severe defocus / render blur
4. Wide-angle lateral edge stretching on human/foreground shots -> maps to ``E02``
5. Nadir selfie-stick / tripod base intrusion -> maps to ``E02`` / ``nadir_intrusion``

Feeds real pixel findings directly back into ``CandidateShotV2.risk_flags`` so ``run_multi_level_director_rework``
repairs and incrementally re-renders defective shots!

Measured defects vs. proxy risks (VID-173). ``measured_defects`` are properties
of the decoded pixels (black/corrupt frames, clipping, flat texture). ``proxy_risks``
are risk proxies inferred from recipe parameters plus coarse pixel statistics;
they justify a look, never a verdict:

=====================  =========================================  ==========================
Proxy                  Suggests                                   Does not prove
=====================  =========================================  ==========================
wide rectilinear +     possible lateral stretch at frame edges    a person is stretched
human subject
pitch < -42 deg        the frame may include the bottom region    a selfie stick is visible
edge gradient anisotropy  unusual texture direction               body deformation
low Laplacian variance    low texture / softness                   poor aesthetic quality
=====================  =========================================  ==========================

An empty sequence, a missing output or a decode failure is a hard failure:
"nothing was verified" must never aggregate to PASS.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Optional, Sequence

import av
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from agent360.v2.contracts import CandidateShotV2
from agent360.v2.recipes import ViewpointRecipe

AggregateVerdict = Literal["PASS", "PASS_WITH_GAP", "FAIL"]


class ShotPixelVerificationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shot_id: str
    output_path: str
    sampled_frames: int
    mean_luma_ire: float = Field(ge=0.0, le=100.0)
    black_frame_ratio: float = Field(ge=0.0, le=1.0)
    overexposed_ratio: float = Field(ge=0.0, le=1.0)
    underexposed_ratio: float = Field(ge=0.0, le=1.0)
    sharpness_var: float = Field(ge=0.0)
    edge_stretch_ratio: float = Field(ge=0.0)
    max_horizon_tilt_deg: float = Field(default=0.0, ge=0.0)
    horizon_tilt_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    nadir_intrusion_detected: bool = False
    technical_hard_error: bool = False
    #: Union of measured defects and proxy risks, kept for rework routing.
    detected_risk_flags: list[str] = Field(default_factory=list)
    #: Properties measured on decoded pixels.
    measured_defects: list[str] = Field(default_factory=list)
    #: Risk proxies: possible issues inferred from recipe parameters or coarse
    #: statistics; they never produce FAIL on their own.
    proxy_risks: list[str] = Field(default_factory=list)
    verdict: AggregateVerdict


class SequencePixelVerificationReport(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["vidovo.post-render-visual-verification/1"] = Field(
        default="vidovo.post-render-visual-verification/1", alias="schema"
    )
    verdict: AggregateVerdict
    has_technical_hard_error: bool = False
    shot_reports: list[ShotPixelVerificationReport] = Field(default_factory=list)
    flagged_shot_ids: list[str] = Field(default_factory=list)


def _sample_mp4_rgb_frames(video_path: Path, max_samples: int = 5) -> list[np.ndarray]:
    frames: list[np.ndarray] = []
    if not video_path.is_file():
        return frames
    with av.open(str(video_path)) as container:
        if not container.streams.video:
            return frames
        vstream = container.streams.video[0]
        total = int(vstream.frames or 0)
        decoded_all: list[np.ndarray] = []
        step = max(1, total // max(1, max_samples)) if total >= max_samples else 1
        for idx, frame in enumerate(container.decode(vstream)):
            if idx % step == 0:
                rgb = frame.reformat(width=min(320, max(32, frame.width)), height=min(180, max(18, frame.height)), format="rgb24").to_ndarray()
                decoded_all.append(rgb)
                if len(decoded_all) >= max_samples * 2:
                    break
        if len(decoded_all) <= max_samples:
            return decoded_all
        indices = [round(i * (len(decoded_all) - 1) / (max_samples - 1)) for i in range(max_samples)]
        return [decoded_all[i] for i in sorted(set(indices))]


def verify_rendered_mp4_pixels(
    video_path: Path,
    *,
    shot_id: str = "shot_001",
    candidate: Optional[CandidateShotV2] = None,
    allow_low_key_dark: bool = False,
) -> ShotPixelVerificationReport:
    """Inspect real decoded RGB pixels from a rendered shot MP4."""
    path = Path(video_path).resolve()
    try:
        frames = _sample_mp4_rgb_frames(path, max_samples=5)
    except Exception:  # noqa: BLE001 - any decoder failure is a hard, unverified render
        frames = []
    if not frames:
        return ShotPixelVerificationReport(
            shot_id=shot_id,
            output_path=str(path),
            sampled_frames=0,
            mean_luma_ire=0.0,
            black_frame_ratio=1.0,
            overexposed_ratio=0.0,
            underexposed_ratio=1.0,
            sharpness_var=0.0,
            edge_stretch_ratio=0.0,
            technical_hard_error=True,
            detected_risk_flags=["corrupt_or_unreadable_render"],
            measured_defects=["corrupt_or_unreadable_render"],
            verdict="FAIL",
        )

    lumas: list[float] = []
    black_count = 0
    over_list: list[float] = []
    under_list: list[float] = []
    sharp_list: list[float] = []
    stretch_ratios: list[float] = []
    horizon_tilts: list[tuple[float, float]] = []

    from uep.horizon import estimate_image_horizon_tilt_deg

    for rgb in frames:
        hz = estimate_image_horizon_tilt_deg(rgb)
        if hz.get("status") != "UNCHECKED":
            horizon_tilts.append((float(hz.get("abs_tilt_deg", 0.0)), float(hz.get("confidence", 0.0))))
        arr = rgb.astype(np.float32)
        luma = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]) * (100.0 / 255.0)
        m_ire = float(np.mean(luma))
        lumas.append(m_ire)
        if m_ire < 1.5 and float(np.max(luma)) < 5.0:
            black_count += 1
        over_list.append(float(np.mean(luma >= 98.5)))
        under_list.append(float(np.mean(luma <= 1.5)))

        if luma.shape[0] >= 4 and luma.shape[1] >= 8:
            lap = (
                -4.0 * luma[1:-1, 1:-1]
                + luma[:-2, 1:-1]
                + luma[2:, 1:-1]
                + luma[1:-1, :-2]
                + luma[1:-1, 2:]
            )
            sharp_list.append(float(np.var(lap)))
            # Compare vertical vs horizontal gradient anisotropy at outer 15% edges vs center
            w = luma.shape[1]
            edge_w = max(2, int(w * 0.15))
            gx = np.abs(np.diff(luma, axis=1))
            gy = np.abs(np.diff(luma, axis=0))
            edge_aniso = (float(np.mean(gy[:, :edge_w])) + float(np.mean(gy[:, -edge_w:]))) / max(
                0.25, float(np.mean(gx[:, :edge_w])) + float(np.mean(gx[:, -edge_w:]))
            )
            c0, c1 = int(w * 0.30), max(int(w * 0.30) + 2, int(w * 0.70))
            center_aniso = (2.0 * float(np.mean(gy[:, c0:c1]))) / max(0.25, 2.0 * float(np.mean(gx[:, c0:c1])))
            stretch_ratios.append(edge_aniso / max(0.2, center_aniso))
        else:
            sharp_list.append(10.0)
            stretch_ratios.append(1.0)

    n = len(frames)
    mean_ire = round(sum(lumas) / n, 2)
    black_ratio = round(black_count / n, 4)
    over_r = round(sum(over_list) / n, 4)
    under_r = round(sum(under_list) / n, 4)
    sharp = round(sum(sharp_list) / n, 3)
    stretch = round(sum(stretch_ratios) / n, 3)
    confident_tilts = [(t, c) for t, c in horizon_tilts if c >= 0.45]
    max_tilt_deg = round(max((t for t, _ in confident_tilts), default=0.0), 2)
    max_tilt_conf = round(max((c for _, c in confident_tilts), default=0.0), 4)

    flags: list[str] = []
    hard_err = False
    if black_ratio >= 0.60 and not allow_low_key_dark:
        flags.append("corrupt_black_frames")
        hard_err = True
    if over_r > 0.55:
        flags.append("severe_highlight_blowout")
    if under_r > 0.80 and not allow_low_key_dark:
        flags.append("severe_shadow_crush")
    if sharp < 0.15 and black_ratio < 0.60:
        flags.append("flat_blank_texture")

    is_creative = (
        candidate is not None
        and isinstance(candidate.framing_recipe, ViewpointRecipe)
        and candidate.framing_recipe.projection_mode == "stereographic"
    )
    if not is_creative and max_tilt_conf >= 0.55 and max_tilt_deg >= 15.0:
        flags.append("severe_horizon_tilt")
        hard_err = True
    elif not is_creative and max_tilt_conf >= 0.45 and max_tilt_deg >= 8.0:
        flags.append("horizon_tilt_warning")
    has_human = candidate is not None and (
        bool(candidate.subject_ids) or any(c in candidate.categories for c in ("emotion", "interaction", "dialogue"))
    )
    wide_rect = (
        candidate is not None
        and isinstance(candidate.framing_recipe, ViewpointRecipe)
        and candidate.framing_recipe.projection_mode == "rectilinear"
        and candidate.framing_recipe.hfov_deg >= 94.0
    )
    measured_defects = list(flags)
    if not is_creative and has_human and (wide_rect or stretch >= 2.25):
        # Risk proxy: wide rectilinear framing or edge anisotropy with a human
        # subject. It is not a measurement of a stretched body.
        flags.append("edge_human_distortion")

    nadir_intrusion = bool(
        not is_creative
        and candidate is not None
        and isinstance(candidate.framing_recipe, ViewpointRecipe)
        and candidate.framing_recipe.pitch_deg < -42.0
    )
    if nadir_intrusion:
        # Risk proxy: a downward pitch may include the nadir; nothing here has
        # detected a selfie stick in the pixels.
        flags.append("nadir_selfie_stick_intrusion")
    proxy_risks = [f for f in flags if f not in measured_defects]

    if hard_err:
        verdict: AggregateVerdict = "FAIL"
    elif flags:
        verdict = "PASS_WITH_GAP"
    else:
        verdict = "PASS"

    return ShotPixelVerificationReport(
        shot_id=shot_id,
        output_path=str(path),
        sampled_frames=n,
        mean_luma_ire=mean_ire,
        black_frame_ratio=black_ratio,
        overexposed_ratio=over_r,
        underexposed_ratio=under_r,
        sharpness_var=sharp,
        edge_stretch_ratio=stretch,
        max_horizon_tilt_deg=max_tilt_deg,
        horizon_tilt_confidence=max_tilt_conf,
        nadir_intrusion_detected=nadir_intrusion,
        technical_hard_error=hard_err,
        detected_risk_flags=flags,
        measured_defects=measured_defects,
        proxy_risks=proxy_risks,
        verdict=verdict,
    )


def verify_rendered_sequence_pixels(
    rendered_shots: Sequence[dict[str, Any]],
    *,
    candidates_by_id: Optional[dict[str, CandidateShotV2]] = None,
) -> SequencePixelVerificationReport:
    """Run pixel-level visual verification across all rendered shots in a sequence."""
    reports: list[ShotPixelVerificationReport] = []
    flagged: list[str] = []
    any_hard = False

    if not rendered_shots:
        # Nothing rendered means nothing was verified; that is a failure, not a pass.
        return SequencePixelVerificationReport(
            verdict="FAIL",
            has_technical_hard_error=True,
            shot_reports=[
                ShotPixelVerificationReport(
                    shot_id="sequence",
                    output_path="",
                    sampled_frames=0,
                    mean_luma_ire=0.0,
                    black_frame_ratio=1.0,
                    overexposed_ratio=0.0,
                    underexposed_ratio=1.0,
                    sharpness_var=0.0,
                    edge_stretch_ratio=0.0,
                    technical_hard_error=True,
                    detected_risk_flags=["no_rendered_shots"],
                    measured_defects=["no_rendered_shots"],
                    verdict="FAIL",
                )
            ],
            flagged_shot_ids=["sequence"],
        )

    for item in rendered_shots:
        sid = str(item.get("shot_id") or "shot")
        cand_id = str(item.get("candidate_id") or sid)
        out_p = Path(str(item.get("output") or ""))
        cand = (candidates_by_id or {}).get(cand_id) or (candidates_by_id or {}).get(sid)
        rep = verify_rendered_mp4_pixels(out_p, shot_id=sid, candidate=cand)
        reports.append(rep)
        if rep.technical_hard_error:
            any_hard = True
        if rep.detected_risk_flags:
            flagged.append(sid)

    if any_hard or any(r.verdict == "FAIL" for r in reports):
        verdict: AggregateVerdict = "FAIL"
    elif flagged:
        verdict = "PASS_WITH_GAP"
    else:
        verdict = "PASS"

    return SequencePixelVerificationReport(
        verdict=verdict,
        has_technical_hard_error=any_hard,
        shot_reports=reports,
        flagged_shot_ids=flagged,
    )


def inject_post_render_findings_into_candidates(
    candidates: Sequence[CandidateShotV2],
    pixel_report: SequencePixelVerificationReport,
    *,
    render_id_to_candidate_id: Optional[dict[str, str]] = None,
) -> list[CandidateShotV2]:
    """Propagate real rendered pixel defects back onto CandidateShotV2.risk_flags for Critic rework."""
    flags_by_cand: dict[str, list[str]] = {}
    for sr in pixel_report.shot_reports:
        if not sr.detected_risk_flags:
            continue
        cid = (render_id_to_candidate_id or {}).get(sr.shot_id, sr.shot_id)
        flags_by_cand.setdefault(cid, []).extend(sr.detected_risk_flags)

    out: list[CandidateShotV2] = []
    for c in candidates:
        extra = flags_by_cand.get(c.shot_id)
        if extra:
            merged_flags = list(dict.fromkeys([*c.risk_flags, *extra]))
            out.append(c.model_copy(update={"risk_flags": merged_flags}))
        else:
            out.append(c)
    return out
