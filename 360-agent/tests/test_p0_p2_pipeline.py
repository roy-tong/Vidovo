"""Tests for Vidovo P0-P2 upgrades: visual dedup, clip window expansion, 6-view VLM pre-edit & gold bridge."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from agent360.editorial_benchmark import import_gold_review_package
from agent360.intent import parse_editing_intent
from agent360.jobs import OutputTarget
from agent360.selection import expand_short_signal_range, select_highlights
from agent360.spatial.critic import evaluate_perceptual_qa, evaluate_post_render_shot_critic
from agent360.spatial.graph import SpatialGraph
from agent360.spatial.planning import ShotIntent, build_shot_plan, compile_camera_trajectory
from agent360.vlm_editorial import (
    build_panoramic_contact_sheet,
    vlm_plan_candidate_direction,
    vlm_semantic_preflight_critic,
    yaw_pitch_deg_to_xyz,
)
from uep.vlm import CloudConsent, VLMJudgment, VLMTask, VLMTaskRouter


class _StubVLMProvider:
    name = "stub_vision"
    execution_location = "local"

    def __init__(self, scores: dict, narrative_role: str = "Reveal", event_type: str = "scenery_reveal"):
        self._scores = scores
        self._role = narrative_role
        self._event_type = event_type

    def analyze(self, task: VLMTask) -> VLMJudgment:
        return VLMJudgment(
            candidate_id=task.candidate_id,
            provider=self.name,
            model="stub-1",
            status="UNVERIFIED",
            event_type=self._event_type,
            narrative_role=self._role,
            rationale="Stub directional guidance",
            scores=self._scores,
            evidence_refs=task.evidence_refs,
        )


def _empty_graph() -> SpatialGraph:
    return SpatialGraph(
        graph_id="g1", graph_revision=1, asset_id="a1", source_asset_hash="a" * 64,
        time_map_version="t1", calibration_version="c1", analysis_recipe_version="v1",
        created_at="2026-12-11T00:00:00Z", objects=[],
    )


def test_visual_deduplication_and_short_signal_expansion():
    fp_road = [1.0, 0.0, 0.0, 0.0]
    fp_distinct = [0.0, 1.0, 0.0, 0.0]
    pool = {
        "source_duration_ns": 20_000_000_000,
        "candidates": [
            {"candidate_id": "c1", "source_range_ns": [2_000_000_000, 2_600_000_000], "signal_strength": 5.0, "visual_fingerprint": fp_road},
            {"candidate_id": "c2", "source_range_ns": [8_000_000_000, 8_600_000_000], "signal_strength": 4.5, "visual_fingerprint": fp_road},
            {"candidate_id": "c3", "source_range_ns": [14_000_000_000, 14_600_000_000], "signal_strength": 4.0, "visual_fingerprint": fp_distinct},
        ],
    }
    intent = parse_editing_intent("公路高光", {"max_shots": "3"}, OutputTarget(target_duration_seconds=30))
    selected = select_highlights(pool, intent, _empty_graph())
    kept_ids = [item["candidate_id"] for item in selected["selected_highlights"]]
    assert kept_ids == ["c1", "c3"]
    assert selected["selection_receipt"]["editorial_exclusions"]["c2"] == "VISUAL_DUPLICATE"
    # Sub-second 0.6s pulse expanded to watchable 3.6s clip window on 20s footage.
    for item in selected["selected_highlights"]:
        dur = item["source_range_ns"][1] - item["source_range_ns"][0]
        assert dur >= 3_000_000_000
        assert "raw_signal_range_ns" in item


def test_six_view_contact_sheet_and_vlm_pre_edit_and_preflight_critic(tmp_path):
    erp = np.zeros((160, 320, 3), dtype=np.uint8)
    erp[:80, :] = [100, 160, 230]
    erp[80:, :] = [70, 110, 60]
    sheet = build_panoramic_contact_sheet(erp, tmp_path / "sheet.jpg", tile_width=160, tile_height=90)
    assert sheet.is_file()

    router = VLMTaskRouter(
        provider=_StubVLMProvider(
            {"start_yaw_deg": 60.0, "start_pitch_deg": -10.0, "end_yaw_deg": 0.0, "end_pitch_deg": 0.0, "relevance_score": 4.8},
            narrative_role="Reveal",
        ),
        cloud_consent=CloudConsent(allowed_assets=["a1"], retention_policy="delete_after_task"),
    )
    dir_plan = vlm_plan_candidate_direction(
        router=router, asset_id="a1", candidate_id="c1",
        source_range_ns=(0, 4_000_000_000), contact_sheet_path=sheet,
    )
    assert dir_plan.status == "APPLIED"
    assert dir_plan.recommended_action == "Reveal"
    assert dir_plan.start_yaw_deg == 60.0
    xyz = yaw_pitch_deg_to_xyz(dir_plan.start_yaw_deg, dir_plan.start_pitch_deg or 0.0)
    assert abs(math.hypot(*xyz) - 1.0) < 1e-5

    critic_router = VLMTaskRouter(
        provider=_StubVLMProvider(
            {"horizon_tilted": 1.0, "occluded": 1.0, "suggested_yaw_delta_deg": -30.0},
            narrative_role="weak",
        )
    )
    preflight = vlm_semantic_preflight_critic(
        router=critic_router, asset_id="a1", shot_id="sh1",
        source_range_ns=(0, 4_000_000_000), derived_frame_paths=[sheet],
    )
    assert preflight.status == "REWORK_REQUIRED"
    assert preflight.horizon_tilted is True
    assert preflight.occluded is True
    assert preflight.suggested_yaw_delta_deg == -30.0


def test_perceptual_qa_flags_visibly_tilted_frame_and_triggers_critic_rework():
    h, w = 180, 320
    yy, xx = np.mgrid[0:h, 0:w]
    tilted_sky = (yy - h / 2.0) < math.tan(math.radians(40.0)) * (xx - w / 2.0)
    tilted_img = np.zeros((h, w, 3), dtype=np.uint8)
    tilted_img[tilted_sky] = [85, 165, 245]
    tilted_img[~tilted_sky] = [65, 135, 55]

    graph = _empty_graph()
    plan = build_shot_plan(
        graph, ShotIntent(target_subject="scene_anchor", camera_action="Static"),
        source_range_ns=(0, 2_000_000_000),
    )
    cam = compile_camera_trajectory(plan, graph)
    pqa = evaluate_perceptual_qa([tilted_img], cam, plan, graph)
    assert pqa["visual_horizon"]["status"] == "FAIL"
    assert pqa["status"] == "WARNING"
    assert any("horizon tilt" in w for w in pqa["warnings"])

    critic = evaluate_post_render_shot_critic(plan, {"technical": {"status": "PASS"}, "perceptual": pqa})
    assert critic["checks"]["visual_horizon_level"] is False
    assert critic["rework_route"] == "ADJUST_VIEWPOINT"
    assert critic["status"] == "FAIL"


def test_gold_review_package_bridge(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"shots": [{"shot_id": "s1"}]}), encoding="utf-8")
    (tmp_path / "adjudication.json").write_text(json.dumps({"status": "RESOLVED"}), encoding="utf-8")
    for idx, role in enumerate(("EXPERT", "TARGET_USER"), start=1):
        (tmp_path / f"reviewer-{idx}.json").write_text(
            json.dumps({
                "reviewer": f"human-{idx}",
                "reviewer_kind": "HUMAN",
                "role": role,
                "reviewed_at": "2026-12-11T00:00:00Z",
                "shots": [{"shot_id": "s1", "mos": 4}],
            }),
            encoding="utf-8",
        )
    bridged = import_gold_review_package(tmp_path)
    assert bridged["schema"] == "org.ovolab.vidovo.gold-review-bridge/1"
    assert bridged["ready_for_benchmark"] is True
    assert len(bridged["reviews"]) == 2


def test_confident_high_horizon_gap_triggers_rework():
    from agent360.spatial.planning import ShotIntent, build_shot_plan

    graph = _empty_graph()
    plan = build_shot_plan(
        graph,
        ShotIntent(target_subject="scene_anchor", camera_action="Static"),
        source_range_ns=(0, 2_000_000_000),
    )
    perceptual = {
        "status": "WARNING",
        "motion": {"status": "PASS"},
        "completeness": {"status": "PASS", "min_subject_completeness": 1.0},
        "visual_horizon": {
            "status": "PASS_WITH_GAP",
            "max_abs_tilt_deg": 73.22,
            "worst_tilt_deg": -73.22,
            "confidence": 0.5271,
        },
    }

    critic = evaluate_post_render_shot_critic(
        plan, {"technical": {"status": "PASS"}, "perceptual": perceptual}
    )

    assert critic["checks"]["visual_horizon_level"] is False
    assert critic["rework_route"] == "ADJUST_VIEWPOINT"
    assert critic["status"] == "FAIL"
