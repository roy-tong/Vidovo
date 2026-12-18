"""VID-175 / VID-177 / VID-178: honest evaluation harnesses for director increment, subject visibility and render speed.

Each harness returns ``UNCHECKED`` until its real input exists. Synthetic corpora
and synthetic frames are labelled as such; none of these numbers is a
real-footage claim.
"""
from __future__ import annotations

import math
import time
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional, Sequence

import numpy as np


def evaluate_director_increment(cases: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """VID-175: compare the director's chosen shots with a host-agent baseline on the same pool.

    Each case supplies ``brief``, ``pool``, ``director_shots`` and ``host_shots``.
    Both sequences go through the same Film Critic; the increment is the MOS9
    and verdict difference. ``measured_synthetic`` means the cases came from the
    built corpus, not from real footage.
    """
    from agent360.qa.multi_level_critic import evaluate_film_critic_l4

    rows = []
    for case in cases:
        d = evaluate_film_critic_l4(case["director_shots"], case["brief"], candidate_pool=case["pool"])
        h = evaluate_film_critic_l4(case["host_shots"], case["brief"], candidate_pool=case["pool"])
        rows.append({
            "case_id": case.get("case_id", ""),
            "director_mos9": d.mos9.mean_mos, "host_mos9": h.mos9.mean_mos,
            "delta_mos9": round(d.mos9.mean_mos - h.mos9.mean_mos, 2),
            "director_verdict": d.verdict, "host_verdict": h.verdict,
        })
    deltas = [r["delta_mos9"] for r in rows]
    return {
        "schema": "vidovo.director-increment-eval/1",
        "status": "measured_synthetic" if rows else "UNCHECKED",
        "case_count": len(rows),
        "median_delta_mos9": round(median(deltas), 2) if deltas else None,
        "cases_improved": sum(1 for x in deltas if x > 0),
        "cases_regressed": sum(1 for x in deltas if x < 0),
        "rows": rows,
        "real_footage_status": "UNCHECKED",
        "boundary": (
            "synthetic corpus increment only; a real VLM provider and two-person Gold Set on real footage remain "
            "external gates"
        ),
    }


def evaluate_subject_visibility(observations: Optional[Sequence[Dict[str, Any]]]) -> Dict[str, Any]:
    """VID-177: per-shot subject visibility and occlusion from frame observations.

    ``observations`` are ``{"shot_id", "frame_ns", "subject_ids_visible", "subject_ids_expected",
    "occluded_ratio"}`` rows produced by a real detector on decoded frames. Without them
    the evaluation is UNCHECKED; it is never inferred from recipe parameters.
    """
    if not observations:
        return {"schema": "vidovo.subject-visibility-eval/1", "status": "UNCHECKED",
                "reason": "no frame observations; a real detector on real footage is required",
                "shots": [], "boundary": "recipe parameters cannot prove a subject is visible or occluded"}
    by_shot: Dict[str, List[Dict[str, Any]]] = {}
    for row in observations:
        by_shot.setdefault(str(row.get("shot_id")), []).append(row)
    shots = []
    for shot_id, rows in sorted(by_shot.items()):
        expected = {s for r in rows for s in (r.get("subject_ids_expected") or [])}
        visible_ratio = [
            len(set(r.get("subject_ids_visible") or []) & expected) / len(expected) if expected else None
            for r in rows
        ]
        seen = [x for x in visible_ratio if x is not None]
        occluded = sum(float(r.get("occluded_ratio") or 0.0) for r in rows) / len(rows)
        mean_visible = sum(seen) / len(seen) if seen else None
        shots.append({
            "shot_id": shot_id, "frames": len(rows), "expected_subjects": sorted(expected),
            "mean_visible_ratio": round(mean_visible, 3) if mean_visible is not None else None,
            "mean_occluded_ratio": round(occluded, 3),
            # A subject that disappears in any sampled frame is a lost subject,
            # even if it is visible at the start of the shot.
            "subject_lost": bool(seen and min(seen) < 0.5),
        })
    return {
        "schema": "vidovo.subject-visibility-eval/1",
        "status": "measured",
        "shots": shots,
        "shots_with_subject_lost": [s["shot_id"] for s in shots if s["subject_lost"]],
        "boundary": "visibility ratios describe the observed frames only; distortion and aesthetic quality are separate",
    }


def benchmark_reprojection_cache(frames: int = 16, *, repeats: int = 3, width: int = 320, height: int = 160) -> Dict[str, Any]:
    """VID-178: time cold vs warm reprojection through UEP's cache on synthetic frames.

    Numbers describe this machine on these frames; they are not a performance
    claim for long footage or GPU rendering.
    """
    from uep.reproject import clear_reprojection_caches, reprojection_cache_stats, render_projection

    clear_reprojection_caches()
    erp = np.zeros((height * 2, width * 2, 3), dtype=np.uint8)
    erp[::7, ::11] = 200  # texture so projection has work to do
    views = [(math.radians(60.0 + 6.0 * i), (1.0, 0.0, 0.0, 0.0), "panini") for i in range(frames)]
    cold = [_timed(render_projection, erp, width, height, hfov, q, projection=proj) for hfov, q, proj in views]
    warm = []
    for _ in range(repeats):
        warm.extend(_timed(render_projection, erp, width, height, hfov, q, projection=proj) for hfov, q, proj in views)
    stats = reprojection_cache_stats()
    return {
        "schema": "vidovo.render-perf/1",
        "status": "measured_synthetic_frames",
        "frame_count": frames,
        "cold_median_ms": round(median(cold) * 1000, 2),
        "warm_median_ms": round(median(warm) * 1000, 2),
        "speedup": round(median(cold) / median(warm), 2) if median(warm) > 0 else None,
        "cache_stats": stats if isinstance(stats, dict) else {"raw": str(stats)},
        "boundary": (
            "single-process CPU timing on synthetic frames; GPU, 10-minute and 1-hour footage benchmarks "
            "remain external gates"
        ),
    }


def _timed(fn, *args, **kwargs) -> float:
    started = time.perf_counter()
    fn(*args, **kwargs)
    return time.perf_counter() - started


__all__ = ["evaluate_director_increment", "evaluate_subject_visibility", "benchmark_reprojection_cache"]
