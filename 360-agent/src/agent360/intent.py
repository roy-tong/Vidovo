from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from agent360.editorial import (
    CAMERA_ACTION_TERMS,
    CAMERA_ACTIONS,
    EVENT_TERMS,
    SCENE_TERMS,
    CameraAction,
    EditGoal,
)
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
    camera_action_exclusions: list[CameraAction] = Field(default_factory=list)
    max_shots: int = Field(default=3, gt=0)
    max_shots_pinned: bool = False
    selection_goal: Literal["coverage", "curated", "balanced"] = "balanced"
    edit_goal: EditGoal = "balanced"
    interaction_mode: Literal["auto", "discovery", "pro"] = "auto"
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    target_duration_ns: Optional[int] = Field(default=None, gt=0)
    subject_focus: Optional[str] = None
    viewpoint_preference: Optional[str] = None
    framing_constraints: list[str] = Field(default_factory=list)
    motion_guidance: Optional[str] = None


_CHINESE_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_NEGATION_TAIL = re.compile(
    r"(?:不要|不想|不用|别|勿|禁止|避免|并不是|不是|并非|不|"
    r"do\s+not|don't|doesn't|didn't|not|no|without|avoid)\s*$"
)
_PORTRAIT_TERMS = re.compile(
    r"竖屏|竖版|纵向|垂直|9\s*[:：]\s*16|(?<![a-z])vertical(?![a-z])|(?<![a-z])portrait(?![a-z])"
)
_LANDSCAPE_TERMS = re.compile(
    r"横屏|横版|横向|16\s*[:：]\s*9|(?<![a-z])horizontal(?![a-z])|(?<![a-z])landscape(?![a-z])"
)


def _chinese_number(value: str) -> Optional[int]:
    if not value:
        return None
    if value in _CHINESE_DIGITS:
        return _CHINESE_DIGITS[value]
    if "十" in value:
        tens, _, ones = value.partition("十")
        tens_value = _CHINESE_DIGITS.get(tens, 1) if tens else 1
        ones_value = _CHINESE_DIGITS.get(ones, 0) if ones else 0
        return tens_value * 10 + ones_value
    return None


def _parse_duration_ns(task: str) -> Optional[int]:
    matches: list[tuple[int, float]] = []
    for pattern, multiplier in (
        (re.compile(r"(\d+(?:\.\d+)?)\s*(?:秒钟|秒|(?<![a-z])s(?![a-z])|sec(?:ond)?s?)"), 1.0),
        (re.compile(r"(\d+(?:\.\d+)?)\s*(?:分钟|(?<![a-z])min(?:ute)?s?)"), 60.0),
        (re.compile(r"([零一二两三四五六七八九十]+)\s*(?:秒钟|秒)"), 1.0),
        (re.compile(r"([零一二两三四五六七八九十]+)\s*(?:分钟|分)"), 60.0),
    ):
        for match in pattern.finditer(task):
            raw = match.group(1)
            if re.fullmatch(r"\d+(?:\.\d+)?", raw):
                number = float(raw)
            else:
                number = _chinese_number(raw)
            if number is None:
                continue
            if number > 0:
                matches.append((match.start(), number * multiplier))
    if re.search(r"半分钟", task):
        matches.append((task.index("半分钟"), 30.0))
    if re.search(r"半秒", task):
        matches.append((task.index("半秒"), 0.5))
    half_minute = re.search(r"([零一二两三四五六七八九十]+)\s*分半", task)
    if half_minute:
        whole = _chinese_number(half_minute.group(1))
        if whole is not None:
            matches.append((half_minute.start(), whole * 60.0 + 30.0))
    if not matches:
        return None
    _, seconds = min(matches, key=lambda item: (item[0], -item[1]))
    return max(1, round(seconds * 1_000_000_000))


def parse_task_duration_ns(task: str) -> Optional[int]:
    return _parse_duration_ns(task.casefold())


def _parse_aspect_ratio(task: str) -> Optional[Literal["16:9", "9:16"]]:
    if _PORTRAIT_TERMS.search(task):
        return "9:16"
    if _LANDSCAPE_TERMS.search(task):
        return "16:9"
    return None


def _camera_action_mentions(task: str) -> tuple[list[tuple[int, CameraAction]], list[CameraAction]]:
    positives: list[tuple[int, CameraAction]] = []
    negatives: set[CameraAction] = set()
    for action in CAMERA_ACTIONS:
        for pattern in CAMERA_ACTION_TERMS[action]:
            for match in re.finditer(pattern, task):
                prefix = task[max(0, match.start() - 12):match.start()]
                if _NEGATION_TAIL.search(prefix.rstrip(" \t,，.。;；:：!！?？")):
                    negatives.add(action)  # type: ignore[arg-type]
                else:
                    positives.append((match.start(), action))  # type: ignore[arg-type]
    positives.sort(key=lambda item: item[0])
    return positives, [action for action in CAMERA_ACTIONS if action in negatives]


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
    elif scene == "sports" and re.search(
        r"\b(?:cycling|motorcycle|motorbike|moto|biker|rider|riding|bike|bicycle|ride)\b|骑行|骑手|车手|摩托|机车|摩旅|单车|自行车",
        normalized_task,
    ):
        scene = "cycling"
    elif scene == "family" and re.search(r"\blife\b|生活", normalized_task):
        scene = "life"
    requested_events = [
        event
        for event, pattern in EVENT_TERMS
        if re.search(pattern, normalized_task)
    ]

    # Structured cinematography task decomposition: subject, viewpoint, framing, motion constraints.
    subject_focus = preferences.get("subject_focus")
    if subject_focus is None:
        if re.search(
            r"只看前方道路|前方道路|看前方|道路视角|路面|第一人称道路|前方公路|\b(?:road\s+ahead|forward\s+road|only\s+road|road\s+pov|first[- ]person\s+road)\b",
            normalized_task,
        ):
            subject_focus = "road_ahead"
        elif re.search(r"环境|风景|景色|山景|景观|海岸线|山谷|第三人称环境|\b(?:environment|scenery|landscape)\b", normalized_task):
            subject_focus = "environment"
        elif re.search(r"骑手|车手|摩托|机车|骑行|\b(?:rider|biker|cyclist|motorcycle|bike|ride)\b", normalized_task):
            subject_focus = "rider"
        elif re.search(r"滑雪者|滑手|\b(?:skier|snowboarder)\b", normalized_task):
            subject_focus = "skier"

    viewpoint_preference = preferences.get("viewpoint_preference")
    if viewpoint_preference is None:
        if subject_focus == "road_ahead":
            viewpoint_preference = "road_pov"
        elif re.search(r"拉远|揭示|\b(?:pull[- ]?back|reveal)\b", normalized_task):
            viewpoint_preference = "dynamic_reveal"
        elif subject_focus == "environment" or re.search(r"第三人称|\bthird[- ]person\b", normalized_task):
            viewpoint_preference = "third_person_env"
        elif subject_focus in ("rider", "skier") or re.search(r"跟拍|跟随|\bfollow\b", normalized_task):
            viewpoint_preference = "rider_follow"

    framing_constraints: list[str] = list(preferences.get("framing_constraints") or [])
    if subject_focus == "rider":
        if "keep_rider_helmet_and_vehicle" not in framing_constraints:
            framing_constraints.append("keep_rider_helmet_and_vehicle")
        if "avoid_dashboard_occlusion" not in framing_constraints:
            framing_constraints.append("avoid_dashboard_occlusion")
    if subject_focus == "road_ahead" and "forward_horizon_clear" not in framing_constraints:
        framing_constraints.append("forward_horizon_clear")
    if re.search(r"避免遮挡|仪表盘|\b(?:avoid\s+occlusion|dashboard)\b", normalized_task):
        if "avoid_dashboard_occlusion" not in framing_constraints:
            framing_constraints.append("avoid_dashboard_occlusion")
    if re.search(r"避免.*旋转|不要旋转|稳定|\b(?:no\s+spin|avoid\s+rotation|stable)\b", normalized_task):
        if "avoid_meaningless_rotation" not in framing_constraints:
            framing_constraints.append("avoid_meaningless_rotation")
    if "keep_subject_in_frame" not in framing_constraints and subject_focus in ("rider", "skier"):
        framing_constraints.append("keep_subject_in_frame")

    motion_guidance = preferences.get("motion_guidance")
    if motion_guidance is None:
        if subject_focus == "road_ahead":
            motion_guidance = "locked_forward_horizon"
        elif viewpoint_preference == "dynamic_reveal":
            motion_guidance = "smooth_pullback_reveal"
        elif viewpoint_preference == "rider_follow":
            motion_guidance = "stable_follow_avoid_spin"
    style = "cinematic" if "cinematic" in normalized_task or "电影感" in normalized_task else None
    preference_style = preferences.get("style") or preferences.get("camera_style")
    requested_action = preferences.get("camera_action") or preferences.get("learned_camera_action")
    camera_action_exclusions: list[CameraAction] = []
    if requested_action is not None:
        camera_action = next(
            (action for action in CAMERA_ACTIONS if action.casefold() == str(requested_action).casefold()),
            None,
        )
        if camera_action is None:
            raise ValueError("camera_action must be " + ", ".join(CAMERA_ACTIONS))
        camera_action_pinned = True
    else:
        positives, negatives = _camera_action_mentions(normalized_task)
        if positives:
            camera_action = positives[0][1]
            camera_action_pinned = True
        else:
            camera_action = next(
                (action for action in CAMERA_ACTIONS if action not in negatives),
                "Static",
            )
            camera_action_pinned = False
        camera_action_exclusions = negatives
    target_duration_ns = (
        output.target_duration_seconds * 1_000_000_000
        if output.target_duration_seconds is not None
        else _parse_duration_ns(normalized_task)
    )
    if target_duration_ns is None and preferences.get("default_target_duration_seconds") is not None:
        try:
            default_seconds = int(preferences["default_target_duration_seconds"])
        except (TypeError, ValueError) as error:
            raise ValueError("default_target_duration_seconds must be a positive integer") from error
        if default_seconds <= 0:
            raise ValueError("default_target_duration_seconds must be a positive integer")
        target_duration_ns = default_seconds * 1_000_000_000
    if output.aspect_ratio in ("16:9", "9:16"):
        aspect_ratio = output.aspect_ratio
    else:
        preferred_aspect = preferences.get("aspect_ratio")
        if preferred_aspect is not None and preferred_aspect not in ("16:9", "9:16"):
            raise ValueError("aspect_ratio must be 16:9 or 9:16")
        aspect_ratio = (
            preferred_aspect
            or _parse_aspect_ratio(normalized_task)
            or "16:9"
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
        camera_action=camera_action,
        camera_action_pinned=camera_action_pinned,
        camera_action_exclusions=camera_action_exclusions,
        max_shots=_max_shots(preferences["max_shots"]) if "max_shots" in preferences else 3,
        max_shots_pinned="max_shots" in preferences,
        selection_goal=selection_goal,
        edit_goal=edit_goal,
        interaction_mode=interaction_mode,
        aspect_ratio=aspect_ratio,
        target_duration_ns=target_duration_ns,
        subject_focus=subject_focus,
        viewpoint_preference=viewpoint_preference,
        framing_constraints=framing_constraints,
        motion_guidance=motion_guidance,
    )
