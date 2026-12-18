"""VID-174: Did a rework actually improve the rendered pixels?

Rework is only real when the re-rendered MP4 is better than the previous one
under the same pixel standard. This module compares two
``vidovo.post-render-visual-verification/1`` reports shot by shot: measured
defects resolved, persisting or newly introduced. A revision that adds a new
measured defect is a regression, not a wash; proxies never count as improvement
or regression on their own.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from agent360.qa.post_render_verifier import SequencePixelVerificationReport, verify_rendered_sequence_pixels

SCHEMA = "vidovo.rework-comparison/1"
_RANK = {"PASS": 0, "PASS_WITH_GAP": 1, "FAIL": 2}


def compare_pixel_reports(before: SequencePixelVerificationReport,
                          after: SequencePixelVerificationReport) -> Dict[str, Any]:
    before_by = {r.shot_id: r for r in before.shot_reports}
    after_by = {r.shot_id: r for r in after.shot_reports}
    shots: List[Dict[str, Any]] = []
    resolved = persisting = introduced = 0
    for shot_id in sorted(set(before_by) | set(after_by)):
        b = before_by.get(shot_id)
        a = after_by.get(shot_id)
        b_defects = set(b.measured_defects) if b else set()
        a_defects = set(a.measured_defects) if a else set()
        row = {
            "shot_id": shot_id,
            "before_verdict": b.verdict if b else "MISSING",
            "after_verdict": a.verdict if a else "MISSING",
            "resolved": sorted(b_defects - a_defects),
            "persisting": sorted(b_defects & a_defects),
            "introduced": sorted(a_defects - b_defects) if b else [],
        }
        resolved += len(row["resolved"])
        persisting += len(row["persisting"])
        introduced += len(row["introduced"])
        if b and a:
            row["verdict_change"] = "improved" if _RANK[a.verdict] < _RANK[b.verdict] \
                else "regressed" if _RANK[a.verdict] > _RANK[b.verdict] else "same"
        else:
            row["verdict_change"] = "added" if a else "removed"
        shots.append(row)

    regressions = [s["shot_id"] for s in shots if s["introduced"] or s.get("verdict_change") == "regressed"]
    improvements = [s["shot_id"] for s in shots if s["resolved"] or s.get("verdict_change") == "improved"]
    if introduced or _RANK[after.verdict] > _RANK[before.verdict]:
        status = "regressed"
    elif resolved or improvements or _RANK[after.verdict] < _RANK[before.verdict]:
        status = "improved"
    elif persisting:
        status = "unchanged_with_defects"
    else:
        status = "unchanged"
    return {
        "schema": SCHEMA,
        "status": status,
        "before_verdict": before.verdict,
        "after_verdict": after.verdict,
        "resolved_defects": resolved,
        "persisting_defects": persisting,
        "introduced_defects": introduced,
        "improved_shot_ids": improvements,
        "regressed_shot_ids": regressions,
        "shots": shots,
        "boundary": (
            "measured pixel defects only: proxies (edge/nadir risk) do not make a rework an improvement or a "
            "regression; editorial quality and user acceptance are judged separately"
        ),
    }


def compare_rendered_versions(before_shots: Sequence[Dict[str, Any]],
                              after_shots: Sequence[Dict[str, Any]],
                              *, candidates_by_id: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Verify both rendered versions with the same standard and compare them."""
    before = verify_rendered_sequence_pixels(before_shots, candidates_by_id=candidates_by_id)
    after = verify_rendered_sequence_pixels(after_shots, candidates_by_id=candidates_by_id)
    return dict(compare_pixel_reports(before, after), before_report=before.model_dump(mode="json", by_alias=True),
                after_report=after.model_dump(mode="json", by_alias=True))


def write_rework_comparison(renders_dir: Path, after: SequencePixelVerificationReport) -> Optional[Dict[str, Any]]:
    """Compare against the previous persisted pixel report, if one exists, and persist the result."""
    renders_dir = Path(renders_dir)
    previous_path = renders_dir / "pixel_verification.json"
    if not previous_path.is_file():
        return None
    try:
        previous = SequencePixelVerificationReport.model_validate(json.loads(previous_path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None
    comparison = compare_pixel_reports(previous, after)
    (renders_dir / "rework_comparison.json").write_text(
        json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return comparison


__all__ = ["SCHEMA", "compare_pixel_reports", "compare_rendered_versions", "write_rework_comparison"]
