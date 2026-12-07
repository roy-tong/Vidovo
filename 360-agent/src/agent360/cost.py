from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field
from uep.vlm import ModelCallBudget


class BudgetLimits(BaseModel):
    max_vlm_calls: Optional[int] = Field(default=None, ge=0)
    max_tokens: Optional[int] = Field(default=None, ge=0)


class CostLedger:
    def __init__(self, limits: Optional[BudgetLimits] = None) -> None:
        self.limits = limits or BudgetLimits()
        self.vlm_calls = 0
        self.tokens = 0
        self.usd = 0.0

    def record_vlm(self, tokens: int, usd: float) -> None:
        if self.limits.max_vlm_calls is not None and self.vlm_calls + 1 > self.limits.max_vlm_calls:
            raise ValueError("VLM call budget exceeded")
        if self.limits.max_tokens is not None and self.tokens + tokens > self.limits.max_tokens:
            raise ValueError("VLM token budget exceeded")
        self.vlm_calls += 1
        self.tokens += tokens
        self.usd += usd

    def report(self, source_duration_ns: int, elapsed_seconds: float, disk_bytes: int) -> dict:
        if source_duration_ns <= 0:
            raise ValueError("source duration must be positive")
        source_hours = source_duration_ns / 3_600_000_000_000
        return {
            "schema": "agent360.cost-report/1",
            "vlm_calls": self.vlm_calls,
            "tokens": self.tokens,
            "usd": self.usd,
            "usd_per_source_hour": self.usd / source_hours,
            "elapsed_seconds": elapsed_seconds,
            "elapsed_per_source_hour": elapsed_seconds / source_hours,
            "disk_bytes": disk_bytes,
        }
