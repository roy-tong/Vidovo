"""Evidence-backed highlight grading and conservative editorial decisions."""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from uep.evaluation import temporal_iou

Scene = Literal["sports", "family", "travel", "pets", "social", "performance", "pov"]
CameraAction = Literal["Static", "Pan", "Zoom", "Follow", "Reveal"]
CAMERA_ACTIONS = ("Static", "Pan", "Zoom", "Follow", "Reveal")
CAMERA_ACTION_TERMS: dict[str, tuple[str, ...]] = {
    "Static": (
        r"固定(?:机位|镜头|视角)?",
        r"静止(?:机位|镜头)?",
        r"不动(?:的)?(?:机位|镜头)?",
        r"(?<![a-z])static(?![a-z])",
        r"(?<![a-z])locked[- ]?off(?![a-z])",
    ),
    "Pan": (
        r"摇镜(?:头)?",
        r"摇摄",
        r"横摇",
        r"(?<![a-z])pan(?:ning)?(?![a-z])",
    ),
    "Zoom": (
        r"推近",
        r"拉近",
        r"变焦",
        r"推镜(?:头)?",
        r"(?<![a-z])zoom(?:ing)?(?![a-z])",
    ),
    "Follow": (
        r"跟拍",
        r"跟随",
        r"跟镜(?:头)?",
        r"跟住",
        r"(?<![a-z])follow(?:ing)?(?![a-z])",
    ),
    "Reveal": (
        r"揭示",
        r"展现",
        r"摇出",
        r"拉远",
        r"后拉",
        r"(?<![a-z])reveal(?:ing)?(?![a-z])",
        r"(?<![a-z])pull[- ]?back(?![a-z])",
    ),
}
SCENE_ALIASES = {"ski": "sports", "cycling": "sports", "riding": "sports", "motorcycle": "sports", "life": "family"}
SCENE_TERMS = {
    "sports": (
        r"\b(?:ski(?:ing)?|snowboard(?:ing)?|sport(?:s)?|cycling|bike|bicycle|ride|motorcycle|motorbike|moto|biker|rider|riding|surf(?:ing)?)\b"
        r"|滑雪|运动集锦|极限运动|运动记录|骑行|骑手|车手|摩托|机车|摩旅|单车|自行车|冲浪|滑板|跑步"
    ),
    "family": r"\b(?:family|life|children)\b|家庭|亲子|生活",
    "travel": r"\b(?:travel|scenery|landscape)\b|旅拍|旅行|风景",
    "pets": r"\b(?:pets?|dogs?|cats?)\b|宠物",
    "social": r"\b(?:social|party|group)\b|社交|聚会",
    "performance": r"\b(?:performance|concert|competition)\b|表演|赛事|演出",
    "pov": r"\b(?:pov|first.person|adventure)\b|第一视角|第一人称|冒险",
}
EVENT_TAXONOMY = {
    "sports": ("jump", "turn", "landing", "overtake", "finish"),
    "family": ("interaction", "first_time", "embrace", "reaction"),
    "travel": ("scenery_reveal", "arrival", "exploration", "local_detail"),
    "pets": ("play", "unexpected_action", "interaction", "reaction"),
    "social": ("interaction", "celebration", "group_reaction", "entrance"),
    "performance": ("entrance", "climax", "finish", "applause"),
    "pov": ("turn", "terrain_change", "obstacle", "scenery_reveal", "arrival"),
}
DIMENSIONS = (
    "goal_relevance", "action_change", "emotion_interaction", "visual_readability",
    "uniqueness", "narrative_completeness", "audio_evidence", "source_quality",
)
SCENE_WEIGHTS = {
    "sports": (10, 30, 10, 20, 10, 10, 5, 5),
    "family": (15, 5, 30, 20, 10, 10, 5, 5),
    "travel": (15, 10, 10, 20, 15, 15, 5, 10),
    "pets": (10, 15, 25, 20, 15, 5, 5, 5),
    "social": (15, 10, 25, 20, 10, 10, 5, 5),
    "performance": (10, 30, 15, 15, 10, 10, 5, 5),
    "pov": (15, 25, 15, 15, 10, 10, 5, 5),
}
EditGoal = Literal[
    "balanced",
    "coverage",
    "curated",
    "travel_log",
    "sports_reel",
    "family_memory",
    "social_short",
    "pov_immersion",
]
INTENT_WEIGHT_MULTIPLIERS: dict[str, dict[str, float]] = {
    "balanced": {},
    "coverage": {"goal_relevance": 1.15},
    "curated": {"uniqueness": 1.35, "visual_readability": 1.2, "source_quality": 1.2},
    "travel_log": {"narrative_completeness": 1.4, "visual_readability": 1.25, "uniqueness": 1.15},
    "sports_reel": {"action_change": 1.45, "uniqueness": 1.2},
    "family_memory": {"emotion_interaction": 1.45, "narrative_completeness": 1.25, "audio_evidence": 1.3},
    "social_short": {"action_change": 1.3, "emotion_interaction": 1.3, "uniqueness": 1.4},
    "pov_immersion": {"visual_readability": 1.3, "narrative_completeness": 1.3, "action_change": 1.15},
}
# Recommended pre/post editorial handles (ns) aligned with V1.0 Section 4.2.
EVENT_HANDLES_NS: dict[tuple[str, str | None], tuple[int, int]] = {
    ("sports", "jump"): (1_500_000_000, 1_500_000_000),
    ("sports", "turn"): (1_500_000_000, 1_500_000_000),
    ("sports", None): (1_500_000_000, 2_000_000_000),
    ("family", "embrace"): (1_500_000_000, 2_000_000_000),
    ("family", None): (2_000_000_000, 3_000_000_000),
    ("travel", "scenery_reveal"): (2_000_000_000, 3_000_000_000),
    ("travel", None): (2_000_000_000, 3_000_000_000),
    ("pets", None): (1_000_000_000, 1_500_000_000),
    ("social", None): (1_500_000_000, 2_500_000_000),
    ("performance", None): (1_500_000_000, 2_500_000_000),
    ("pov", None): (1_500_000_000, 2_000_000_000),
}
EVENT_TERMS: tuple[tuple[str, str], ...] = (
    ("jump", r"\bjump(?:s|ing)?\b|跳跃|腾空|起跳"),
    ("turn", r"\b(?:turn(?:s|ing)?|corner(?:s|ing)?|curve(?:s)?|bend(?:s)?|lean(?:ing)?)\b|转弯|过弯|压弯|弯道|入弯|出弯|拐弯|急弯"),
    ("landing", r"\blanding\b|落地"),
    ("overtake", r"\bovertak(?:e|ing)\b|超越|超车"),
    ("finish", r"\bfinish(?:ing)?\b|完赛|终点"),
    ("interaction", r"\binteraction(?:s)?\b|互动"),
    ("first_time", r"\bfirst time\b|第一次"),
    ("embrace", r"\b(?:embrace|hug)\b|拥抱"),
    ("scenery_reveal", r"\bscenery reveal\b|景观揭示|风景揭示"),
    ("arrival", r"\barrival\b|到达|登顶"),
    ("exploration", r"\bexplor(?:e|ation)\b|探索"),
    ("local_detail", r"\blocal detail\b|特色细节|当地细节"),
    ("play", r"\bplay(?:ing)?\b|玩耍|奔跑"),
    ("unexpected_action", r"\b(?:funny|unexpected)\b|搞笑|意外动作"),
    ("celebration", r"\bcelebrat(?:e|ion)\b|庆祝|欢呼"),
    ("group_reaction", r"\bgroup reaction\b|群体反应|观众反应"),
    ("entrance", r"\bentrance\b|登场"),
    ("climax", r"\bclimax\b|高潮"),
    ("applause", r"\bapplause\b|掌声"),
    ("terrain_change", r"\bterrain change\b|地形变化"),
    ("obstacle", r"\bobstacle\b|障碍"),
    ("reaction", r"\breaction(?:s)?\b|人物反应"),
)
PHASES = ("prelude", "build_up", "peak", "reaction", "resolution")


def recommended_handles_ns(scene: str | None, event_type: str | None = None) -> tuple[int, int]:
    canonical = SCENE_ALIASES.get(scene, scene) if scene else None
    if canonical and (canonical, event_type) in EVENT_HANDLES_NS:
        return EVENT_HANDLES_NS[(canonical, event_type)]
    if canonical and (canonical, None) in EVENT_HANDLES_NS:
        return EVENT_HANDLES_NS[(canonical, None)]
    return (2_000_000_000, 2_000_000_000)

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
TimeRange = tuple[Annotated[int, Field(ge=0)], Annotated[int, Field(gt=0)]]
Score = Annotated[float, Field(ge=0, le=5)]


class EditorialModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class HighlightEvidence(EditorialModel):
    event_id: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]+$")]
    scene: Scene
    event_type: NonBlank
    source_range_ns: TimeRange
    phases: dict[Literal["prelude", "build_up", "peak", "reaction", "resolution"], TimeRange]
    subject_ids: list[NonBlank] = Field(default_factory=list)
    viewport_start_direction_xyz: tuple[float, float, float] | None = None
    viewport_end_direction_xyz: tuple[float, float, float] | None = None
    dimensions: dict[str, Score]
    confidence: float = Field(ge=0, le=1)
    renderability: Literal["UNKNOWN", "VIABLE", "LIMITED", "UNUSABLE"] = "UNKNOWN"
    evidence_refs: list[NonBlank] = Field(min_length=1)

    @field_validator("viewport_start_direction_xyz", "viewport_end_direction_xyz")
    @classmethod
    def normalize_direction(cls, value):
        if value is None:
            return None
        magnitude = math.hypot(*value)
        if magnitude <= 1e-12:
            raise ValueError("viewport direction must be non-zero")
        return tuple(component / magnitude for component in value)

    @model_validator(mode="after")
    def check_structure(self):
        start, end = self.source_range_ns
        if self.viewport_end_direction_xyz is not None and self.viewport_start_direction_xyz is None:
            raise ValueError("end viewport direction requires a start direction")
        if len(set(self.subject_ids)) != len(self.subject_ids):
            raise ValueError("subject IDs must be unique")
        if start >= end:
            raise ValueError("event range must be non-empty")
        if self.event_type not in EVENT_TAXONOMY[self.scene] and self.event_type != "other":
            raise ValueError("event_type is outside the scene taxonomy; use other")
        if set(self.dimensions) not in (set(DIMENSIONS), set(DIMENSIONS) - {"audio_evidence"}):
            raise ValueError("all scoring dimensions except audio_evidence are required")
        previous_end = start
        for phase in PHASES:
            if phase in self.phases:
                left, right = self.phases[phase]
                if not previous_end <= left < right <= end:
                    raise ValueError("phases must be ordered, disjoint and inside the event")
                previous_end = right
        return self


class AssetEvents(EditorialModel):
    asset_id: NonBlank
    sphere_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    events: list[HighlightEvidence]

    @model_validator(mode="after")
    def check_unique_events(self):
        if len({event.event_id for event in self.events}) != len(self.events):
            raise ValueError("event IDs must be unique per asset")
        return self


class EditorialInput(EditorialModel):
    schema_: Literal["org.ovolab.vidovo.editorial-input/1"] = Field(alias="schema")
    provenance: NonBlank
    source_kind: Literal["HUMAN", "MODEL", "SYNTHETIC_FIXTURE"]
    assets: list[AssetEvents] = Field(min_length=1)

    @model_validator(mode="after")
    def check_unique_assets(self):
        if len({asset.asset_id for asset in self.assets}) != len(self.assets):
            raise ValueError("asset IDs must be unique")
        return self


def score_event(
    event: HighlightEvidence,
    intent_scene: str | None,
    requested_events: list[str],
    edit_goal: EditGoal = "balanced",
) -> dict:
    scene = SCENE_ALIASES.get(intent_scene, intent_scene)
    dimensions = dict(event.dimensions)
    if scene in SCENE_WEIGHTS and scene != event.scene:
        dimensions["goal_relevance"] = 0.0
    if requested_events:
        dimensions["goal_relevance"] = (
            dimensions["goal_relevance"] if event.event_type in requested_events else 0.0
        )
    base_weights = dict(zip(DIMENSIONS, SCENE_WEIGHTS[event.scene]))
    multipliers = INTENT_WEIGHT_MULTIPLIERS.get(edit_goal, {})
    weights = {
        dimension: base_weights[dimension] * multipliers.get(dimension, 1.0)
        for dimension in dimensions
    }
    weight_total = sum(weights.values())
    score = round(sum(dimensions[dimension] * weights[dimension] for dimension in dimensions)
                  * 20 / weight_total, 4)
    grade = "S" if score >= 85 else "A" if score >= 70 else "B" if score >= 55 else "C"
    return {
        **event.model_dump(mode="json"),
        "effective_dimensions": dimensions,
        "effective_weights": {k: round(v / weight_total, 6) for k, v in weights.items()},
        "edit_goal": edit_goal,
        "event_value": score,
        "grade": grade,
        "audio_scored": "audio_evidence" in dimensions,
        "matches_requested_event": event.event_type in requested_events,
        "matches_requested_scene": scene not in SCENE_WEIGHTS or scene == event.scene,
    }


def attach_highlight_events(
    pool: dict, asset: AssetEvents, evidence: EditorialInput, intent, *,
    signal_candidates: list[dict],
) -> None:
    """Add a semantic layer to the existing pool while retaining its signal candidates."""
    duration_ns = pool["source_duration_ns"]
    if any(event.source_range_ns[1] > duration_ns for event in asset.events):
        raise ValueError(f"event range exceeds spherical source duration for {asset.asset_id}")
    signals = list(pool["candidates"])
    used_ids = {candidate["candidate_id"] for candidate in signals}
    for event in asset.events:
        candidate_id = f"event_{event.event_id}"
        if candidate_id in used_ids:
            raise ValueError(f"candidate ID already exists: {candidate_id}")
        supporting = [
            signal for signal in [*signals, *signal_candidates]
            if temporal_iou(event.source_range_ns, tuple(signal["source_range_ns"])) > 0
        ]
        editorial = score_event(
            event,
            intent.scene,
            intent.requested_events,
            edit_goal=getattr(intent, "edit_goal", "balanced"),
        )
        editorial.update(source_kind=evidence.source_kind, provenance=evidence.provenance)
        pool["candidates"].append({
            "candidate_id": candidate_id,
            "asset_id": asset.asset_id,
            "source_range_ns": list(event.source_range_ns),
            "event": {"type": event.event_type, "description": event.event_type.replace("_", " ")},
            "subjects": event.subject_ids,
            "confidence": event.confidence,
            "signal_strength": max((signal.get("signal_strength", 0) for signal in supporting), default=0),
            "evidence_refs": list(event.evidence_refs),
            "supporting_candidate_ids": [signal["candidate_id"] for signal in supporting],
            "source_signals": sorted({signal["event"]["type"] for signal in supporting}),
            "status": "UNVERIFIED",
            "editorial": editorial,
        })
    pool["editorial_evidence"] = {
        "source_kind": evidence.source_kind,
        "provenance": evidence.provenance,
        "sphere_sha256": asset.sphere_sha256,
        "event_count": len(asset.events),
    }


def preferred_motion(scene: str | None, target_subject: str) -> CameraAction:
    if scene == "travel":
        return "Reveal"
    if target_subject == "scene_anchor" or scene in ("family", "social", "performance", "pov"):
        return "Static"
    return "Follow"


def requested_event_coverage(
    evidence: EditorialInput, requested: list[str], rendered_shots: list[dict],
) -> dict:
    by_candidate = {
        (asset.asset_id, f"event_{event.event_id}"): event.event_type
        for asset in evidence.assets for event in asset.events
    }
    matched = set()
    for shot in rendered_shots:
        plan = shot.get("plan") or {}
        event_type = by_candidate.get((plan.get("asset_id"), plan.get("local_candidate_id")))
        if event_type in requested:
            matched.add(event_type)
    missing = sorted(set(requested) - matched)
    return {
        "status": "FAIL" if missing else "PASS" if requested else "NOT_APPLICABLE",
        "source_kind": evidence.source_kind,
        "requested": requested,
        "rendered": sorted(matched),
        "missing": missing,
    }
