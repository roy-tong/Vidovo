"""AG-005: Four-Mode Workflow Contract & Proposal-Comparison Review Service.

Implements the four creative task paths (Discover / Reframe / Story / Direct)
and side-by-side cinematography proposal comparison so users choose creative directions
without turning Vidovo into a traditional frame-by-frame NLE clone.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from agent360.cinematography.candidate_selector import evaluate_and_rank_proposals
from agent360.cinematography.multi_angle import plan_multi_expression_proposals

WorkflowMode = Literal["discover", "reframe", "story", "direct"]

WORKFLOW_MODES: list[dict[str, Any]] = [
    {
        "mode": "discover",
        "title": "Discover — 精彩发现",
        "summary": "从素材中发现事件并导出选中片段，无需创建完整成片。",
        "primary_actions": ["discover_highlights", "discovery_v2"],
        "requires_manual_timeline": False,
        "legacy_aliases": [],
    },
    {
        "mode": "reframe",
        "title": "Reframe — 智能摄影",
        "summary": "围绕事件比较多个有证据支持的 Take，导出所选镜头或工程。",
        "primary_actions": ["compare_proposals", "record_freeview_trajectory"],
        "requires_manual_timeline": False,
        "legacy_aliases": ["export"],
    },
    {
        "mode": "story",
        "title": "Story — 故事成片",
        "summary": "根据素材或已批准分镜组织有证据支持的完整作品。",
        "primary_actions": ["submit_edit_job", "plan_from_storyboard"],
        "requires_manual_timeline": False,
        "legacy_aliases": ["delegate"],
    },
    {
        "mode": "direct",
        "title": "Direct — 导演式修改",
        "summary": "通过稳定镜头 ID、dry-run、版本、锁定和局部渲染持续修改作品。",
        "primary_actions": ["revise_task", "compare_proposals", "restore_version"],
        "requires_manual_timeline": False,
        "legacy_aliases": [],
    },
]

COMPARISON_SCHEMA = "vidovo.proposal-comparison/1"


class ProposalComparisonStore:
    """Persists side-by-side proposal options and user picks for a job workspace."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.path = self.workspace / "proposal_comparisons.json"

    def load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"schema": COMPARISON_SCHEMA, "events": {}, "updated_at": ""}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {"schema": COMPARISON_SCHEMA, "events": {}, "updated_at": ""}
        return data if isinstance(data, dict) else {"schema": COMPARISON_SCHEMA, "events": {}, "updated_at": ""}

    def _save(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload["updated_at"] = datetime.now(timezone.utc).isoformat()
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def build_for_events(
        self,
        events: Sequence[dict[str, Any]],
        *,
        scene_profile: str = "default",
        aspect_ratio: str = "16:9",
    ) -> dict[str, Any]:
        data = self.load()
        for idx, ev in enumerate(events):
            ev_id = str(ev.get("event_id") or f"ev_{idx + 1:03d}")
            start_ns = int(ev.get("start_ns", 0))
            end_ns = max(start_ns + 1_000_000_000, int(ev.get("end_ns", start_ns + 4_000_000_000)))
            primary_dir = tuple(float(v) for v in (ev.get("primary_direction_xyz") or (0.0, 0.0, 1.0)))
            proposals = plan_multi_expression_proposals(
                ev_id,
                primary_dir,  # type: ignore[arg-type]
                secondary_direction_xyz=tuple(ev["secondary_direction_xyz"]) if ev.get("secondary_direction_xyz") else None,
                environment_direction_xyz=tuple(ev["environment_direction_xyz"]) if ev.get("environment_direction_xyz") else None,
                pov_direction_xyz=tuple(ev["pov_direction_xyz"]) if ev.get("pov_direction_xyz") else None,
                reveal_direction_xyz=tuple(ev["reveal_direction_xyz"]) if ev.get("reveal_direction_xyz") else None,
                scene_profile=scene_profile,
                aspect_ratio=aspect_ratio,
            )
            ranked = evaluate_and_rank_proposals(
                proposals,
                start_ns,
                end_ns,
                scene_profile=scene_profile,
                aspect_ratio=aspect_ratio,
            )
            data["events"][ev_id] = {
                "event_id": ev_id,
                "description": ev.get("what_happened") or ev.get("description") or "",
                "selected_proposal_id": ranked["selected_proposal_id"],
                "proposals": [
                    {
                        "proposal_id": r["proposal_id"],
                        "expressive_style": r["expressive_style"],
                        "shot_scale": r["shot_scale"],
                        "angle_choice": r["angle_choice"],
                        "recommended_motion": r["recommended_motion"],
                        "composite_score": r["composite_score"],
                        "scores": r["scores"],
                        "preview_path": r["preview_path"],
                    }
                    for r in ranked["ranked_proposals"]
                ],
            }
        self._save(data)
        return data

    def select_proposal(self, event_id: str, proposal_id: str, *, reviewer: str = "user") -> dict[str, Any]:
        data = self.load()
        ev = data["events"].get(event_id)
        if ev is None:
            raise ValueError(f"unknown event_id: {event_id!r}")
        valid_ids = {p["proposal_id"] for p in ev.get("proposals") or []}
        if proposal_id not in valid_ids:
            raise ValueError(f"proposal_id {proposal_id!r} not found for event {event_id!r}")
        ev["selected_proposal_id"] = proposal_id
        ev["selected_by"] = reviewer
        ev["selected_at"] = datetime.now(timezone.utc).isoformat()
        self._save(data)
        return ev
