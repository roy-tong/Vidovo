from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from agent360.editorial import CAMERA_ACTIONS, SCENE_TERMS, CameraAction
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
        for event, pattern in (
            ("jump", r"\bjump(?:s|ing)?\b|跳跃|腾空"),
            ("turn", r"\bturn(?:s|ing)?\b|转弯|过弯"),
            ("interaction", r"\binteraction(?:s)?\b|互动"),
            ("scenery_reveal", r"\bscenery reveal\b|景观揭示|风景揭示"),
            ("reaction", r"\breaction(?:s)?\b|人物反应"),
        )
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
    selection_goal = "balanced"
    if re.search(r"所有精彩|全部高光|\ball (?:highlights|events)\b", normalized_task):
        selection_goal = "coverage"
    elif re.search(r"最好|最精彩|\b(?:best|top) highlights\b", normalized_task):
        selection_goal = "curated"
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
        aspect_ratio=output.aspect_ratio,
        target_duration_ns=target_duration_ns,
    )
