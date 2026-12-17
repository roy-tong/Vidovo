"""AI-007: User-Intent-Driven 6-Dimension Highlight Ranking.

Parses natural-language requests into dynamic 6-dimension value policies (event, visual,
action, emotion, information, personal) + subject filters + hidden/cover preferences so the
same source footage yields genuinely differentiated highlight rankings for different prompts.
"""

from __future__ import annotations

import re
from typing import Any, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.highlight.quality_metrics import (
    SCENE_VALUE_WEIGHT_PROFILES,
    SIX_DIM_HIGHLIGHT_KEYS,
    six_dimension_highlight_value,
)


class DynamicValuePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = ""
    scene_profile: str = "default"
    weights: dict[str, float] = Field(default_factory=dict)
    required_subjects: list[str] = Field(default_factory=list)
    boost_hidden_off_axis: bool = False
    boost_cover_opener: bool = False
    top_k: Optional[int] = Field(default=None, ge=1)
    rationale: str = ""


_NUM_WORDS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _extract_top_k(prompt: str) -> Optional[int]:
    m = re.search(r"(\d+)\s*(?:个|段|条|moments?|clips?|shots?)", prompt, re.IGNORECASE)
    if m:
        return max(1, int(m.group(1)))
    m_cn = re.search(r"([一两二三四五六七八九十])\s*(?:个|段|条)", prompt)
    if m_cn:
        return _NUM_WORDS.get(m_cn.group(1))
    return None


def parse_value_policy_from_prompt(
    prompt: str,
    *,
    scene_profile: str = "default",
) -> DynamicValuePolicy:
    """AI-007: Translate natural-language highlight intent into a dynamic 6-dim value policy."""
    text = prompt.strip()
    lower = text.lower()
    weights = dict(SCENE_VALUE_WEIGHT_PROFILES.get(scene_profile, SCENE_VALUE_WEIGHT_PROFILES["default"]))
    required_subjects: list[str] = []
    boost_hidden = False
    boost_cover = False
    notes: list[str] = []

    if any(k in lower for k in ("惊险", "刺激", "极限", "高速", "酷", "动作", "thrilling", "extreme", "action", "fastest", "stunt")):
        weights["action_value"] = 5.0
        weights["event_value"] = 5.0
        weights["visual_value"] = 2.5
        weights["information_value"] = 1.0
        notes.append("boosted action & event for thrilling moments")

    if any(k in lower for k in ("女儿", "孩子", "宝宝", "儿子", "家人", "朋友", "daughter", "child", "kid", "family", "smile", "微笑", "挥手")):
        weights["personal_value"] = 5.0
        weights["emotion_value"] = 5.0
        weights["action_value"] = 2.0
        for token, canonical in (
            ("女儿", "daughter"),
            ("daughter", "daughter"),
            ("孩子", "child"),
            ("child", "child"),
            ("宝宝", "baby"),
            ("儿子", "son"),
        ):
            if token in lower and canonical not in required_subjects:
                required_subjects.append(canonical)
        notes.append("boosted personal & emotion for family/subject focus")

    if any(k in lower for k in ("封面", "开场", "震撼", "风景", "日落", "cover", "thumbnail", "opener", "scenic", "landscape", "sunset")):
        weights["visual_value"] = 5.0
        weights["emotion_value"] = max(weights["emotion_value"], 3.5)
        boost_cover = True
        notes.append("boosted visual & cover/opener framing value")

    if any(k in lower for k in ("没注意到", "没有注意到", "隐藏", "忽略", "hidden", "missed", "behind", "unnoticed")):
        boost_hidden = True
        weights["event_value"] = max(weights["event_value"], 4.5)
        weights["visual_value"] = max(weights["visual_value"], 4.0)
        notes.append("enabled hidden off-axis discovery boost")

    if any(k in lower for k in ("旅行意义", "意义", "故事", "难忘", "meaningful", "story", "memorable", "journey")):
        weights["event_value"] = 4.5
        weights["visual_value"] = 4.5
        weights["emotion_value"] = 5.0
        weights["personal_value"] = 4.5
        notes.append("balanced narrative/meaningful travel profile")

    if any(k in lower for k in ("金句", "对话", "说话", "讲解", "观点", "quote", "speech", "dialogue", "key point", "insight")):
        weights["information_value"] = 5.0
        weights["emotion_value"] = max(weights["emotion_value"], 3.5)
        weights["action_value"] = 1.0
        notes.append("boosted information value for dialogue/insights")

    return DynamicValuePolicy(
        prompt=text,
        scene_profile=scene_profile,
        weights=weights,
        required_subjects=required_subjects,
        boost_hidden_off_axis=boost_hidden,
        boost_cover_opener=boost_cover,
        top_k=_extract_top_k(text),
        rationale="; ".join(notes) or f"scene default ({scene_profile})",
    )


def rank_highlights_by_intent(
    events: Sequence[dict[str, Any]],
    prompt: str,
    *,
    scene_profile: str = "default",
    policy: Optional[DynamicValuePolicy] = None,
) -> dict[str, Any]:
    """AI-007: Rank candidate events strictly according to the user's dynamic 6-dim value policy."""
    active_policy = policy or parse_value_policy_from_prompt(prompt, scene_profile=scene_profile)
    scored: list[dict[str, Any]] = []

    for idx, ev in enumerate(events):
        val = six_dimension_highlight_value(
            ev,
            scene_profile=active_policy.scene_profile,
            custom_weights=active_policy.weights,
        )
        base_score = float(val["highlight_value"])
        bonus = 0.0
        matched_required_subject = True

        # Check required subjects against subject_ids / tags / description
        if active_policy.required_subjects:
            haystack = " ".join(
                [
                    *(str(s) for s in (ev.get("subjects") or ev.get("subject_ids") or ())),
                    str(ev.get("description") or ev.get("what_happened") or ""),
                    *(str(t) for t in (ev.get("tags") or ())),
                ]
            ).lower()
            matched_required_subject = any(req.lower() in haystack for req in active_policy.required_subjects)
            if matched_required_subject:
                bonus += 0.25
            else:
                bonus -= 0.40

        if active_policy.boost_hidden_off_axis and bool(ev.get("is_off_axis") or ev.get("hidden_moment")):
            bonus += 0.22

        if active_policy.boost_cover_opener:
            framing_q = float(ev.get("framing_score", ev.get("shot_quality", 0.7)) or 0.7)
            if framing_q > 1.0:
                framing_q /= 100.0
            bonus += 0.15 * framing_q

        final_score = round(max(0.0, min(1.0, base_score + bonus)), 4)
        scored.append(
            {
                "event_id": str(ev.get("event_id") or f"ev_{idx + 1:03d}"),
                "intent_score": final_score,
                "base_six_dim_score": val["highlight_value"],
                "dominant_dimension": val["dominant_dimension"],
                "dimensions": val["dimensions"],
                "matched_required_subject": matched_required_subject,
                "event": ev,
            }
        )

    scored.sort(key=lambda item: item["intent_score"], reverse=True)
    if active_policy.top_k is not None:
        selected = scored[: active_policy.top_k]
    else:
        selected = scored

    return {
        "schema": "vidovo.intent-highlight-ranking/1",
        "policy": active_policy.model_dump(mode="json"),
        "ranked": selected,
        "total_candidates": len(events),
    }
