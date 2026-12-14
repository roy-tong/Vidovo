"""QA-603: Bounded Targeted Repair Controller (max 2 automatic rounds + local user feedback)."""

from __future__ import annotations

from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.highlight.spatial_v2 import SpatialHighlightEngineV2, evaluate_spatial_critic_v2
from agent360.planar.critic import evaluate_planar_shot_critic
from agent360.planar.engine import PlanarHighlightEngine
from agent360.v2.contracts import CandidateShotV2

RepairOutcome = Literal["ACCEPTED", "REPAIRED", "REPLACED", "ESCALATED"]


class RepairStepReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    round_index: int
    shot_id: str
    engine: Literal["SPATIAL", "PLANAR"]
    action: str
    before_quality: float
    after_quality: float
    before_status: str
    after_status: str


class RepairResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shot: CandidateShotV2
    outcome: RepairOutcome
    rounds_used: int
    receipts: list[RepairStepReceipt] = Field(default_factory=list)
    escalation_reason: Optional[str] = None


# Section 13.2 local feedback routing table
USER_FEEDBACK_TO_SCOPE: dict[str, dict[str, Any]] = {
    "subject_too_small": {"scope": "single_shot_framing", "planar_action": "REFRAME", "spatial_action": "ADJUST_VIEWPOINT"},
    "pan_too_fast": {"scope": "single_shot_motion", "planar_action": "SMOOTH_CROP_PATH", "spatial_action": "SMOOTH_MOTION"},
    "crop_clipped": {"scope": "single_shot_framing", "planar_action": "WIDEN_CROP", "spatial_action": "WIDEN_FOV"},
    "preserve_aspect": {"scope": "single_shot_framing", "planar_action": "PRESERVE_ASPECT", "spatial_action": "WIDEN_FOV"},
    "shaky": {"scope": "single_shot_motion", "planar_action": "STABILIZE", "spatial_action": "SMOOTH_MOTION"},
    "boundary_truncated": {"scope": "single_shot_boundary", "planar_action": "EXTEND_BOUNDARY", "spatial_action": "CHANGE_BOUNDARY"},
}


class TargetedRepairController:
    """Bounded Critic -> Attribution -> Repair -> Independent Revalidation loop (max 2 rounds)."""

    def __init__(
        self,
        *,
        planar_engine: Optional[PlanarHighlightEngine] = None,
        spatial_engine: Optional[SpatialHighlightEngineV2] = None,
        max_rounds: int = 2,
    ) -> None:
        self.planar_engine = planar_engine or PlanarHighlightEngine()
        self.spatial_engine = spatial_engine or SpatialHighlightEngineV2()
        self.max_rounds = max(1, min(2, max_rounds))

    def _critique(self, shot: CandidateShotV2) -> tuple[str, list[str], list[str]]:
        if shot.engine == "PLANAR":
            rep = evaluate_planar_shot_critic(shot)
            return rep.status, list(rep.recommended_actions), list(rep.unfixable_flags)
        rep_s = evaluate_spatial_critic_v2(shot)
        return rep_s.status, list(rep_s.recommended_actions), []

    def repair_if_needed(
        self,
        shot: CandidateShotV2,
        *,
        alternatives: Sequence[CandidateShotV2] = (),
        context: Optional[dict[str, Any]] = None,
    ) -> RepairResult:
        current = shot
        receipts: list[RepairStepReceipt] = []
        status, actions, unfixable = self._critique(current)
        if status == "PASS":
            return RepairResult(shot=current, outcome="ACCEPTED", rounds_used=0)

        for round_idx in range(1, self.max_rounds + 1):
            if unfixable or not actions or actions[0] == "REPLACE_SHOT":
                # Try selecting a higher-quality alternative candidate for the same event
                alt = next(
                    (
                        cand
                        for cand in sorted(alternatives, key=lambda c: c.shot_quality, reverse=True)
                        if cand.shot_id != current.shot_id
                        and cand.event_id == current.event_id
                        and cand.shot_quality > current.shot_quality
                    ),
                    None,
                )
                if alt is not None:
                    return RepairResult(
                        shot=alt,
                        outcome="REPLACED",
                        rounds_used=round_idx,
                        receipts=receipts,
                    )
                return RepairResult(
                    shot=current,
                    outcome="ESCALATED",
                    rounds_used=round_idx - 1,
                    receipts=receipts,
                    escalation_reason=f"Unfixable or irreplaceable shot issue: {unfixable or actions}",
                )

            action = actions[0]
            before_q = current.shot_quality
            before_status = status
            if current.engine == "PLANAR":
                repaired = self.planar_engine.repair_shot(current, action, context=context)
            else:
                repaired = self.spatial_engine.repair_shot(current, action, context=context)

            after_status, after_actions, after_unfixable = self._critique(repaired)
            receipts.append(
                RepairStepReceipt(
                    round_index=round_idx,
                    shot_id=current.shot_id,
                    engine=current.engine,
                    action=action,
                    before_quality=before_q,
                    after_quality=repaired.shot_quality,
                    before_status=before_status,
                    after_status=after_status,
                )
            )
            current = repaired
            status, actions, unfixable = after_status, after_actions, after_unfixable
            if status == "PASS":
                return RepairResult(
                    shot=current,
                    outcome="REPAIRED",
                    rounds_used=round_idx,
                    receipts=receipts,
                )

        if status == "PASS_WITH_GAP":
            return RepairResult(
                shot=current,
                outcome="REPAIRED",
                rounds_used=self.max_rounds,
                receipts=receipts,
            )
        return RepairResult(
            shot=current,
            outcome="ESCALATED",
            rounds_used=self.max_rounds,
            receipts=receipts,
            escalation_reason=f"Exceeded max_rounds={self.max_rounds} with status={status}",
        )

    def apply_user_feedback(
        self,
        shot: CandidateShotV2,
        feedback_kind: str,
        *,
        context: Optional[dict[str, Any]] = None,
    ) -> tuple[CandidateShotV2, str]:
        """Apply targeted single-shot feedback without rerunning upstream understanding."""
        spec = USER_FEEDBACK_TO_SCOPE.get(feedback_kind)
        if spec is None:
            raise ValueError(f"unsupported local feedback kind: {feedback_kind}")
        action = spec["planar_action"] if shot.engine == "PLANAR" else spec["spatial_action"]
        if shot.engine == "PLANAR":
            updated = self.planar_engine.repair_shot(shot, action, context=context)
        else:
            updated = self.spatial_engine.repair_shot(shot, action, context=context)
        return updated, spec["scope"]
