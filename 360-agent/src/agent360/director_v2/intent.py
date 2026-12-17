"""DIR-501: Edit Intent Contract V2 covering core user tasks and local edit constraints."""

from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class EditIntentContractV2(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["org.ovolab.vidovo.edit-intent/2"] = Field(
        default="org.ovolab.vidovo.edit-intent/2", alias="schema"
    )
    task_prompt: str = ""
    goal: Literal[
        "highlights_all",
        "coolest_shots",
        "story_reel",
        "subject_focus",
        "social_vertical",
        "mixed_edit",
        "local_rework",
        "export_nle",
    ] = "story_reel"
    scene_profile: str = "default"
    target_duration_ns: Optional[int] = Field(default=None, gt=0)
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"
    pace: Literal["slow", "medium", "fast"] = "medium"
    max_shots: int = Field(default=10, ge=1, le=100)
    include_subjects: list[str] = Field(default_factory=list)
    exclude_subjects: list[str] = Field(default_factory=list)
    preserve_original_motion: bool = False
    deduplicate_strong: bool = False
    opening_engine_hint: Optional[Literal["SPATIAL", "PLANAR"]] = None
    closing_engine_hint: Optional[Literal["SPATIAL", "PLANAR"]] = None
    routing_policy: Literal["strict", "best_effort", "interactive"] = "best_effort"
    nle_targets: list[str] = Field(default_factory=list)


def parse_edit_intent_v2(
    prompt: str,
    *,
    target_duration_seconds: Optional[int] = None,
    aspect_ratio: Optional[str] = None,
    scene_profile: Optional[str] = None,
    preferences: Optional[dict] = None,
) -> EditIntentContractV2:
    """Parse Section 12.1 natural-language editing instructions into EditIntentContractV2."""
    prefs = preferences or {}
    lower = prompt.strip().lower()

    # Duration parsing from prompt if not explicitly supplied
    dur_ns = target_duration_seconds * 1_000_000_000 if target_duration_seconds else None
    if dur_ns is None:
        m = re.search(r"(\d+)\s*(?:秒|s|sec|seconds?)", lower)
        if m:
            dur_ns = max(1, int(m.group(1))) * 1_000_000_000

    # Aspect ratio
    ar = aspect_ratio or str(prefs.get("aspect_ratio", "")).strip()
    if ar not in ("16:9", "9:16", "1:1"):
        if any(k in lower for k in ("竖屏", "vertical", "9:16", "reels", "shorts", "抖音", "小红书")):
            ar = "9:16"
        elif "1:1" in lower or "方形" in lower:
            ar = "1:1"
        else:
            ar = "16:9"

    # Scene inference
    scene = scene_profile or str(prefs.get("scene_profile", "")).strip() or "default"
    if scene == "default":
        for keywords, profile in (
            (("滑雪", "ski", "snowboard", "篮球", "运动", "sport", "骑行", "cycling"), "sports"),
            (("女儿", "孩子", "家庭", "亲子", "family", "kid", "daughter", "baby"), "family"),
            (("无人机", "航拍", "drone", "aerial"), "aerial"),
            (("访谈", "采访", "金句", "interview", "podcast"), "interview"),
            (("教程", "教学", "步骤", "tutorial", "how to"), "tutorial"),
            (("宠物", "猫", "狗", "pet", "dog", "cat"), "pets"),
            (("旅行", "旅游", "风景", "travel", "vlog", "漫步"), "travel"),
        ):
            if any(k in lower for k in keywords):
                scene = profile
                break

    # Goal inference
    goal = "story_reel"
    if any(k in lower for k in ("不改变", "保留原运镜", "keep original")):
        preserve_motion = True
    else:
        preserve_motion = bool(prefs.get("preserve_original_motion", False))

    if any(k in lower for k in ("所有精彩", "all highlights")):
        goal = "highlights_all"
    elif any(k in lower for k in ("最酷", "coolest", "best shots")):
        goal = "coolest_shots"
    elif any(k in lower for k in ("混剪", "mixed", "无人机、手机、全景")):
        goal = "mixed_edit"
    elif any(k in lower for k in ("运镜重新", "太重复", "不要这个人", "人物太小")):
        goal = "local_rework"
    elif any(k in lower for k in ("导出剪映", "pr工程", "premiere", "capcut", "resolve")):
        goal = "export_nle"
    elif ar == "9:16":
        goal = "social_vertical"

    pace = "fast" if any(k in lower for k in ("快", "节奏快", "fast", "酷", "动感")) else (
        "slow" if any(k in lower for k in ("慢", "舒缓", "slow", "电影感")) else "medium"
    )
    dedup = any(k in lower for k in ("重复", "dedup", "duplicate")) or bool(prefs.get("deduplicate_strong", False))

    nle_targets: list[str] = []
    if any(k in lower for k in ("剪映", "capcut", "jianying")):
        nle_targets.append("capcut")
    if any(k in lower for k in ("pr", "premiere")):
        nle_targets.append("premiere")
    if any(k in lower for k in ("达芬奇", "resolve")):
        nle_targets.append("resolve")

    policy_raw = str(prefs.get("routing_policy", "best_effort")).strip().lower()
    policy = policy_raw if policy_raw in ("strict", "best_effort", "interactive") else "best_effort"

    opening_hint: Optional[Literal["SPATIAL", "PLANAR"]] = None
    closing_hint: Optional[Literal["SPATIAL", "PLANAR"]] = None
    if any(k in lower for k in ("手机开场", "平面开场", "航拍开场", "drone opening", "phone opening", "flat opening")):
        opening_hint = "PLANAR"
    elif any(k in lower for k in ("全景开场", "360开场", "360 opening", "panoramic opening")):
        opening_hint = "SPATIAL"
    if any(k in lower for k in ("手机结尾", "平面结尾", "航拍结尾", "phone ending", "flat ending")):
        closing_hint = "PLANAR"
    elif any(k in lower for k in ("全景结尾", "360结尾", "360 ending", "panoramic ending")):
        closing_hint = "SPATIAL"

    return EditIntentContractV2(
        task_prompt=prompt,
        goal=goal,  # type: ignore[arg-type]
        scene_profile=scene,
        target_duration_ns=dur_ns,
        aspect_ratio=ar,  # type: ignore[arg-type]
        pace=pace,  # type: ignore[arg-type]
        max_shots=int(prefs.get("max_shots", 10)),
        include_subjects=list(prefs.get("include_subjects") or []),
        exclude_subjects=list(prefs.get("exclude_subjects") or []),
        preserve_original_motion=preserve_motion,
        deduplicate_strong=dedup,
        opening_engine_hint=opening_hint,
        closing_engine_hint=closing_hint,
        routing_policy=policy,  # type: ignore[arg-type]
        nle_targets=nle_targets,
    )
