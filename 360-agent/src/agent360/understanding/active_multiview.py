"""AI-005: Multi-View Active Perception on the 360° Sphere.

Combines low-cost 8-direction full-sphere scanning (6 horizon + zenith/nadir) with a budgeted
active perception loop that decides *where* (yaw, pitch, hfov) and *how densely* to inspect next
when uncertainty or off-axis activity is detected — lowering panoramic spatial miss rate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence

import numpy as np

from agent360.highlight.spatial_v2 import erp_uv_to_direction
from agent360.spatial.active import (
    ActivePerceptionDecision,
    ActivePerceptionResult,
    ActivePerceptionTask,
    ActiveProvider,
    run_active_perception,
)
from uep.vlm import CloudConsent, ModelCallBudget

SPHERE_EXPLORATION_DIRECTIONS: tuple[tuple[str, float, float, float], ...] = (
    ("front", 0.0, 0.0, 90.0),
    ("front_right", 60.0, 0.0, 90.0),
    ("back_right", 120.0, 0.0, 90.0),
    ("back", 180.0, 0.0, 90.0),
    ("back_left", -120.0, 0.0, 90.0),
    ("front_left", -60.0, 0.0, 90.0),
    ("zenith_up", 0.0, 55.0, 95.0),
    ("nadir_down", 0.0, -55.0, 95.0),
)


@dataclass(frozen=True)
class DirectionalActivitySignal:
    direction_name: str
    yaw_deg: float
    pitch_deg: float
    hfov_deg: float
    activity_score: float
    uncertainty_score: float
    is_off_axis: bool  # True when |yaw| >= 75 deg (outside typical forward view)


def scan_eight_directions_erp(
    prev_erp: np.ndarray,
    curr_erp: np.ndarray,
    *,
    primary_yaw_deg: float = 0.0,
) -> list[DirectionalActivitySignal]:
    """Low-cost 8-direction full-sphere energy & uncertainty scan on ERP frames."""
    h, w = curr_erp.shape[:2]
    diff = np.mean(np.abs(curr_erp.astype(np.float32) - prev_erp.astype(np.float32)), axis=2) / 255.0
    gray = (0.299 * curr_erp[:, :, 0] + 0.587 * curr_erp[:, :, 1] + 0.114 * curr_erp[:, :, 2]) / 255.0
    gx = np.abs(np.diff(gray, axis=1, append=gray[:, -1:]))
    gy = np.abs(np.diff(gray, axis=0, append=gray[-1:, :]))
    detail = gx + gy

    signals: list[DirectionalActivitySignal] = []
    for name, yaw, pitch, hfov in SPHERE_EXPLORATION_DIRECTIONS:
        u = ((yaw + 180.0) % 360.0) / 360.0
        v = max(0.05, min(0.95, 0.5 - pitch / 180.0))
        cx, cy = int(u * w), int(v * h)
        half_w = max(2, int(w * (hfov / 360.0) * 0.5))
        half_h = max(2, int(h * 0.20))
        y0, y1 = max(0, cy - half_h), min(h, cy + half_h)
        # Wrap horizontally across +/-180 deg seam!
        xs = [(cx + dx) % w for dx in range(-half_w, half_w + 1)]
        patch_diff = diff[y0:y1, :][:, xs]
        patch_detail = detail[y0:y1, :][:, xs]

        mot = float(np.mean(patch_diff)) if patch_diff.size else 0.0
        tex = float(np.mean(patch_detail)) if patch_detail.size else 0.0
        activity = min(1.0, round(mot * 5.0 + tex * 0.4, 4))
        # Uncertainty peaks in medium-activity regions (neither obviously empty nor saturated)
        uncertainty = round(min(1.0, max(0.0, 1.0 - abs(activity - 0.50) * 1.6)), 4)
        yaw_delta = abs(((yaw - primary_yaw_deg + 180.0) % 360.0) - 180.0)
        signals.append(
            DirectionalActivitySignal(
                direction_name=name,
                yaw_deg=yaw,
                pitch_deg=pitch,
                hfov_deg=hfov,
                activity_score=activity,
                uncertainty_score=uncertainty,
                is_off_axis=(yaw_delta >= 75.0 or abs(pitch) >= 40.0),
            )
        )
    return signals


def select_next_exploration_viewpoints(
    directional_signals: Sequence[DirectionalActivitySignal],
    *,
    already_inspected: Sequence[str] = (),
    top_k: int = 2,
    prefer_off_axis: bool = True,
) -> list[dict[str, Any]]:
    """Choose next (yaw, pitch, hfov, sampling_fps) viewpoints to minimize panoramic blind spots."""
    seen = set(already_inspected)
    ranked = sorted(
        (s for s in directional_signals if s.direction_name not in seen),
        key=lambda s: (
            s.activity_score * 0.55
            + s.uncertainty_score * 0.30
            + (0.15 if (prefer_off_axis and s.is_off_axis) else 0.0)
        ),
        reverse=True,
    )
    proposals: list[dict[str, Any]] = []
    for sig in ranked[:top_k]:
        # Adaptive temporal sampling: higher FPS when activity is high
        fps = 4.0 if sig.activity_score >= 0.45 else 2.0
        proposals.append(
            {
                "direction_name": sig.direction_name,
                "yaw_deg": sig.yaw_deg,
                "pitch_deg": sig.pitch_deg,
                "hfov_deg": sig.hfov_deg,
                "sample_fps": fps,
                "activity_score": sig.activity_score,
                "uncertainty_score": sig.uncertainty_score,
                "is_off_axis": sig.is_off_axis,
            }
        )
    return proposals


class MultiViewActiveExplorer:
    """AI-005: Active multi-view spherical exploration orchestrator honoring strict budgets."""

    def __init__(
        self,
        provider: Optional[ActiveProvider] = None,
        *,
        max_iterations: int = 3,
        min_improvement: float = 0.05,
        cloud_authorized: bool = False,
        cloud_consent: Optional[CloudConsent] = None,
    ) -> None:
        self.provider = provider
        self.max_iterations = max_iterations
        self.min_improvement = min_improvement
        self.cloud_authorized = cloud_authorized
        self.cloud_consent = cloud_consent

    def explore(
        self,
        *,
        candidate_id: str,
        asset_id: str,
        initial_evidence_refs: Sequence[str],
        directional_signals: Sequence[DirectionalActivitySignal],
        viewport_renderer: Optional[Callable[[dict[str, Any]], list[str]]] = None,
        budget: Optional[ModelCallBudget] = None,
    ) -> dict[str, Any]:
        inspected: list[str] = ["front"]
        explored_viewpoints: list[dict[str, Any]] = []

        def _builder(request: dict[str, Any]) -> list[str]:
            if request.get("direction_name"):
                next_vps = [request]
            else:
                next_vps = select_next_exploration_viewpoints(
                    directional_signals,
                    already_inspected=inspected,
                    top_k=2,
                )
            refs: list[str] = []
            for vp in next_vps:
                dname = str(vp.get("direction_name") or f"yaw_{vp.get('yaw_deg', 0)}")
                if dname not in inspected:
                    inspected.append(dname)
                explored_viewpoints.append(vp)
                if viewport_renderer is not None:
                    refs.extend(viewport_renderer(vp))
                else:
                    refs.append(f"viewport://{asset_id}/{candidate_id}/{dname}")
            return refs

        task = ActivePerceptionTask(
            candidate_id=candidate_id,
            asset_id=asset_id,
            evidence_refs=list(initial_evidence_refs),
            evidence_kind="frames",
            requires_cloud=(getattr(self.provider, "execution_location", "local") == "cloud"),
        )
        result: ActivePerceptionResult = run_active_perception(
            self.provider,
            task,
            _builder,
            max_iterations=self.max_iterations,
            min_improvement=self.min_improvement,
            model_call_budget=budget,
            cloud_authorized=self.cloud_authorized,
            cloud_consent=self.cloud_consent,
        )
        off_axis_hits = [
            s for s in directional_signals if s.is_off_axis and s.activity_score >= 0.25
        ]
        return {
            "schema": "vidovo.active-multiview/1",
            "candidate_id": candidate_id,
            "asset_id": asset_id,
            "result": result.model_dump(mode="json"),
            "inspected_directions": inspected,
            "explored_viewpoints": explored_viewpoints,
            "off_axis_discoveries": [
                {
                    "direction_name": s.direction_name,
                    "yaw_deg": s.yaw_deg,
                    "pitch_deg": s.pitch_deg,
                    "activity_score": s.activity_score,
                }
                for s in sorted(off_axis_hits, key=lambda item: item.activity_score, reverse=True)
            ],
        }
