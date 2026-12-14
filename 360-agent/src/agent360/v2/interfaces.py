"""Independent engine interfaces for Spatial and Planar highlight production."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Optional, Sequence

from agent360.v2.contracts import (
    CandidateShotV2,
    EngineKind,
    EventDescriptorV2,
    HighlightDescriptorV2,
)
from uep.projection import ProjectionDescriptorV2


class BaseHighlightEngine(ABC):
    """Contract implemented independently by Spatial and Planar engines."""

    engine_kind: EngineKind

    @abstractmethod
    def supports_projection(self, descriptor: ProjectionDescriptorV2) -> bool:
        """Return True iff this engine is allowed to process the asset projection."""
        raise NotImplementedError

    @abstractmethod
    def produce_candidates(
        self,
        source_path: Path,
        descriptor: ProjectionDescriptorV2,
        *,
        scene_profile: str = "default",
        aspect_ratio: str = "16:9",
        user_goal: str = "",
        target_duration_ns: Optional[int] = None,
        extra_context: Optional[dict[str, Any]] = None,
    ) -> tuple[list[EventDescriptorV2], list[HighlightDescriptorV2], list[CandidateShotV2]]:
        """Run engine-specific understanding, evaluation, framing, directing and critic."""
        raise NotImplementedError

    @abstractmethod
    def repair_shot(
        self,
        shot: CandidateShotV2,
        action: str,
        *,
        context: Optional[dict[str, Any]] = None,
    ) -> CandidateShotV2:
        """Apply a targeted local repair without rerunning upstream understanding."""
        raise NotImplementedError
