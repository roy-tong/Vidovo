"""Single-call safe cut-plan builder (`uep.auto_cut`).

Filters candidate segments against an explicit reject-list and enforces safe
horizontal FOV bounds before any downstream rendering call.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Sequence

MIN_HFOV_DEG = 45.0
MAX_HFOV_DEG = 120.0


def build_auto_cut_plan(
    *,
    candidates: Sequence[Mapping[str, Any]],
    reject_ids: Iterable[str] = (),
    min_hfov_deg: float = MIN_HFOV_DEG,
    max_hfov_deg: float = MAX_HFOV_DEG,
) -> Dict[str, Any]:
    rejected_set = {str(x) for x in reject_ids}
    kept: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []

    for seg in candidates:
        sid = str(seg.get("id") or "")
        start_s = float(seg.get("start_s") or 0.0)
        end_s = float(seg.get("end_s") or 0.0)
        hfov = float(seg.get("hfov_deg") or 90.0)
        if sid and sid in rejected_set:
            dropped.append({"id": sid, "reason": "in_reject_list"})
            continue
        if end_s <= start_s:
            dropped.append({"id": sid, "reason": "invalid_duration"})
            continue
        clamped_hfov = max(min_hfov_deg, min(max_hfov_deg, hfov))
        row = dict(seg)
        row["hfov_deg"] = clamped_hfov
        if clamped_hfov != hfov:
            row["hfov_clamped_from"] = hfov
        kept.append(row)

    return {
        "mode": "auto_cut_plan",
        "kept_count": len(kept),
        "dropped_count": len(dropped),
        "hfov_bounds_deg": [min_hfov_deg, max_hfov_deg],
        "kept": kept,
        "dropped": dropped,
        "render_executed": False,
        "boundary": "Produces a bounded cut plan only; does not overwrite source footage or invoke encoding.",
    }
