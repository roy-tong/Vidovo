"""Base model configuration for the canonical project model."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class InteropModel(BaseModel):
    """Strict model: unknown fields are a schema error, not silently dropped."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")
