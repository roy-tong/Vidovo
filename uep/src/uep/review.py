from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Literal


def review_candidates(
    pool_path: Path,
    decisions: Dict[str, Literal["SELECTED", "REJECTED", "UNVERIFIED"]],
) -> dict:
    report = json.loads(pool_path.read_text(encoding="utf-8"))
    by_id = {candidate["candidate_id"]: candidate for candidate in report["candidates"]}
    unknown = sorted(set(decisions) - set(by_id))
    if unknown:
        raise ValueError(f"unknown candidates: {', '.join(unknown)}")
    for candidate_id, decision in decisions.items():
        by_id[candidate_id]["status"] = decision
    selected = [candidate for candidate in report["candidates"] if candidate["status"] == "SELECTED"]
    report["selected_highlights"] = selected
    pending = any(candidate["status"] == "UNVERIFIED" for candidate in report["candidates"])
    report["selection_status"] = "IN_PROGRESS" if pending else "COMPLETE"
    pool_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
