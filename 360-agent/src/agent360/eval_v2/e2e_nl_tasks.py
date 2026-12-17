"""AG-008: End-to-End Natural-Language Task Benchmark Suite.

Executes complete realistic natural-language user workflows covering:
1. Initial Delegate delivery (understand -> plan -> global optimize -> aesthetic critic)
2. Multi-turn semantic revision (``revise_task``: speed up, remove big rotation, keep daughter, deduplicate, 30s vertical)
3. Version undo / restore & incremental render DAG reuse
4. Standalone Discovery 2.0 (hidden moments, subject stories, visual search)
5. Personal Creative Memory isolation (unselected shots != negative preferences; task overrides isolated)
6. Pilot North-Star & acceptance receipt output!
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent360.comparison_review import ProposalComparisonStore
from agent360.creative_memory import PersonalCreativeMemoryStore
from agent360.discovery_v2 import build_discovery_v2_report
from agent360.eval_v2.pilot_eval import PilotTaskOutcome, build_pilot_evaluation_report
from agent360.fast_preview import execute_incremental_shot_renders
from agent360.qa.incremental import IncrementalRenderDAG
from agent360.revision_engine import apply_semantic_revision
from agent360.task_versions import TaskVersionStore
from agent360.v2.contracts import CandidateShotV2, EventPhaseV2, TimeRangeV2
from agent360.v2.recipes import (
    CropRecipe,
    QuaternionKeyframe,
    QuaternionTrajectory,
    TransformKeyframe,
    TransformTrajectory,
    ViewpointRecipe,
)

E2E_NL_SUITE_SCHEMA = "vidovo.e2e-nl-task-suite/1"


def _build_realistic_ski_family_pool() -> tuple[list[CandidateShotV2], list[dict[str, Any]]]:
    def _sp(
        sid: str,
        eid: str,
        ev_val: float,
        q_val: float,
        subjects: list[str],
        roles: list[str],
        cats: list[str],
        speed: float,
        scale: str,
        start_s: int,
        end_s: int,
    ) -> CandidateShotV2:
        vp = ViewpointRecipe(recipe_id=f"vp_{sid}", viewpoint_type="subject_view", hfov_deg=82.0)
        tr = QuaternionTrajectory(
            motion_id=f"q_{sid}",
            motion_type="follow",
            keyframes=[QuaternionKeyframe(media_time_ns=start_s * 1_000_000_000)],
            max_angular_speed_deg_s=speed,
        )
        return CandidateShotV2(
            shot_id=sid,
            asset_id="ski_360_01",
            projection_ref="assets/projections/ski_360_01.json",
            engine="SPATIAL",
            event_id=eid,
            source_range=TimeRangeV2(start_ns=start_s * 1_000_000_000, end_ns=end_s * 1_000_000_000),
            event_phases=[
                EventPhaseV2(phase="build_up", start_ns=start_s * 1_000_000_000, end_ns=(start_s + 1) * 1_000_000_000),
                EventPhaseV2(phase="peak", start_ns=(start_s + 1) * 1_000_000_000, end_ns=(end_s - 1) * 1_000_000_000),
            ],
            peak_time_ns=((start_s + end_s) // 2) * 1_000_000_000,
            event_value=ev_val,
            shot_quality=q_val,
            score_provenance=f"e2e_pool:{eid}",
            shot_roles=roles,  # type: ignore[arg-type]
            categories=cats,  # type: ignore[arg-type]
            subject_ids=subjects,
            shot_scale=scale,
            framing_recipe_ref=vp.recipe_id,
            motion_recipe_ref=tr.motion_id,
            framing_recipe=vp,
            motion_recipe=tr,
        )

    crop = CropRecipe(recipe_id="crop_daughter", strategy="STATIC_CROP")
    ptraj = TransformTrajectory(
        motion_id="ptraj_daughter",
        motion_type="PRESERVE",
        keyframes=[TransformKeyframe(media_time_ns=0, cx=0.5, cy=0.5, width=1.0, height=1.0)],
    )
    daughter_shot = CandidateShotV2(
        shot_id="shot_daughter_wave",
        asset_id="phone_family_01",
        projection_ref="assets/projections/phone_family_01.json",
        engine="PLANAR",
        event_id="ev_daughter_wave",
        source_range=TimeRangeV2(start_ns=0, end_ns=4_000_000_000),
        event_value=86.0,
        shot_quality=90.0,
        score_provenance="e2e_pool:ev_daughter_wave",
        shot_roles=["REACTION", "CLOSURE"],
        categories=["emotion", "memory"],
        subject_ids=["daughter"],
        shot_scale="CU",
        framing_recipe_ref=crop.recipe_id,
        motion_recipe_ref=ptraj.motion_id,
        framing_recipe=crop,
        motion_recipe=ptraj,
    )

    pool = [
        _sp("shot_ski_jump", "ev_ski_jump", 95.0, 91.0, ["skier"], ["HOOK", "PEAK", "ACTION"], ["action"], 72.0, "MS", 0, 5),
        _sp("shot_ski_carve_dup1", "ev_ski_carve", 83.0, 82.0, ["skier"], ["ACTION"], ["action"], 65.0, "MS", 6, 11),
        _sp("shot_ski_carve_dup2", "ev_ski_carve", 81.0, 80.0, ["skier"], ["ACTION"], ["action"], 60.0, "MS", 6, 11),
        _sp("shot_ridge_sunset", "ev_ridge_sunset", 88.0, 92.0, ["mountain"], ["ESTABLISHING", "CLOSURE"], ["visual"], 12.0, "EWS", 12, 18),
        daughter_shot,
    ]
    events_meta = [
        {
            "event_id": "ev_ski_jump",
            "start_ns": 0,
            "end_ns": 5_000_000_000,
            "what_happened": "Skier launches off crest",
            "subjects": ["skier"],
            "categories": ["action"],
            "six_dim_value": {"action_value": 0.96, "event_value": 0.92},
        },
        {
            "event_id": "ev_daughter_wave",
            "start_ns": 0,
            "end_ns": 4_000_000_000,
            "what_happened": "Daughter waving happily at the lift",
            "subjects": ["daughter"],
            "categories": ["emotion", "memory"],
            "is_off_axis": True,
            "direction_name": "back_right",
            "yaw_deg": 120.0,
            "six_dim_value": {"emotion_value": 0.95, "personal_value": 0.98},
        },
        {
            "event_id": "ev_ridge_sunset",
            "start_ns": 12_000_000_000,
            "end_ns": 18_000_000_000,
            "what_happened": "Calm alpine sunset reveal",
            "subjects": ["mountain"],
            "categories": ["visual", "scenery"],
            "six_dim_value": {"visual_value": 0.95},
        },
    ]
    return pool, events_meta


def run_e2e_natural_language_task_suite(workspace: Path) -> dict[str, Any]:
    """AG-008: Execute full multi-turn NL lifecycle and return verified task suite receipt."""
    workspace = Path(workspace).expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    pool, events_meta = _build_realistic_ski_family_pool()
    dag = IncrementalRenderDAG()

    # Step 1: Initial natural-language delivery (v1)
    v1 = apply_semantic_revision(
        workspace=workspace,
        instruction="帮我把滑雪和家庭素材剪成一个 15 秒的横屏精彩合集",
        candidate_pool=pool,
        base_output_config={"aspect_ratio": "16:9", "target_duration_seconds": 15},
    )
    v1_shots = [CandidateShotV2.model_validate(s) for s in TaskVersionStore(workspace).current()["state"]["shots"]]
    inc1 = execute_incremental_shot_renders(
        v1_shots,
        dag,
        renderer=lambda s: str(workspace / "renders" / f"{s.shot_id}.mp4"),
        output_config=v1["output_config"],
    )

    # Step 2: Complex multi-constraint NL revision (v2) — exact benchmark instruction from review!
    v2 = apply_semantic_revision(
        workspace=workspace,
        instruction="把刚才滑雪的视频剪得更有速度感，但不要有大幅旋转。保留我女儿挥手的画面，把其他重复的滑行镜头删掉，最后输出一个 30 秒的竖屏版本。",
        candidate_pool=pool,
        prior_render_nodes=dag._prior,
    )
    v2_state = TaskVersionStore(workspace).current()["state"]
    v2_shots = [CandidateShotV2.model_validate(s) for s in v2_state["shots"]]

    # Step 3: Undo -> Restore verification (AG-002)
    vstore = TaskVersionStore(workspace)
    undone = vstore.undo()
    restored = vstore.restore(v2["version_id"])
    diff = vstore.diff_versions(v1["version_id"], v2["version_id"])

    # Step 4: Discovery 2.0 standalone run (AG-003)
    discovery = build_discovery_v2_report(events_meta, scene_profile="family", query="daughter")

    # Step 5: Proposal comparison review (AG-005)
    comp_store = ProposalComparisonStore(workspace)
    comp = comp_store.build_for_events(events_meta, scene_profile="sports")
    first_ev = comp["events"]["ev_ski_jump"]
    picked_prop = first_ev["proposals"][-1]["proposal_id"]
    comp_store.select_proposal("ev_ski_jump", picked_prop, reviewer="founder")

    # Step 6: Personal Creative Memory isolation check (AG-004)
    mem = PersonalCreativeMemoryStore(workspace / "memory")
    mem.register_authorized_person("daughter_01", display_name="Daughter", relationship="family", user_authorized=True)
    mem.update_domain_preferences("editing_preferences", {"pace": "medium"})
    mem.set_task_override("task_e2e_01", {"editing": {"pace": "fast"}})
    mem.record_shot_decision(
        task_id="task_e2e_01",
        shot_id="shot_ski_carve_dup2",
        selected=False,
        objective_quality_score=80.0,
        explicit_long_term_dislike=False,
    )
    resolved_mem = mem.resolve_effective_profile("task_e2e_01")

    # Step 7: Pilot / North-Star receipt (EVAL-001)
    pilot = build_pilot_evaluation_report(
        pilot_name="e2e_nl_task_suite",
        outcomes=[
            PilotTaskOutcome(
                task_id="e2e_nl_01",
                asset_id="ski_family_mixed",
                engine="MIXED",
                critical_tech_failures=0,
            )
        ],
    )

    checks = {
        "v1_delivered": len(v1["selected_shot_ids"]) >= 2,
        "v2_vertical_30s_fast": (
            v2["output_config"]["aspect_ratio"] == "9:16"
            and v2["output_config"]["target_duration_seconds"] == 30
            and v2["output_config"]["pace"] == "fast"
        ),
        "v2_keeps_daughter": "shot_daughter_wave" in v2["selected_shot_ids"],
        "v2_clamps_rotation": all(
            (not isinstance(s.motion_recipe, QuaternionTrajectory))
            or s.motion_recipe.max_angular_speed_deg_s <= 28.0
            for s in v2_shots
        ),
        "v2_deduplicates_events": len({s.event_id for s in v2_shots}) == len(v2_shots),
        "undo_and_restore_ok": undone["version_id"] == "v1" and restored["version_id"] == "v2",
        "discovery_v2_found_hidden": len(discovery["hidden_moments"]) >= 1 and discovery["visual_search"]["hit_count"] >= 1,
        "memory_isolated": (
            resolved_mem["effective_editing"]["pace"] == "fast"
            and resolved_mem["long_term_memory"]["editing_preferences"]["pace"] == "medium"
            and len(resolved_mem["negative_preferences"]) == 0
        ),
        "incremental_dag_rendered": inc1["recomputed_count"] == len(v1_shots),
    }

    return {
        "schema": E2E_NL_SUITE_SCHEMA,
        "all_checks_passed": all(checks.values()),
        "checks": checks,
        "v1": v1,
        "v2": v2,
        "version_diff": diff,
        "pilot_receipt": pilot,
    }
