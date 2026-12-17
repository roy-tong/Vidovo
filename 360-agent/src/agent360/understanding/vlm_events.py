"""AI-004: Evidence-Backed VLM Event Understanding (L3-L4).

Produces grounded event descriptions (what happened, cause/process/outcome, participating
subjects, 6-dimension highlight value) backed by explicit evidence_refs (contact sheets,
utterances, audio events, subject tracks), honoring CloudConsent & ModelCallBudget.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Optional, Protocol, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.highlight.quality_metrics import SIX_DIM_HIGHLIGHT_KEYS, six_dimension_highlight_value
from agent360.understanding.audio_intel import AudioEvent
from agent360.v2.perception import UtteranceSegment
from uep.vlm import CloudConsent, ModelCallBudget, VLMJudgment, VLMTask


class EventVLMProvider(Protocol):
    name: str
    execution_location: Literal["local", "cloud"]

    def analyze(self, task: VLMTask) -> VLMJudgment: ...


class SemanticEventUnderstanding(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["vidovo.semantic-event/1"] = Field(default="vidovo.semantic-event/1", alias="schema")
    event_id: str
    asset_id: str
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)
    status: Literal["VLM_INFERRED", "SIGNAL_INFERRED", "UNAVAILABLE", "BLOCKED"]
    event_type: str = "generic_event"
    what_happened: str
    cause: str = ""
    process: str = ""
    outcome: str = ""
    subjects: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    six_dim_value: dict[str, float] = Field(default_factory=dict)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    evidence_refs: list[str] = Field(default_factory=list)
    rationale: str = ""


class VLMEventAnalyzer:
    """AI-004: Multimodal event analyzer combining VLM reasoning with grounded local cues."""

    def __init__(
        self,
        provider: Optional[EventVLMProvider] = None,
        *,
        cloud_authorized: bool = False,
        cloud_consent: Optional[CloudConsent] = None,
        budget: Optional[ModelCallBudget] = None,
    ) -> None:
        self.provider = provider
        self.cloud_authorized = cloud_authorized
        self.cloud_consent = cloud_consent
        self.budget = budget

    def analyze_event(
        self,
        *,
        event_id: str,
        asset_id: str,
        start_ns: int,
        end_ns: int,
        frame_evidence_refs: Sequence[str] = (),
        utterances: Sequence[UtteranceSegment] = (),
        audio_events: Sequence[AudioEvent] = (),
        subjects: Sequence[str] = (),
        motion_energy: float = 0.0,
        categories: Sequence[str] = (),
        scene_profile: str = "default",
    ) -> SemanticEventUnderstanding:
        ev_refs = list(dict.fromkeys(str(r) for r in frame_evidence_refs if r))
        window_utts = [u for u in utterances if u.end_ns >= start_ns and u.start_ns <= end_ns]
        window_aud = [a for a in audio_events if a.end_ns >= start_ns and a.start_ns <= end_ns]
        for u in window_utts:
            ev_refs.append(f"asr:{u.utterance_id}")
        for a in window_aud:
            ev_refs.append(f"audio_event:{a.event_id}:{a.label}")

        # Try VLM if configured, authorized, within budget, and frame evidence exists
        vlm_status: Optional[Literal["VLM_INFERRED", "BLOCKED", "UNAVAILABLE"]] = None
        if self.provider is not None and frame_evidence_refs:
            loc = getattr(self.provider, "execution_location", "cloud")
            task = VLMTask(
                task_type="event_semantics",
                candidate_id=event_id,
                asset_id=asset_id,
                source_range_ns=[start_ns, end_ns],
                evidence_refs=list(frame_evidence_refs),
                evidence_kind="frames",
                requires_cloud=(loc == "cloud"),
            )
            cloud_denied = loc == "cloud" and (
                not self.cloud_authorized
                or (self.cloud_consent is not None and not self.cloud_consent.allows(task))
            )
            if cloud_denied:
                vlm_status = "BLOCKED"
            elif self.budget is not None and not self.budget.try_acquire():
                vlm_status = "BLOCKED"
            else:
                judgment = self.provider.analyze(task)
                if judgment.status in ("VERIFIED", "UNVERIFIED"):
                    scores = judgment.scores or {}
                    six_dim = {
                        k: round(
                            max(0.0, min(1.0, float(scores[k]) / 5.0 if float(scores[k]) > 1.0 else float(scores[k]))),
                            4,
                        )
                        for k in SIX_DIM_HIGHLIGHT_KEYS
                        if k in scores
                    }
                    if len(six_dim) < len(SIX_DIM_HIGHLIGHT_KEYS):
                        inferred = six_dimension_highlight_value(
                            {
                                "categories": list(categories),
                                "motion_energy": motion_energy,
                                "has_dialogue": bool(window_utts),
                                "six_dim_value": six_dim,
                            },
                            scene_profile=scene_profile,
                        )["dimensions"]
                        six_dim = {**inferred, **six_dim}
                    desc = judgment.rationale or f"VLM-observed {judgment.event_type or 'event'}"
                    return SemanticEventUnderstanding(
                        event_id=event_id,
                        asset_id=asset_id,
                        start_ns=start_ns,
                        end_ns=end_ns,
                        status="VLM_INFERRED",
                        event_type=str(judgment.event_type or "vlm_event"),
                        what_happened=desc,
                        cause=f"Triggered by observed visual/audio cues ({len(ev_refs)} refs)",
                        process=desc,
                        outcome=str(judgment.narrative_role or "completed_event"),
                        subjects=list(subjects),
                        categories=list(categories) or [str(judgment.event_type or "action")],
                        six_dim_value=six_dim,
                        confidence=round(min(0.95, max(0.55, float(scores.get("confidence", 0.82)))), 4),
                        evidence_refs=ev_refs,
                        rationale=f"Grounded VLM inference via {judgment.provider} ({judgment.model})",
                    )

        # Honest local multimodal signal synthesis (never claims VLM_INFERRED)
        aud_labels = sorted({a.label for a in window_aud if a.label != "ambient_quiet"})
        has_real_speech = any(
            u.text and not u.text.startswith("[") for u in window_utts
        )
        inferred_cats = list(categories)
        if motion_energy >= 0.45 and "action" not in inferred_cats:
            inferred_cats.append("action")
        if "laughter_cheer" in aud_labels or "applause" in aud_labels:
            if "emotion" not in inferred_cats:
                inferred_cats.append("emotion")
        if has_real_speech and "dialogue" not in inferred_cats:
            inferred_cats.append("dialogue")
        if not inferred_cats:
            inferred_cats.append("visual")

        val_info = six_dimension_highlight_value(
            {
                "categories": inferred_cats,
                "motion_energy": motion_energy,
                "has_dialogue": has_real_speech,
                "personal_subjects": list(subjects),
            },
            scene_profile=scene_profile,
        )
        subj_phrase = ", ".join(subjects[:3]) if subjects else "scene subject"
        speech_excerpt = next((u.text[:80] for u in window_utts if u.text and not u.text.startswith("[")), "")
        what = (
            f"{subj_phrase}: spoken segment \"{speech_excerpt}\""
            if speech_excerpt
            else f"{subj_phrase}: {', '.join(inferred_cats)} event (motion={motion_energy:.2f}, audio={aud_labels or ['quiet']})"
        )
        status: Literal["VLM_INFERRED", "SIGNAL_INFERRED", "UNAVAILABLE", "BLOCKED"] = (
            "BLOCKED" if (vlm_status == "BLOCKED" and not ev_refs) else "SIGNAL_INFERRED"
        )
        return SemanticEventUnderstanding(
            event_id=event_id,
            asset_id=asset_id,
            start_ns=start_ns,
            end_ns=end_ns,
            status=status,
            event_type=inferred_cats[0],
            what_happened=what,
            cause=f"Multimodal cues: motion={motion_energy:.2f}, audio={aud_labels or ['ambient']}",
            process=f"Tracked {len(subjects)} subject(s) over {(end_ns - start_ns) / 1e9:.2f}s",
            outcome="event_segment_complete",
            subjects=list(subjects),
            categories=inferred_cats,
            six_dim_value=val_info["dimensions"],
            confidence=round(min(0.80, 0.42 + 0.08 * len(ev_refs)), 4),
            evidence_refs=ev_refs,
            rationale=(
                "Cloud VLM blocked/unauthorized; synthesized honestly from local multimodal cues only."
                if vlm_status == "BLOCKED"
                else "Synthesized from local multimodal perception signals (no VLM invoked)."
            ),
        )
