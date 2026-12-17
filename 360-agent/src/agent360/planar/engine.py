"""Planar Highlight Engine (P1-P6): complete independent planar cinematography & highlight system."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.planar.composition import plan_planar_framing_candidates
from agent360.planar.critic import PlanarCriticReport, evaluate_planar_shot_critic
from agent360.planar.highlight import discover_planar_events
from agent360.planar.motion_directing import CropOptimizerConfig, optimize_planar_crop_path
from agent360.planar.understanding import PlanarUnderstandingReport, understand_planar_asset
from agent360.v2.contracts import (
    CandidateShotV2,
    EventDescriptorV2,
    HighlightDescriptorV2,
    ShotRoleV2,
    TimeRangeV2,
)
from agent360.v2.interfaces import BaseHighlightEngine
from agent360.v2.perception import OCRRegion, SharedPerceptionBundle, UtteranceSegment
from agent360.v2.recipes import CropBox, CropRecipe, TransformKeyframe, TransformTrajectory
from uep.planar_transform import PlanarTransformGraph
from uep.projection import ProjectionDescriptorV2


def _output_dims(aspect_ratio: str) -> tuple[int, int]:
    if aspect_ratio == "9:16":
        return 1080, 1920
    if aspect_ratio == "1:1":
        return 1080, 1080
    return 1920, 1080


def _infer_planar_roles(ev: EventDescriptorV2, shot_scale: str, index: int, total: int) -> list[ShotRoleV2]:
    roles: list[ShotRoleV2] = []
    cats = set(ev.categories)
    score = ev.event_value.score if ev.event_value else 60.0
    if score >= 82.0:
        roles.append("PEAK")
    if "action" in cats or "achievement" in cats:
        roles.append("ACTION")
    if "emotion" in cats or "interaction" in cats:
        roles.append("REACTION")
    if "visual" in cats and shot_scale in ("WS", "EWS", "MLS"):
        roles.append("ESTABLISHING")
    if "dialogue" in cats or "knowledge" in cats:
        roles.append("CONTEXT")
    if shot_scale in ("CU", "ECU"):
        roles.append("DETAIL")
    if index == 0 and score >= 75.0:
        roles.append("HOOK")
    if index == total - 1 and "visual" in cats:
        roles.append("CLOSURE")
    if not roles:
        roles.append("B_ROLL")
    return list(dict.fromkeys(roles))


class PlanarHighlightDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["org.ovolab.vidovo.planar-highlight-document/1"] = Field(
        default="org.ovolab.vidovo.planar-highlight-document/1", alias="schema"
    )
    asset_id: str
    source_path: str
    projection_ref: str
    scene_profile: str
    aspect_ratio: str
    understanding: PlanarUnderstandingReport
    events: list[EventDescriptorV2] = Field(default_factory=list)
    highlights: list[HighlightDescriptorV2] = Field(default_factory=list)
    candidate_shots: list[CandidateShotV2] = Field(default_factory=list)
    critic_reports: list[PlanarCriticReport] = Field(default_factory=list)
    transform_graphs: list[PlanarTransformGraph] = Field(default_factory=list)
    status: Literal["PLANNED", "PARTIAL", "UNCHECKED"] = "PLANNED"
    limitations: list[str] = Field(default_factory=list)


class PlanarHighlightEngine(BaseHighlightEngine):
    """Six-layer Planar Intelligence Engine (P1-P6), strictly independent of Spatial Engine."""

    engine_kind = "PLANAR"

    def __init__(
        self,
        *,
        perception: Optional[SharedPerceptionBundle] = None,
        optimizer_config: CropOptimizerConfig = CropOptimizerConfig(),
    ) -> None:
        self.perception = perception or SharedPerceptionBundle()
        self.optimizer_config = optimizer_config

    def supports_projection(self, descriptor: ProjectionDescriptorV2) -> bool:
        return descriptor.is_actionable and descriptor.is_planar

    def run_document(
        self,
        source_path: Path,
        descriptor: ProjectionDescriptorV2,
        *,
        scene_profile: str = "default",
        aspect_ratio: str = "16:9",
        user_goal: str = "",
        target_duration_ns: Optional[int] = None,
        preserve_original_motion: bool = False,
        allow_split_layout: bool = False,
        utterances: Optional[Sequence[UtteranceSegment]] = None,
        ocr_regions: Optional[Sequence[OCRRegion]] = None,
        projection_ref: Optional[str] = None,
    ) -> PlanarHighlightDocument:
        if not self.supports_projection(descriptor):
            raise ValueError(
                f"PlanarHighlightEngine refuses non-planar or unresolved projection: "
                f"type={descriptor.projection.type}, status={descriptor.classification.status}"
            )
        out_w, out_h = _output_dims(aspect_ratio)
        proj_ref = projection_ref or f"assets/projections/{descriptor.asset_id}.json"

        # P1: Shot & Event Understanding
        understanding = understand_planar_asset(
            source_path,
            asset_id=descriptor.asset_id,
            scene_profile=scene_profile,
            perception=self.perception,
            duration_ns_hint=descriptor.media_probe.duration_ns or None,
            utterances=utterances,
            ocr_regions=ocr_regions,
        )

        # P2 & P5: Highlight Evaluation & Temporal Event Structure
        events, highlights = discover_planar_events(understanding, user_goal=user_goal)

        raw_by_id = {rs.raw_shot_id: rs for rs in understanding.raw_shots}
        candidates: list[CandidateShotV2] = []
        critic_reports: list[PlanarCriticReport] = []
        transform_graphs: list[PlanarTransformGraph] = []

        # P3, P4, P6: Composition Planning, Motion Directing, Critic
        for ev_idx, ev in enumerate(events):
            ev_raw = raw_by_id.get(ev.evidence_refs[0]) if ev.evidence_refs else (
                understanding.raw_shots[0] if understanding.raw_shots else None
            )
            framing_pool = plan_planar_framing_candidates(
                ev.event_id,
                understanding.subject_tracks,
                ev.source_range.start_ns,
                ev.source_range.end_ns,
                source_width=max(1, understanding.width or descriptor.media_probe.width),
                source_height=max(1, understanding.height or descriptor.media_probe.height),
                output_width=out_w,
                output_height=out_h,
                target_aspect_ratio=aspect_ratio,
                ocr_regions=understanding.ocr_regions,
                allow_split_layout=allow_split_layout,
            )
            shot_scale = ev_raw.shot_scale if ev_raw else "MS"
            roles = _infer_planar_roles(ev, shot_scale, ev_idx, len(events))
            ev_val_score = ev.event_value.score if ev.event_value else 60.0
            peak_phase = next((p for p in ev.phases if p.phase == "peak"), None)
            peak_t = (peak_phase.start_ns + peak_phase.end_ns) // 2 if peak_phase else (ev.source_range.start_ns + ev.source_range.end_ns) // 2

            for cand_idx, crop_recipe in enumerate(framing_pool):
                shot_id = f"plshot_{ev.event_id}_{cand_idx + 1:02d}"
                traj, uep_ptg = optimize_planar_crop_path(
                    shot_id,
                    descriptor.asset_id,
                    crop_recipe,
                    understanding.subject_tracks,
                    ev.source_range.start_ns,
                    ev.source_range.end_ns,
                    source_width=max(1, understanding.width or descriptor.media_probe.width),
                    source_height=max(1, understanding.height or descriptor.media_probe.height),
                    output_width=out_w,
                    output_height=out_h,
                    raw_shot=ev_raw,
                    preserve_original_motion=preserve_original_motion,
                    config=self.optimizer_config,
                )
                draft_shot = CandidateShotV2(
                    shot_id=shot_id,
                    asset_id=descriptor.asset_id,
                    source_path=str(source_path.resolve()),
                    projection_ref=proj_ref,
                    engine="PLANAR",
                    event_id=ev.event_id,
                    source_range=ev.source_range,
                    event_phases=list(ev.phases),
                    peak_time_ns=peak_t,
                    event_value=round(ev_val_score, 2),
                    shot_quality=75.0,
                    score_provenance=f"planar_highlight_v2:{ev.event_id}",
                    event_value_detail=ev.event_value,
                    shot_roles=roles,
                    categories=list(ev.categories),
                    subject_ids=list(ev.subject_ids),
                    shot_scale=shot_scale,
                    framing_recipe_ref=crop_recipe.recipe_id,
                    motion_recipe_ref=traj.motion_id,
                    framing_recipe=crop_recipe,
                    motion_recipe=traj,
                    render_state="PLANNED",
                    render_cost_estimate=1.0,
                    has_dialogue=bool(ev.utterance_text),
                )
                critic = evaluate_planar_shot_critic(
                    draft_shot,
                    raw_shot=ev_raw,
                    has_audio=descriptor.capabilities.has_audio,
                )
                final_shot = draft_shot.model_copy(
                    update={
                        "shot_quality": critic.quality.score,
                        "shot_quality_detail": critic.quality,
                        "quality_evidence_refs": [f"planar_critic:{shot_id}"],
                        "risk_flags": list(critic.unfixable_flags),
                    }
                )
                candidates.append(final_shot)
                critic_reports.append(critic)
                transform_graphs.append(uep_ptg)

        status: Literal["PLANNED", "PARTIAL", "UNCHECKED"] = (
            "UNCHECKED" if not candidates else "PLANNED"
        )
        return PlanarHighlightDocument(
            asset_id=descriptor.asset_id,
            source_path=str(source_path.resolve()),
            projection_ref=proj_ref,
            scene_profile=understanding.scene_profile,
            aspect_ratio=aspect_ratio,
            understanding=understanding,
            events=events,
            highlights=highlights,
            candidate_shots=candidates,
            critic_reports=critic_reports,
            transform_graphs=transform_graphs,
            status=status,
            limitations=[
                "Planar event and shot quality scores are deterministic planning estimates, not human MOS acceptance.",
                "Real-world two-reviewer Planar Gold Set and NLE host verification remain external gates.",
                "Planar engine cannot invent out-of-frame visual information; unfixable source blur is flagged honestly.",
            ],
        )

    def produce_candidates(
        self,
        source_path: Path,
        descriptor: ProjectionDescriptorV2,
        *,
        scene_profile: str = "default",
        aspect_ratio: str = "16:9",
        user_goal: str = "",
        target_duration_ns: Optional[int] = None,
        extra_context: Optional[dict[str, Any]] = None,
    ) -> tuple[list[EventDescriptorV2], list[HighlightDescriptorV2], list[CandidateShotV2]]:
        ctx = extra_context or {}
        doc = self.run_document(
            source_path,
            descriptor,
            scene_profile=scene_profile,
            aspect_ratio=aspect_ratio,
            user_goal=user_goal,
            target_duration_ns=target_duration_ns,
            preserve_original_motion=bool(ctx.get("preserve_original_motion", False)),
            allow_split_layout=bool(ctx.get("allow_split_layout", False)),
            utterances=ctx.get("utterances"),
            ocr_regions=ctx.get("ocr_regions"),
            projection_ref=ctx.get("projection_ref"),
        )
        return doc.events, doc.highlights, doc.candidate_shots

    def repair_shot(
        self,
        shot: CandidateShotV2,
        action: str,
        *,
        context: Optional[dict[str, Any]] = None,
    ) -> CandidateShotV2:
        """Apply targeted local planar repair without rerunning P1 understanding."""
        if shot.engine != "PLANAR" or not isinstance(shot.framing_recipe, CropRecipe) or not isinstance(shot.motion_recipe, TransformTrajectory):
            raise ValueError("PlanarHighlightEngine.repair_shot requires a PLANAR shot with planar recipes")
        ctx = context or {}
        framing = shot.framing_recipe
        motion = shot.motion_recipe
        new_range = shot.source_range

        if action == "PRESERVE_ASPECT":
            full = CropBox(cx=0.5, cy=0.5, width=1.0, height=1.0)
            framing = framing.model_copy(
                update={
                    "strategy": "LETTERBOX_FIT",
                    "preserve_original_framing": True,
                    "crop": full,
                    "subject_safety_margin": 1.0,
                    "effective_resolution_ratio": max(framing.effective_resolution_ratio, 0.9),
                    "letterbox_background": "blur",
                }
            )
            motion = motion.model_copy(
                update={
                    "motion_type": "PRESERVE",
                    "keyframes": [
                        TransformKeyframe(media_time_ns=new_range.start_ns, cx=0.5, cy=0.5, width=1.0, height=1.0),
                        TransformKeyframe(media_time_ns=new_range.end_ns, cx=0.5, cy=0.5, width=1.0, height=1.0),
                    ],
                    "max_pan_speed_norm_s": 0.0,
                }
            )
        elif action in ("WIDEN_CROP", "REFRAME"):
            new_w = min(1.0, framing.crop.width * 1.18)
            new_h = min(1.0, framing.crop.height * 1.18)
            new_cx = max(new_w / 2.0, min(1.0 - new_w / 2.0, framing.crop.cx))
            new_cy = max(new_h / 2.0, min(1.0 - new_h / 2.0, framing.crop.cy))
            widened = CropBox(cx=round(new_cx, 4), cy=round(new_cy, 4), width=round(new_w, 4), height=round(new_h, 4))
            framing = framing.model_copy(
                update={
                    "crop": widened,
                    "subject_safety_margin": min(1.0, framing.subject_safety_margin + 0.15),
                    "effective_resolution_ratio": min(1.0, framing.effective_resolution_ratio * 1.18),
                }
            )
            motion = motion.model_copy(
                update={
                    "keyframes": [
                        kf.model_copy(update={"cx": widened.cx, "cy": widened.cy, "width": widened.width, "height": widened.height})
                        for kf in motion.keyframes
                    ]
                }
            )
        elif action == "SMOOTH_CROP_PATH":
            mean_cx = round(sum(kf.cx for kf in motion.keyframes) / len(motion.keyframes), 4)
            mean_cy = round(sum(kf.cy for kf in motion.keyframes) / len(motion.keyframes), 4)
            smoothed = [
                kf.model_copy(update={"cx": round(0.5 * kf.cx + 0.5 * mean_cx, 4), "cy": round(0.5 * kf.cy + 0.5 * mean_cy, 4)})
                for kf in motion.keyframes
            ]
            motion = motion.model_copy(
                update={
                    "keyframes": smoothed,
                    "max_pan_speed_norm_s": round(motion.max_pan_speed_norm_s * 0.45, 4),
                }
            )
        elif action == "STABILIZE":
            motion = motion.model_copy(
                update={
                    "motion_type": "STABILIZATION",
                    "stabilization_strength": min(0.35, max(0.20, motion.stabilization_strength + 0.15)),
                }
            )
        elif action in ("EXTEND_BOUNDARY", "RESTORE_UTTERANCE"):
            pad_ns = int(ctx.get("pad_ns", 500_000_000))
            max_dur_ns = int(ctx.get("source_duration_ns", new_range.end_ns + pad_ns))
            new_start = max(0, new_range.start_ns - pad_ns)
            new_end = min(max_dur_ns, new_range.end_ns + pad_ns)
            new_range = TimeRangeV2(start_ns=new_start, end_ns=max(new_start + 1, new_end))

        repaired = shot.model_copy(
            update={
                "source_range": new_range,
                "framing_recipe": framing,
                "motion_recipe": motion,
                "render_state": "PLANNED",
            }
        )
        critic = evaluate_planar_shot_critic(repaired)
        return repaired.model_copy(
            update={
                "shot_quality": critic.quality.score,
                "shot_quality_detail": critic.quality,
            }
        )
