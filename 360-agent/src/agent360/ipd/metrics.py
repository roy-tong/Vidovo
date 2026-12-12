"""Decision metrics for the Vidovo IPD plan.

These functions turn the research definitions into reproducible calculations.
They do not supply market inputs, quality ratings or user acceptance; those
must come from recorded evidence.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Optional, Sequence

Currency = str


def _require_currency(currency: Currency) -> Currency:
    if not isinstance(currency, str) or not currency.strip():
        raise ValueError("currency must be a non-empty string")
    return currency.strip()


def _number(value: float, name: str, *, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be numeric")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return float(value)


def _shots(rows: Sequence[tuple[str, int]], name: str) -> dict[str, int]:
    result: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, tuple) or len(row) != 2:
            raise ValueError(f"{name} must contain (shot_id, duration_ns) tuples")
        shot_id, duration_ns = row
        if not isinstance(shot_id, str) or not shot_id.strip():
            raise ValueError(f"{name} contains an empty shot ID")
        if isinstance(duration_ns, bool) or not isinstance(duration_ns, int) or duration_ns <= 0:
            raise ValueError(f"{name} durations must be positive integers")
        if shot_id in result:
            raise ValueError(f"{name} contains duplicate shot ID {shot_id}")
        result[shot_id] = duration_ns
    if not result:
        raise ValueError(f"{name} must not be empty")
    return result


def human_edit_distance(
    proposed_shots: Sequence[tuple[str, int]],
    accepted_shots: Sequence[tuple[str, int]],
    *,
    modified_shot_ids: Sequence[str] = (),
) -> dict:
    """Measure how much a user changed the AI proposal before acceptance.

    Durations are output-timeline nanoseconds. Removed, added and modified
    durations are divided by the larger of the proposed and accepted totals, so
    a value of 0 means the user accepted the proposal unchanged. Values above 1
    are possible when the user adds a large amount of new material.
    """

    proposed = _shots(proposed_shots, "proposed_shots")
    accepted = _shots(accepted_shots, "accepted_shots")
    modified = set()
    for shot_id in modified_shot_ids:
        if not isinstance(shot_id, str) or not shot_id.strip():
            raise ValueError("modified shot IDs must be non-empty strings")
        if shot_id not in proposed:
            raise ValueError(f"modified shot {shot_id} is not in the proposed timeline")
        modified.add(shot_id)

    proposed_ids = set(proposed)
    accepted_ids = set(accepted)
    removed_ids = proposed_ids - accepted_ids
    added_ids = accepted_ids - proposed_ids
    common_ids = proposed_ids & accepted_ids
    modified_ids = modified & common_ids

    removed_ns = sum(proposed[shot_id] for shot_id in removed_ids)
    added_ns = sum(accepted[shot_id] for shot_id in added_ids)
    modified_ns = sum(proposed[shot_id] for shot_id in modified_ids)
    proposed_total = sum(proposed.values())
    accepted_total = sum(accepted.values())
    denominator = max(proposed_total, accepted_total)
    unchanged_ids = common_ids - modified_ids
    unchanged_proposed_ns = sum(proposed[shot_id] for shot_id in unchanged_ids)
    unchanged_accepted_ns = sum(accepted[shot_id] for shot_id in unchanged_ids)

    return {
        "schema": "vidovo.ipd-human-edit-distance/1",
        "human_edit_distance": (removed_ns + added_ns + modified_ns) / denominator,
        "proposed_total_ns": proposed_total,
        "accepted_total_ns": accepted_total,
        "removed_ns": removed_ns,
        "added_ns": added_ns,
        "modified_ns": modified_ns,
        "removed_shot_ids": sorted(removed_ids),
        "added_shot_ids": sorted(added_ids),
        "modified_shot_ids": sorted(modified_ids),
        "proposed_retained_ratio": unchanged_proposed_ns / proposed_total,
        "accepted_ai_ratio": unchanged_accepted_ns / accepted_total,
    }


def _datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(f"invalid ISO timestamp: {value}") from error
    raise ValueError("timestamp must be a datetime or ISO string")


def time_to_accepted_output(
    submitted_at: datetime | str,
    accepted_at: datetime | str,
    *,
    first_preview_at: Optional[datetime | str] = None,
) -> dict:
    submitted = _datetime(submitted_at)
    accepted = _datetime(accepted_at)
    if (submitted.tzinfo is None) != (accepted.tzinfo is None):
        raise ValueError("submitted_at and accepted_at must both be naive or both be timezone-aware")
    if accepted < submitted:
        raise ValueError("accepted_at must not precede submitted_at")
    preview_seconds = None
    if first_preview_at is not None:
        preview = _datetime(first_preview_at)
        if (preview.tzinfo is None) != (submitted.tzinfo is None):
            raise ValueError("first_preview_at must use the same timezone convention as submitted_at")
        if not submitted <= preview <= accepted:
            raise ValueError("first_preview_at must fall between submitted_at and accepted_at")
        preview_seconds = (preview - submitted).total_seconds()
    return {
        "schema": "vidovo.ipd-time-to-accepted/1",
        "time_to_accepted_seconds": (accepted - submitted).total_seconds(),
        "time_to_first_preview_seconds": preview_seconds,
    }


def customer_value(
    labor_saving: float,
    quality_gain: float,
    revenue_gain: float,
    *,
    currency: Currency = "USD",
) -> dict:
    currency = _require_currency(currency)
    labor = _number(labor_saving, "labor_saving")
    quality = _number(quality_gain, "quality_gain")
    revenue = _number(revenue_gain, "revenue_gain")
    return {
        "schema": "vidovo.ipd-customer-value/1",
        "currency": currency,
        "labor_saving": labor,
        "quality_gain": quality,
        "revenue_gain": revenue,
        "customer_value": labor + quality + revenue,
    }


def gross_margin(
    revenue: float,
    variable_cost: float,
    *,
    currency: Currency = "USD",
) -> dict:
    currency = _require_currency(currency)
    revenue = _number(revenue, "revenue")
    if revenue <= 0:
        raise ValueError("revenue must be positive")
    variable_cost = _number(variable_cost, "variable_cost")
    margin = revenue - variable_cost
    return {
        "schema": "vidovo.ipd-gross-margin/1",
        "currency": currency,
        "revenue": revenue,
        "variable_cost": variable_cost,
        "gross_margin": margin,
        "gross_margin_ratio": margin / revenue,
    }


def unit_economics(
    revenue_per_task: float,
    variable_cost_per_task: float,
    fixed_cost: float,
    *,
    currency: Currency = "USD",
) -> dict:
    currency = _require_currency(currency)
    revenue = _number(revenue_per_task, "revenue_per_task")
    if revenue <= 0:
        raise ValueError("revenue_per_task must be positive")
    variable = _number(variable_cost_per_task, "variable_cost_per_task")
    fixed = _number(fixed_cost, "fixed_cost")
    contribution = revenue - variable
    break_even_tasks = None
    status = "NOT_VIABLE"
    if contribution > 0:
        break_even_tasks = math.ceil(fixed / contribution)
        status = "VIABLE"
    return {
        "schema": "vidovo.ipd-unit-economics/1",
        "currency": currency,
        "revenue_per_task": revenue,
        "variable_cost_per_task": variable,
        "fixed_cost": fixed,
        "contribution_per_task": contribution,
        "contribution_margin_ratio": contribution / revenue,
        "break_even_tasks": break_even_tasks,
        "status": status,
    }


def market_model(segments: Sequence[dict], *, currency: Currency = "USD") -> dict:
    """Bottom-up TAM/SAM/SOM from explicit customer and ARPU assumptions."""

    currency = _require_currency(currency)
    if not segments:
        raise ValueError("segments must not be empty")
    rows = []
    tam = sam = som = 0.0
    seen: set[str] = set()
    for segment in segments:
        name = segment.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("every segment requires a non-empty name")
        if name in seen:
            raise ValueError(f"duplicate segment name: {name}")
        seen.add(name)
        customers = _number(segment.get("customers"), f"{name}.customers")
        arpu = _number(segment.get("annual_arpu"), f"{name}.annual_arpu")
        serviceable = _number(segment.get("serviceable_fraction"), f"{name}.serviceable_fraction")
        obtainable = _number(segment.get("obtainable_fraction"), f"{name}.obtainable_fraction")
        if serviceable > 1 or obtainable > 1:
            raise ValueError(f"{name} fractions must be between 0 and 1")
        if obtainable > serviceable:
            raise ValueError(f"{name}.obtainable_fraction must not exceed serviceable_fraction")
        segment_tam = customers * arpu
        segment_sam = segment_tam * serviceable
        segment_som = segment_sam * obtainable
        tam += segment_tam
        sam += segment_sam
        som += segment_som
        rows.append(
            {
                "name": name,
                "customers": customers,
                "annual_arpu": arpu,
                "serviceable_fraction": serviceable,
                "obtainable_fraction": obtainable,
                "tam": segment_tam,
                "sam": segment_sam,
                "som": segment_som,
            }
        )
    return {
        "schema": "vidovo.ipd-market-model/1",
        "currency": currency,
        "segments": rows,
        "tam": tam,
        "sam": sam,
        "som": som,
    }


def north_star(accepted_autonomous_deliveries: int, authorized_tasks: int) -> dict:
    if isinstance(accepted_autonomous_deliveries, bool) or not isinstance(
        accepted_autonomous_deliveries, int
    ):
        raise ValueError("accepted_autonomous_deliveries must be an integer")
    if isinstance(authorized_tasks, bool) or not isinstance(authorized_tasks, int):
        raise ValueError("authorized_tasks must be an integer")
    if accepted_autonomous_deliveries < 0:
        raise ValueError("accepted_autonomous_deliveries must be non-negative")
    if authorized_tasks <= 0:
        raise ValueError("authorized_tasks must be positive")
    if accepted_autonomous_deliveries > authorized_tasks:
        raise ValueError("accepted deliveries cannot exceed authorized tasks")
    return {
        "schema": "vidovo.ipd-north-star/1",
        "accepted_autonomous_deliveries": accepted_autonomous_deliveries,
        "authorized_tasks": authorized_tasks,
        "effective_autonomous_delivery_rate": accepted_autonomous_deliveries / authorized_tasks,
    }


__all__ = [
    "customer_value",
    "gross_margin",
    "human_edit_distance",
    "market_model",
    "north_star",
    "time_to_accepted_output",
    "unit_economics",
]
