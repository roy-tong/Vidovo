from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from agent360.editorial import CAMERA_ACTIONS, EVENT_TERMS, SCENE_TERMS, CameraAction, EditGoal
from agent360.jobs import OutputTarget


class EditingIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene: Optional[str] = None
    requested_events: list[str] = Field(default_factory=list)
    unverified_event_requests: list[str] = Field(default_factory=list)
    style: Optional[str] = None
    pace: Optional[str] = None
    camera_action: CameraAction = "Follow"
    camera_action_pinned: bool = False
    max_shots: int = Field(default=3, gt=0)
    max_shots_pinned: bool = False
    selection_goal: Literal["coverage", "curated", "balanced"] = "balanced"
    edit_goal: EditGoal = "balanced"
    interaction_mode: Literal["auto", "discovery", "pro"] = "auto"
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    target_duration_ns: Optional[int] = Field(default=None, gt=0)


def _max_shots(value) -> int:
    if isinstance(value, bool):
        raise ValueError("max_shots must be a positive integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("max_shots must be a positive integer") from error
    if parsed <= 0 or str(value).strip() != str(parsed):
        raise ValueError("max_shots must be a positive integer")
    return parsed


def parse_editing_intent(task: str, preferences: dict, output: OutputTarget) -> EditingIntent:
    normalized_task = task.casefold()
    scene_order = ("pov", *(name for name in SCENE_TERMS if name != "pov"))
    scene = next(
        (name for name in scene_order if re.search(SCENE_TERMS[name], normalized_task)),
        None,
    )
    if scene == "sports" and re.search(r"\b(?:ski(?:ing)?|snowboard(?:ing)?)\b|滑雪", normalized_task):
        scene = "ski"
    elif scene == "family" and re.search(r"\blife\b|生活", normalized_task):
        scene = "life"
    requested_events = [
        event
        for event, pattern in EVENT_TERMS
        if re.search(pattern, normalized_task)
    ]
    style = "cinematic" if "cinematic" in normalized_task or "电影感" in normalized_task else None
    preference_style = preferences.get("style") or preferences.get("camera_style")
    requested_action = preferences.get("camera_action")
    if requested_action is None:
        requested_action = next(
            (
                action for action in CAMERA_ACTIONS
                if re.search(rf"(?<![a-z]){action.casefold()}(?![a-z])", normalized_task)
            ),
            preferences.get("learned_camera_action"),
        )
    camera_action = next(
        (action for action in CAMERA_ACTIONS if action.casefold() == str(requested_action).casefold()),
        None,
    )
    if requested_action is not None and camera_action is None:
        raise ValueError("camera_action must be " + ", ".join(CAMERA_ACTIONS))
    target_duration_ns = (
        output.target_duration_seconds * 1_000_000_000
        if output.target_duration_seconds is not None
        else None
    )
    selection_goal: Literal["coverage", "curated", "balanced"] = "balanced"
    edit_goal: EditGoal = "balanced"
    if re.search(r"所有精彩|全部高光|\ball (?:highlights|events)\b", normalized_task):
        selection_goal = "coverage"
        edit_goal = "coverage"
    elif re.search(r"短视频|抖音|小红书|reels?|shorts?|tiktok|hook", normalized_task):
        selection_goal = "curated"
        edit_goal = "social_short"
    elif re.search(r"最好|最精彩|\b(?:best|top) highlights\b", normalized_task):
        selection_goal = "curated"
        edit_goal = "curated"
    elif re.search(r"旅行记录|旅拍记录|\btravel (?:log|vlog|diary)\b", normalized_task):
        edit_goal = "travel_log"
    elif re.search(r"运动集锦|滑雪集锦|极限集锦|\bsports? reel\b", normalized_task):
        selection_goal = "curated"
        edit_goal = "sports_reel"
    elif re.search(r"家庭回忆|亲子回忆|成长记录|\bfamily memor(?:y|ies)\b", normalized_task):
        edit_goal = "family_memory"
    elif re.search(r"第一视角(?:视频|体验|连续)|\bpov (?:video|immersion|experience)\b", normalized_task):
        edit_goal = "pov_immersion"
    pref_goal = preferences.get("edit_goal")
    if pref_goal is not None:
        edit_goal = pref_goal
        if edit_goal == "coverage":
            selection_goal = "coverage"
        elif edit_goal in ("curated", "social_short", "sports_reel"):
            selection_goal = "curated"
    interaction_mode = preferences.get("interaction_mode") or (
        "discovery" if selection_goal == "coverage" else "auto"
    )
    return EditingIntent(
        scene=preferences.get("scene", scene),
        requested_events=requested_events,
        unverified_event_requests=list(requested_events),
        style=preference_style or style,
        pace=preferences.get("pace"),
        camera_action=camera_action or "Follow",
        camera_action_pinned=requested_action is not None,
        max_shots=_max_shots(preferences["max_shots"]) if "max_shots" in preferences else 3,
        max_shots_pinned="max_shots" in preferences,
        selection_goal=selection_goal,
        edit_goal=edit_goal,
        interaction_mode=interaction_mode,
        aspect_ratio=output.aspect_ratio,
        target_duration_ns=target_duration_ns,
    )
