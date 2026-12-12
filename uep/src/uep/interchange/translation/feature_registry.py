"""Feature mapping registry.

The registry names every editing feature once and records how a source
capability maps to a target capability.  It is deliberately independent of any
one application's if/else code path.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import MappingStatus


class FeatureRule(InteropModel):
    feature: str
    description: str
    strategy: MappingStatus = MappingStatus.UNKNOWN
    requires_approximation: bool = False
    requires_bake: bool = False
    notes: List[str] = Field(default_factory=list)


DEFAULT_RULES: Dict[str, FeatureRule] = {
    "timeline.clips": FeatureRule(
        feature="timeline.clips",
        description="Clip identity, source range and timeline position",
        strategy=MappingStatus.EXACT,
    ),
    "timeline.tracks": FeatureRule(
        feature="timeline.tracks",
        description="Track order, kind and enabled state",
        strategy=MappingStatus.EXACT,
    ),
    "timeline.transitions": FeatureRule(
        feature="timeline.transitions",
        description="Transition type, duration and alignment",
        strategy=MappingStatus.APPROXIMATED,
        requires_approximation=True,
        notes=["target support varies; an unsupported transition is preserved as opaque data"],
    ),
    "effect.speed": FeatureRule(
        feature="effect.speed",
        description="Constant speed, reverse and variable-speed curves",
        strategy=MappingStatus.APPROXIMATED,
        requires_approximation=True,
    ),
    "effect.transform": FeatureRule(
        feature="effect.transform",
        description="Position, scale, rotation, anchor and opacity",
        strategy=MappingStatus.APPROXIMATED,
        requires_approximation=True,
    ),
    "effect.crop": FeatureRule(
        feature="effect.crop",
        description="Crop rectangle",
        strategy=MappingStatus.APPROXIMATED,
        requires_approximation=True,
    ),
    "effect.keyframes": FeatureRule(
        feature="effect.keyframes",
        description="Keyframe times, values and interpolation",
        strategy=MappingStatus.APPROXIMATED,
        requires_approximation=True,
    ),
    "effect.effects": FeatureRule(
        feature="effect.effects",
        description="Native effect parameters and plugin data",
        strategy=MappingStatus.PRESERVED_OPAQUE,
        notes=["unknown effects are preserved byte-for-byte, never silently discarded"],
    ),
    "effect.color": FeatureRule(
        feature="effect.color",
        description="LUT, CDL, primaries, transfer and matrix",
        strategy=MappingStatus.PRESERVED_OPAQUE,
    ),
    "effect.audio": FeatureRule(
        feature="effect.audio",
        description="Volume, pan, fades and audio keyframes",
        strategy=MappingStatus.APPROXIMATED,
        requires_approximation=True,
    ),
    "effect.caption": FeatureRule(
        feature="effect.caption",
        description="Text, font, style and timing",
        strategy=MappingStatus.APPROXIMATED,
        requires_approximation=True,
    ),
    "effect.markers": FeatureRule(
        feature="effect.markers",
        description="Timeline and clip markers",
        strategy=MappingStatus.PRESERVED_OPAQUE,
    ),
    "effect.multicam": FeatureRule(
        feature="effect.multicam",
        description="Multicam angles and cuts",
        strategy=MappingStatus.PRESERVED_OPAQUE,
    ),
    "spatial.camera": FeatureRule(
        feature="spatial.camera",
        description="Quaternion/FOV virtual camera trajectory",
        strategy=MappingStatus.BAKED,
        requires_bake=True,
        notes=["E2 native reframe is only claimed when the target host supports it; otherwise E1 baking is required"],
    ),
    "spatial.reframe": FeatureRule(
        feature="spatial.reframe",
        description="Panoramic reframe and projection",
        strategy=MappingStatus.BAKED,
        requires_bake=True,
    ),
    "media.assets": FeatureRule(
        feature="media.assets",
        description="Media asset identity, hash and relink",
        strategy=MappingStatus.EXACT,
    ),
    "metadata.vendor": FeatureRule(
        feature="metadata.vendor",
        description="Vendor-native metadata and opaque payloads",
        strategy=MappingStatus.PRESERVED_OPAQUE,
    ),
}


class FeatureMappingRegistry:
    def __init__(self, rules: Optional[Dict[str, FeatureRule]] = None):
        self._rules: Dict[str, FeatureRule] = dict(DEFAULT_RULES)
        for feature, rule in (rules or {}).items():
            self._rules[feature] = rule

    def register(self, rule: FeatureRule) -> None:
        self._rules[rule.feature] = rule

    def get(self, feature: str) -> FeatureRule:
        return self._rules.get(
            feature,
            FeatureRule(
                feature=feature,
                description="Unregistered feature",
                strategy=MappingStatus.UNKNOWN,
            ),
        )

    def features(self) -> List[str]:
        return sorted(self._rules)

    def matrix(self) -> Dict[str, str]:
        return {feature: rule.strategy.value for feature, rule in self._rules.items()}


def default_feature_registry() -> FeatureMappingRegistry:
    return FeatureMappingRegistry()
