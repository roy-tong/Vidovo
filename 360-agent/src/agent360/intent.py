from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from agent360.jobs import OutputTarget


class EditingIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene: Optional[str] = None
    requested_events: list[str] = Field(default_factory=list)
    unverified_event_requests: list[str] = Field(default_factory=list)
    style: Optional[str] = None
    pace: Optional[str] = None
    camera_action: Literal["Static", "Follow", "Reveal"] = "Follow"
    max_shots: int = Field(default=3, gt=0)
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
    scene = next(
        (
            scene
            for scene, terms in (
                ("ski", ("ski", "snowboard", "滑雪")),
                ("travel", ("travel", "旅拍")),
                ("life", ("life", "生活")),
            )
            if any(term in normalized_task for term in terms)
        ),
        None,
    )
    requested_events = [
        event
        for event, terms in (
            ("jump", ("jump", "跳跃")),
            ("turn", ("turn", "转弯")),
            ("interaction", ("interaction", "互动")),
        )
        if any(term in normalized_task for term in terms)
    ]
    style = "cinematic" if "cinematic" in normalized_task or "电影感" in normalized_task else None
    preference_style = preferences.get("style") or preferences.get("camera_style")
    camera_action = next(
        (
            action
            for action in ("Static", "Follow", "Reveal")
            if re.search(rf"\b{action.casefold()}\b", normalized_task)
        ),
        preferences.get("learned_camera_action", "Follow"),
    )
    if "camera_action" in preferences:
        requested_action = str(preferences["camera_action"]).casefold()
        camera_action = next(
            (action for action in ("Static", "Follow", "Reveal") if action.casefold() == requested_action),
            None,
        )
        if camera_action is None:
            raise ValueError("camera_action must be Static, Follow, or Reveal")
    target_duration_ns = (
        output.target_duration_seconds * 1_000_000_000
        if output.target_duration_seconds is not None
        else None
    )
    return EditingIntent(
        scene=preferences.get("scene", scene),
        requested_events=requested_events,
        unverified_event_requests=list(requested_events),
        style=preference_style or style,
        pace=preferences.get("pace"),
        camera_action=camera_action,
        max_shots=_max_shots(preferences["max_shots"]) if "max_shots" in preferences else 3,
        aspect_ratio=output.aspect_ratio,
        target_duration_ns=target_duration_ns,
    )
