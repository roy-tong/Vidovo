"""Panoramic highlight taxonomy: seven content categories, scene profiles, angles and timing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

HighlightCategory = Literal[
    "action",
    "scenery",
    "emotion",
    "interaction",
    "discovery",
    "surprise",
    "achievement",
]
SceneProfile = Literal[
    "ski",
    "cycling",
    "surfing",
    "diving",
    "travel",
    "family",
    "group",
    "animal",
    "event",
]
CameraMove = Literal["static_lock", "follow_tracking", "reveal", "lead", "zoom"]
AngleClass = Literal["front", "front_side", "side", "rear_side", "rear", "top", "bottom"]
EventPhase = Literal["prelude", "build_up", "peak", "reaction", "resolution"]
ShotScale = Literal["extreme_wide", "wide", "medium_wide", "medium", "close_up", "detail"]
EditGoal = Literal[
    "balanced",
    "coverage",
    "curated",
    "travel_log",
    "sports_reel",
    "family_memory",
    "social_short",
    "pov_immersion",
    "highlight_reel",
    "event_record",
    "cinematic",
]

HIGHLIGHT_CATEGORIES: tuple[HighlightCategory, ...] = (
    "action",
    "scenery",
    "emotion",
    "interaction",
    "discovery",
    "surprise",
    "achievement",
)
SCENE_PROFILES: tuple[SceneProfile, ...] = (
    "ski",
    "cycling",
    "surfing",
    "diving",
    "travel",
    "family",
    "group",
    "animal",
    "event",
)
CAMERA_MOVES: tuple[CameraMove, ...] = (
    "static_lock",
    "follow_tracking",
    "reveal",
    "lead",
    "zoom",
)
EVENT_PHASES: tuple[EventPhase, ...] = (
    "prelude",
    "build_up",
    "peak",
    "reaction",
    "resolution",
)
EDIT_GOALS: tuple[EditGoal, ...] = (
    "balanced",
    "coverage",
    "curated",
    "travel_log",
    "sports_reel",
    "family_memory",
    "social_short",
    "pov_immersion",
    "highlight_reel",
    "event_record",
    "cinematic",
)


@dataclass(frozen=True)
class CategorySpec:
    category: HighlightCategory
    label_zh: str
    description: str
    event_types: tuple[str, ...]
    duration_range_s: tuple[float, float]
    fov_range_deg: tuple[float, float]
    preferred_angles: tuple[AngleClass, ...]
    preferred_moves: tuple[CameraMove, ...]
    default_scale: ShotScale
    value_weight: float


CATEGORY_SPECS: dict[HighlightCategory, CategorySpec] = {
    "action": CategorySpec(
        category="action",
        label_zh="动作型高光",
        description="起跳、腾空、落地、转体、急转弯、加速和完成高难度动作。",
        event_types=("jump", "turn", "landing", "overtake", "finish", "obstacle"),
        duration_range_s=(4.0, 7.0),
        fov_range_deg=(70.0, 95.0),
        preferred_angles=("front_side", "side", "rear_side"),
        preferred_moves=("lead", "follow_tracking", "static_lock"),
        default_scale="medium_wide",
        value_weight=1.15,
    ),
    "scenery": CategorySpec(
        category="scenery",
        label_zh="风景型高光",
        description="壮观山川、海岸线、瀑布、城市天际线和遮挡后的空间揭示。",
        event_types=("scenery_reveal", "arrival", "landscape", "local_detail"),
        duration_range_s=(5.0, 9.0),
        fov_range_deg=(85.0, 120.0),
        preferred_angles=("front", "side", "top"),
        preferred_moves=("reveal", "static_lock", "zoom"),
        default_scale="extreme_wide",
        value_weight=1.0,
    ),
    "emotion": CategorySpec(
        category="emotion",
        label_zh="情绪型高光",
        description="大笑、惊喜、激动、拥抱和重要时刻的表情变化。",
        event_types=("reaction", "embrace", "celebration", "applause"),
        duration_range_s=(2.5, 4.5),
        fov_range_deg=(40.0, 75.0),
        preferred_angles=("front", "front_side"),
        preferred_moves=("static_lock", "follow_tracking"),
        default_scale="close_up",
        value_weight=1.05,
    ),
    "interaction": CategorySpec(
        category="interaction",
        label_zh="互动型高光",
        description="多人协作、击掌、游戏、比赛以及人与动物或环境的互动。",
        event_types=("interaction", "group_reaction", "play", "first_time"),
        duration_range_s=(4.0, 8.0),
        fov_range_deg=(55.0, 95.0),
        preferred_angles=("front", "front_side", "side"),
        preferred_moves=("static_lock", "follow_tracking"),
        default_scale="medium_wide",
        value_weight=1.1,
    ),
    "discovery": CategorySpec(
        category="discovery",
        label_zh="探索型高光",
        description="进入洞穴、穿越峡谷、潜入水下、发现隐藏景观或从遮挡进入开阔空间。",
        event_types=("exploration", "terrain_change", "scenery_reveal", "arrival"),
        duration_range_s=(6.0, 12.0),
        fov_range_deg=(85.0, 120.0),
        preferred_angles=("front", "side", "top"),
        preferred_moves=("reveal", "follow_tracking", "zoom"),
        default_scale="wide",
        value_weight=1.0,
    ),
    "surprise": CategorySpec(
        category="surprise",
        label_zh="意外型高光",
        description="突发事件、意外反应、有趣巧合、幽默瞬间或突然出现的对象。",
        event_types=("unexpected_action", "entrance", "reaction", "obstacle"),
        duration_range_s=(2.5, 5.0),
        fov_range_deg=(55.0, 95.0),
        preferred_angles=("front", "front_side", "side"),
        preferred_moves=("static_lock", "follow_tracking", "zoom"),
        default_scale="medium_wide",
        value_weight=1.1,
    ),
    "achievement": CategorySpec(
        category="achievement",
        label_zh="成就型高光",
        description="完成挑战、抵达目的地、比赛获胜、登顶或完成一次运动。",
        event_types=("finish", "arrival", "celebration", "first_time"),
        duration_range_s=(4.0, 8.0),
        fov_range_deg=(55.0, 95.0),
        preferred_angles=("front", "front_side", "side"),
        preferred_moves=("static_lock", "follow_tracking", "reveal"),
        default_scale="medium_wide",
        value_weight=1.1,
    ),
}


@dataclass(frozen=True)
class SceneProfileSpec:
    scene: SceneProfile
    label_zh: str
    categories: tuple[HighlightCategory, ...]
    preferred_angles: tuple[AngleClass, ...]
    preferred_moves: tuple[CameraMove, ...]
    duration_range_s: tuple[float, float]
    notes: str


SCENE_PROFILE_SPECS: dict[SceneProfile, SceneProfileSpec] = {
    "ski": SceneProfileSpec(
        scene="ski",
        label_zh="滑雪",
        categories=("action", "achievement", "emotion"),
        preferred_angles=("front_side", "side", "rear_side"),
        preferred_moves=("lead", "follow_tracking", "static_lock"),
        duration_range_s=(4.0, 8.0),
        notes="优先完整呈现起跳、腾空、姿态和落地；高潮时减少摄影机运动。",
    ),
    "cycling": SceneProfileSpec(
        scene="cycling",
        label_zh="骑行",
        categories=("action", "achievement"),
        preferred_angles=("front_side", "side", "rear"),
        preferred_moves=("lead", "follow_tracking", "static_lock"),
        duration_range_s=(5.0, 9.0),
        notes="兼顾速度、压弯角度、路线和地形；不要机械居中而丢失前方空间。",
    ),
    "surfing": SceneProfileSpec(
        scene="surfing",
        label_zh="冲浪",
        categories=("action", "emotion", "achievement"),
        preferred_angles=("front_side", "side"),
        preferred_moves=("follow_tracking", "static_lock"),
        duration_range_s=(4.0, 9.0),
        notes="保留起乘、转弯、穿越浪壁和落水结果；局部锁定优先于持续旋转。",
    ),
    "diving": SceneProfileSpec(
        scene="diving",
        label_zh="潜水",
        categories=("discovery", "action", "interaction"),
        preferred_angles=("front_side", "side", "top"),
        preferred_moves=("follow_tracking", "reveal"),
        duration_range_s=(5.0, 10.0),
        notes="以身体方向、光线和环境尺度为参照；避免频繁旋转破坏空间感。",
    ),
    "travel": SceneProfileSpec(
        scene="travel",
        label_zh="旅行",
        categories=("scenery", "discovery", "emotion"),
        preferred_angles=("front", "side", "top"),
        preferred_moves=("reveal", "static_lock", "zoom"),
        duration_range_s=(5.0, 10.0),
        notes="从遮挡到开阔、从局部到整体；一个镜头内保留前中后景层次。",
    ),
    "family": SceneProfileSpec(
        scene="family",
        label_zh="家庭",
        categories=("emotion", "interaction", "achievement"),
        preferred_angles=("front", "front_side"),
        preferred_moves=("static_lock", "follow_tracking"),
        duration_range_s=(4.0, 8.0),
        notes="保留互动前因、双方表情和反应结果；通常适合稳定观察。",
    ),
    "group": SceneProfileSpec(
        scene="group",
        label_zh="多人活动",
        categories=("interaction", "emotion", "achievement"),
        preferred_angles=("front", "side"),
        preferred_moves=("static_lock", "follow_tracking"),
        duration_range_s=(6.0, 12.0),
        notes="建立主体关系组；双人夹角过大时拆主镜头与 Reaction Shot。",
    ),
    "event": SceneProfileSpec(
        scene="event",
        label_zh="事件记录",
        categories=("interaction", "emotion", "achievement", "action"),
        preferred_angles=("front", "front_side", "side"),
        preferred_moves=("static_lock", "follow_tracking"),
        duration_range_s=(5.0, 12.0),
        notes="保留事件前因、关键反应和结果；比赛/演出/家庭活动优先稳定观察，不为统一时长切断事件。",
    ),
    "animal": SceneProfileSpec(
        scene="animal",
        label_zh="动物",
        categories=("action", "discovery", "surprise"),
        preferred_angles=("front_side", "side", "rear"),
        preferred_moves=("lead", "follow_tracking", "static_lock"),
        duration_range_s=(4.0, 10.0),
        notes="预测性跟随；保留出现、靠近、捕食或互动的完整动作。",
    ),
}


# Relative observation angle bands in degrees. The angle is measured between
# the subject-to-camera offset and the subject motion direction.
ANGLE_BANDS: tuple[tuple[float, float, AngleClass], ...] = (
    (0.0, 30.0, "front"),
    (30.0, 60.0, "front_side"),
    (60.0, 110.0, "side"),
    (110.0, 150.0, "rear_side"),
    (150.0, 180.0, "rear"),
)
TOP_PITCH_THRESHOLD_DEG = 45.0
BOTTOM_PITCH_THRESHOLD_DEG = -45.0


@dataclass(frozen=True)
class FovPreset:
    name: str
    hfov_range_deg: tuple[float, float]
    purpose: str


FOV_PRESETS: dict[str, FovPreset] = {
    "environment": FovPreset("environment", (100.0, 120.0), "呈现环境与空间"),
    "wide": FovPreset("wide", (85.0, 105.0), "主体与环境并重"),
    "dynamic_follow": FovPreset("dynamic_follow", (70.0, 95.0), "跟随运动主体"),
    "natural": FovPreset("natural", (55.0, 75.0), "接近常规观看感受"),
    "medium_close": FovPreset("medium_close", (40.0, 60.0), "突出人物和动作"),
    "close_up": FovPreset("close_up", (25.0, 45.0), "表情、局部动作和细节"),
}

CATEGORY_FOV_PRESET: dict[HighlightCategory, str] = {
    "action": "dynamic_follow",
    "scenery": "environment",
    "emotion": "close_up",
    "interaction": "natural",
    "discovery": "wide",
    "surprise": "dynamic_follow",
    "achievement": "natural",
}

SHOT_SCALE_FOV_DEG: dict[ShotScale, tuple[float, float]] = {
    "extreme_wide": (100.0, 120.0),
    "wide": (85.0, 105.0),
    "medium_wide": (70.0, 95.0),
    "medium": (55.0, 75.0),
    "close_up": (40.0, 60.0),
    "detail": (25.0, 45.0),
}


@dataclass(frozen=True)
class MotionLimits:
    max_speed_deg_s: float = 45.0
    peak_speed_deg_s: float = 15.0
    max_acceleration_deg_s2: float = 90.0
    max_jerk_deg_s3: float = 300.0
    max_fov_speed_deg_s: float = 20.0
    horizon_tolerance_deg: float = 3.0
    min_subject_visibility: float = 0.90
    min_sampling_ratio: float = 1.0
    min_spherical_safety: float = 0.50


DEFAULT_MOTION_LIMITS = MotionLimits()

# Four-stage temporal structure. Peak is the visual attention apex; the
# remaining time is split between pre-roll, build-up and follow-through.
PHASE_RATIOS: dict[HighlightCategory, dict[EventPhase, float]] = {
    "action": {"prelude": 0.20, "build_up": 0.30, "peak": 0.15, "reaction": 0.10, "resolution": 0.25},
    "scenery": {"prelude": 0.15, "build_up": 0.25, "peak": 0.15, "reaction": 0.15, "resolution": 0.30},
    "emotion": {"prelude": 0.25, "build_up": 0.25, "peak": 0.15, "reaction": 0.15, "resolution": 0.20},
    "interaction": {"prelude": 0.20, "build_up": 0.30, "peak": 0.15, "reaction": 0.15, "resolution": 0.20},
    "discovery": {"prelude": 0.15, "build_up": 0.30, "peak": 0.15, "reaction": 0.15, "resolution": 0.25},
    "surprise": {"prelude": 0.15, "build_up": 0.25, "peak": 0.20, "reaction": 0.20, "resolution": 0.20},
    "achievement": {"prelude": 0.20, "build_up": 0.30, "peak": 0.15, "reaction": 0.15, "resolution": 0.20},
}

# Duration of the true peak relative to the full highlight. Used to avoid
# stretching a 0.5s apex into a 10s shot without context.
PEAK_SHARE: dict[HighlightCategory, float] = {
    "action": 0.12,
    "scenery": 0.15,
    "emotion": 0.20,
    "interaction": 0.15,
    "discovery": 0.15,
    "surprise": 0.25,
    "achievement": 0.15,
}

MIN_PHASE_NS = 120_000_000

# Category multipliers applied to the seven event-value dimensions.
CATEGORY_VALUE_MULTIPLIERS: dict[HighlightCategory, dict[str, float]] = {
    "action": {"action_emotion_intensity": 1.30, "rarity_novelty": 1.10},
    "scenery": {"subject_environment": 1.30, "rarity_novelty": 1.15},
    "emotion": {"action_emotion_intensity": 1.25, "narrative_completeness": 1.10},
    "interaction": {"subject_environment": 1.20, "narrative_completeness": 1.15},
    "discovery": {"rarity_novelty": 1.30, "subject_environment": 1.20},
    "surprise": {"rarity_novelty": 1.40, "action_emotion_intensity": 1.15},
    "achievement": {"event_importance": 1.25, "narrative_completeness": 1.20},
}

EDIT_GOAL_MULTIPLIERS: dict[EditGoal, dict[str, float]] = {
    "balanced": {},
    "coverage": {"goal_relevance": 1.20},
    "curated": {"rarity_novelty": 1.30, "event_importance": 1.15},
    "travel_log": {"subject_environment": 1.30, "narrative_completeness": 1.20},
    "sports_reel": {"action_emotion_intensity": 1.40, "rarity_novelty": 1.15},
    "family_memory": {"action_emotion_intensity": 1.25, "narrative_completeness": 1.20},
    "social_short": {"rarity_novelty": 1.35, "action_emotion_intensity": 1.20},
    "pov_immersion": {"subject_environment": 1.25, "narrative_completeness": 1.15},
    "highlight_reel": {"action_emotion_intensity": 1.30, "rarity_novelty": 1.20},
    "event_record": {"narrative_completeness": 1.30, "goal_relevance": 1.10},
    "cinematic": {"subject_environment": 1.30, "narrative_completeness": 1.20},
}

EDIT_GOAL_DURATION_MULTIPLIERS: dict[EditGoal, float] = {
    "highlight_reel": 0.90,
    "event_record": 1.20,
    "cinematic": 1.35,
}


def canonical_scene(value: Optional[str]) -> SceneProfile:
    if value in SCENE_PROFILE_SPECS:
        return value  # type: ignore[return-value]
    aliases = {
        "sports": "ski",
        "skiing": "ski",
        "bike": "cycling",
        "bicycle": "cycling",
        "motorcycle": "cycling",
        "motorbike": "cycling",
        "moto": "cycling",
        "riding": "cycling",
        "rider": "cycling",
        "biker": "cycling",
        "surf": "surfing",
        "dive": "diving",
        "landscape": "travel",
        "pets": "animal",
        "social": "group",
        "match": "event",
        "competition": "event",
        "dance": "event",
        "performance": "event",
        "concert": "event",
        "ceremony": "event",
        "wedding": "event",
        "family_gathering": "event",
    }
    return aliases.get(str(value).casefold(), "travel") if value else "travel"


def angle_class_for(relative_angle_deg: float, pitch_deg: float = 0.0) -> AngleClass:
    if pitch_deg >= TOP_PITCH_THRESHOLD_DEG:
        return "top"
    if pitch_deg <= BOTTOM_PITCH_THRESHOLD_DEG:
        return "bottom"
    angle = abs(float(relative_angle_deg)) % 360.0
    if angle > 180.0:
        angle = 360.0 - angle
    for low, high, name in ANGLE_BANDS:
        if low <= angle <= high:
            return name
    return "rear"


def category_for_event_type(event_type: str) -> HighlightCategory:
    normalized = str(event_type).casefold()
    primary = {
        "jump": "action",
        "turn": "action",
        "landing": "action",
        "overtake": "action",
        "obstacle": "action",
        "scenery_reveal": "scenery",
        "landscape": "scenery",
        "local_detail": "scenery",
        "reaction": "emotion",
        "embrace": "emotion",
        "applause": "emotion",
        "interaction": "interaction",
        "group_reaction": "interaction",
        "play": "interaction",
        "exploration": "discovery",
        "terrain_change": "discovery",
        "unexpected_action": "surprise",
        "entrance": "surprise",
        "finish": "achievement",
        "arrival": "achievement",
        "celebration": "achievement",
        "first_time": "achievement",
        "match": "achievement",
        "competition": "achievement",
        "performance": "interaction",
        "dance": "interaction",
        "ceremony": "interaction",
        "wedding": "interaction",
        "family_gathering": "interaction",
    }
    if normalized in primary:
        return primary[normalized]  # type: ignore[return-value]
    for category, spec in CATEGORY_SPECS.items():
        if normalized in spec.event_types:
            return category
    if any(term in normalized for term in ("jump", "turn", "land", "ride", "ski")):
        return "action"
    if any(term in normalized for term in ("reveal", "landscape", "scenery")):
        return "scenery"
    if any(term in normalized for term in ("smile", "cry", "laugh", "hug", "embrace")):
        return "emotion"
    if any(term in normalized for term in ("interact", "group", "play")):
        return "interaction"
    if any(term in normalized for term in ("discover", "explore", "cave", "underwater")):
        return "discovery"
    if any(term in normalized for term in ("unexpected", "surprise", "entrance")):
        return "surprise"
    if any(term in normalized for term in ("finish", "arrival", "win", "achieve")):
        return "achievement"
    return "action"


def duration_range_ns(
    category: HighlightCategory,
    scene: Optional[SceneProfile] = None,
) -> tuple[int, int]:
    low, high = CATEGORY_SPECS[category].duration_range_s
    if scene is not None:
        scene_low, scene_high = SCENE_PROFILE_SPECS[canonical_scene(scene)].duration_range_s
        low = max(low, scene_low)
        high = min(high, scene_high)
        if high < low:
            low, high = scene_low, scene_high
    return round(low * 1_000_000_000), round(high * 1_000_000_000)


def recommended_duration_ns(
    category: HighlightCategory,
    *,
    peak_duration_ns: Optional[int] = None,
    scene: Optional[SceneProfile] = None,
) -> int:
    low, high = duration_range_ns(category, scene)
    target = (low + high) // 2
    if peak_duration_ns:
        minimum_for_peak = round(peak_duration_ns / max(0.08, PEAK_SHARE[category]))
        target = min(high, max(low, max(target, minimum_for_peak)))
    return int(target)


def fov_range_deg(category: HighlightCategory, scene: Optional[SceneProfile] = None) -> tuple[float, float]:
    low, high = CATEGORY_SPECS[category].fov_range_deg
    if scene is not None:
        preset = CATEGORY_FOV_PRESET[category]
        scene_preferred = SCENE_PROFILE_SPECS[canonical_scene(scene)].preferred_moves
        if "reveal" in scene_preferred and preset in ("environment", "wide"):
            low, high = FOV_PRESETS["environment"].hfov_range_deg
    return low, high


def phase_ratios(category: HighlightCategory) -> dict[EventPhase, float]:
    ratios = dict(PHASE_RATIOS[category])
    total = sum(ratios.values())
    return {phase: value / total for phase, value in ratios.items()}


def category_value_multipliers(category: HighlightCategory) -> dict[str, float]:
    return dict(CATEGORY_VALUE_MULTIPLIERS.get(category, {}))


def edit_goal_multipliers(edit_goal: EditGoal) -> dict[str, float]:
    return dict(EDIT_GOAL_MULTIPLIERS.get(edit_goal, {}))


def edit_goal_duration_multiplier(edit_goal: str) -> float:
    return float(EDIT_GOAL_DURATION_MULTIPLIERS.get(edit_goal, 1.0))


def preferred_moves_for(
    category: HighlightCategory,
    scene: Optional[SceneProfile] = None,
) -> tuple[CameraMove, ...]:
    moves = list(CATEGORY_SPECS[category].preferred_moves)
    if scene is not None:
        for move in SCENE_PROFILE_SPECS[canonical_scene(scene)].preferred_moves:
            if move not in moves:
                moves.append(move)
    return tuple(moves)


def preferred_angles_for(
    category: HighlightCategory,
    scene: Optional[SceneProfile] = None,
) -> tuple[AngleClass, ...]:
    angles = list(CATEGORY_SPECS[category].preferred_angles)
    if scene is not None:
        for angle in SCENE_PROFILE_SPECS[canonical_scene(scene)].preferred_angles:
            if angle not in angles:
                angles.append(angle)
    return tuple(angles)


def default_scale_for(category: HighlightCategory) -> ShotScale:
    return CATEGORY_SPECS[category].default_scale
