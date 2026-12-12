"""Strict loss policy.

The default is strict: a feature that is approximated, baked, dropped or
blocked cannot be silently converted.  The caller must explicitly allow the
loss, and the decision is recorded in the translation plan and receipt.
"""

from __future__ import annotations

from enum import Enum
from typing import List, Literal, Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import MappingStatus


class LossPolicy(str, Enum):
    STRICT = "strict"
    ALLOW_APPROXIMATE = "allow_approximate"
    ALLOW_BAKE = "allow_bake"
    ALLOW_DROP = "allow_drop"
    PERMISSIVE = "permissive"


class TranslationOptions(InteropModel):
    loss_policy: LossPolicy = LossPolicy.STRICT
    allow_approximate: bool = False
    allow_bake: bool = False
    allow_drop: bool = False
    preserve_effects: bool = True
    preserve_keyframes: bool = True
    preserve_audio: bool = True
    preserve_vendor_metadata: bool = True
    media_policy: Literal["relink", "copy", "reference"] = "relink"
    visual_parity: bool = True
    host_verification: bool = True


class LossPolicyEvaluator:
    def __init__(self, options: Optional[TranslationOptions] = None):
        self.options = options or TranslationOptions()

    @property
    def policy(self) -> LossPolicy:
        return self.options.loss_policy

    def allows(self, status: MappingStatus) -> bool:
        if status in (MappingStatus.EXACT, MappingStatus.PRESERVED_OPAQUE):
            return True
        if status == MappingStatus.APPROXIMATED:
            return self.options.allow_approximate or self.policy in (
                LossPolicy.ALLOW_APPROXIMATE,
                LossPolicy.PERMISSIVE,
            )
        if status == MappingStatus.BAKED:
            return self.options.allow_bake or self.policy in (
                LossPolicy.ALLOW_BAKE,
                LossPolicy.PERMISSIVE,
            )
        if status == MappingStatus.DROPPED:
            return self.options.allow_drop or self.policy in (
                LossPolicy.ALLOW_DROP,
                LossPolicy.PERMISSIVE,
            )
        return False

    def resolution_options(self, status: MappingStatus) -> List[str]:
        if status == MappingStatus.APPROXIMATED:
            return ["allow_approximate", "preserve_opaque", "block"]
        if status == MappingStatus.BAKED:
            return ["allow_bake", "preserve_spherical_source", "block"]
        if status == MappingStatus.DROPPED:
            return ["allow_drop", "preserve_opaque", "block"]
        return ["preserve_opaque", "block"]

    def describe(self) -> dict:
        return {
            "loss_policy": self.policy.value,
            "allow_approximate": self.options.allow_approximate,
            "allow_bake": self.options.allow_bake,
            "allow_drop": self.options.allow_drop,
        }
