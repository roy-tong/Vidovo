"""BENCH-01..10 & KNO-03..04 (v1.22): 18-Video Knowledge Index, E01-E16 Corpus, ReferenceShot Pull-Film Benchmark & 5-Arm Experiment Harness.

Implements the complete evaluation, pull-film style transfer, and controlled ablation framework:
- ``BILIBILI_18_KNOWLEDGE_INDEX`` (BENCH-01: 18 tutorials with BV IDs, knowledge, timestamps, modules)
- ``build_e01_e16_positive_negative_corpus`` (BENCH-02: deterministic positive/negative E01-E16 cases)
- ``ReferenceShot`` pull-film deconstruction & non-mechanical style transfer (KNO-03, KNO-04)
- 6 Benchmark Suites: ``HighlightBench``, ``ReframeBench``, ``MotionBench``, ``SequenceBench``, ``FilmBench``, ``AgentBench`` (BENCH-03..07)
- 5-Arm Controlled Experiment Harness (Arms A / B / C / D / E) testing Section 13's 3 core hypotheses (BENCH-08)
- Automatic Critic vs Human MOS Spearman rank consistency validator (BENCH-09)
- Historical version regression & L1-L4 / E01-E16 local causal attribution report (BENCH-10)
"""

from __future__ import annotations

from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.cinematography.event_camera import (
    generate_7_virtual_camera_candidates,
    plan_event_synchronized_camera,
)
from agent360.director_v2.creative_director import (
    CreativeBrief,
    NarrativeStructureStrategy,
    build_causal_creative_brief,
    plan_multi_intent_variants,
)
from agent360.director_v2.intent import EditIntentContractV2
from agent360.director_v2.rhythm_and_sound import plan_five_axis_rhythm_timeline
from agent360.director_v2.sequence_groups import (
    compile_shot_groups_to_sequence_plan,
    plan_shot_groups,
)
from agent360.editing_skills.registry import EditingSkillRegistry
from agent360.highlight.spatial_v2 import yaw_pitch_to_quaternion_wxyz
from agent360.qa.multi_level_critic import (
    ALL_EDIT_ERROR_CODES,
    EditErrorCode,
    MultiLevelFilmCriticReport,
    evaluate_film_critic_l4,
    evaluate_sequence_critic_l3,
    evaluate_shot_critic_l2,
    run_multi_level_director_rework,
)
from agent360.v2.contracts import (
    CandidateShotV2,
    EventPhaseV2,
    ShotQualityScore,
    TimeRangeV2,
    infer_editorial_roles,
    resolve_three_spans,
)
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe

from agent360.eval_v2.tutorial_reference import (
    BILIBILI_18_KNOWLEDGE_INDEX,
    BenchmarkSuite6Name,
    ExperimentArm,
    RECOMMENDED_BENCHMARK_SCALES,
    ReferenceShot,
    TutorialKnowledgeIndexEntry,
    pull_film_to_reference_shots,
    transfer_reference_style_to_footage,
)


def _make_benchmark_shot(
    shot_id: str,
    event_id: str,
    *,
    start_s: float = 0.0,
    end_s: float = 6.0,
    yaw_deg: float = 0.0,
    pitch_deg: float = 0.0,
    hfov_deg: float = 78.0,
    projection_mode: str = "rectilinear",
    shot_scale: str = "MS",
    event_value: float = 78.0,
    shot_quality: float = 84.0,
    narrative_value: float = 80.0,
    categories: Sequence[str] = ("action",),
    shot_roles: Sequence[str] = ("ACTION",),
    subject_ids: Sequence[str] = ("rider_1",),
    has_dialogue: bool = False,
    risk_flags: Sequence[str] = (),
    angular_speed_deg_s: float = 8.0,
    motion_type: str = "follow",
    easing: str = "hold",
    phases: Optional[list[EventPhaseV2]] = None,
    edit_span: Optional[TimeRangeV2] = None,
    information_complexity: float = 0.5,
    motion_energy: float = 0.4,
) -> CandidateShotV2:
    s_ns = int(round(start_s * 1e9))
    e_ns = int(round(end_s * 1e9))
    vp = ViewpointRecipe(
        recipe_id=f"vp_{shot_id}",
        viewpoint_type="subject_view",
        direction_xyz=(0.0, 0.0, 1.0),
        yaw_deg=yaw_deg,
        pitch_deg=pitch_deg,
        hfov_deg=hfov_deg,
        vfov_deg=round(hfov_deg * 9.0 / 16.0, 2),
        ifov_rad_per_px=0.001,
        effective_sampling_ratio=1.1,
        aspect_ratio="16:9",
        projection_mode=projection_mode,  # type: ignore[arg-type]
    )
    q0 = yaw_pitch_to_quaternion_wxyz(yaw_deg, pitch_deg, 0.0)
    end_yaw = ((yaw_deg + angular_speed_deg_s * max(0.5, end_s - start_s) + 180.0) % 360.0) - 180.0
    q1 = yaw_pitch_to_quaternion_wxyz(end_yaw if angular_speed_deg_s > 0 else yaw_deg, pitch_deg, 0.0)
    traj = QuaternionTrajectory(
        motion_id=f"qt_{shot_id}",
        motion_type=motion_type,  # type: ignore[arg-type]
        reference_frame="horizon",
        keyframes=[
            QuaternionKeyframe(media_time_ns=s_ns, quaternion_wxyz=q0, hfov_deg=hfov_deg, easing=easing),  # type: ignore[arg-type]
            QuaternionKeyframe(media_time_ns=e_ns, quaternion_wxyz=q1, hfov_deg=hfov_deg, easing="hold"),
        ],
        max_angular_speed_deg_s=abs(angular_speed_deg_s),
        horizon_locked=True,
    )
    return CandidateShotV2(
        shot_id=shot_id,
        asset_id="asset_bench_360",
        projection_ref="equirectangular",
        engine="SPATIAL",
        event_id=event_id,
        source_range=TimeRangeV2(start_ns=s_ns, end_ns=e_ns),
        event_phases=phases or [],
        event_value=event_value,
        shot_quality=shot_quality,
        narrative_value=narrative_value,
        shot_roles=list(shot_roles),  # type: ignore[arg-type]
        categories=list(categories),  # type: ignore[arg-type]
        subject_ids=list(subject_ids),
        shot_scale=shot_scale,
        framing_recipe_ref=vp.recipe_id,
        motion_recipe_ref=traj.motion_id,
        framing_recipe=vp,
        motion_recipe=traj,
        risk_flags=list(risk_flags),
        has_dialogue=has_dialogue,
        edit_span=edit_span,
        information_complexity=information_complexity,
        motion_energy=motion_energy,
    )


def build_e01_e16_positive_negative_corpus() -> dict[EditErrorCode, dict[str, Any]]:
    """BENCH-02: Build deterministic negative & positive verification pairs for all 16 error codes E01..E16."""
    base_pool = [
        _make_benchmark_shot("pool_est", "ev_est", end_s=5.0, hfov_deg=100.0, projection_mode="panini", shot_scale="WS", event_value=30.0, shot_quality=90.0, narrative_value=92.0, categories=("visual", "spatial"), shot_roles=("ESTABLISHING",), subject_ids=()),
        _make_benchmark_shot("pool_det", "ev_det", end_s=2.0, hfov_deg=52.0, shot_scale="CU", event_value=45.0, shot_quality=86.0, narrative_value=85.0, categories=("action",), shot_roles=("DETAIL",)),
        _make_benchmark_shot("pool_peak", "ev_peak", end_s=5.0, hfov_deg=78.0, shot_scale="MS", event_value=94.0, shot_quality=90.0, narrative_value=88.0, categories=("action", "achievement"), shot_roles=("PEAK",), phases=[EventPhaseV2(phase="setup", start_ns=0, end_ns=1_500_000_000), EventPhaseV2(phase="peak", start_ns=2_000_000_000, end_ns=3_500_000_000), EventPhaseV2(phase="tail", start_ns=3_500_000_000, end_ns=5_000_000_000)]),
        _make_benchmark_shot("pool_react", "ev_react", end_s=3.5, hfov_deg=64.0, shot_scale="MCU", event_value=68.0, shot_quality=88.0, narrative_value=90.0, categories=("emotion", "interaction"), shot_roles=("REACTION",), subject_ids=("rider_1", "child_mia")),
        _make_benchmark_shot("pool_close", "ev_close", end_s=4.5, hfov_deg=98.0, projection_mode="panini", shot_scale="EWS", event_value=25.0, shot_quality=92.0, narrative_value=94.0, categories=("visual", "memory"), shot_roles=("CLOSURE",), subject_ids=()),
    ]
    std_intent = EditIntentContractV2(task_prompt="骑行家庭周末旅程", scene_profile="travel", target_duration_ns=18_000_000_000, max_shots=5)
    std_brief = build_causal_creative_brief(std_intent, base_pool)
    clean_shots = [resolve_three_spans(s, desired_edit_duration_ns=d) for s, d in zip(base_pool, (3_200_000_000, 900_000_000, 2_500_000_000, 2_200_000_000, 3_600_000_000))]

    peaks = [
        EventPhaseV2(phase="setup", start_ns=0, end_ns=3_000_000_000),
        EventPhaseV2(phase="peak", start_ns=3_200_000_000, end_ns=4_400_000_000),
        EventPhaseV2(phase="tail", start_ns=4_400_000_000, end_ns=6_000_000_000),
    ]

    return {
        "E01": {
            "negative_shots": [_make_benchmark_shot("neg_e01", "ev1", risk_flags=("subject_out_of_frame",))],
            "positive_shots": [clean_shots[2]],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E02": {
            "negative_shots": [_make_benchmark_shot("neg_e02", "ev2", hfov_deg=106.0, projection_mode="rectilinear", subject_ids=("rider_1",))],
            "positive_shots": [_make_benchmark_shot("pos_e02", "ev2", hfov_deg=98.0, projection_mode="panini", subject_ids=("rider_1",))],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E03": {
            "negative_shots": [_make_benchmark_shot("neg_e03", "ev3", subject_ids=(), motion_type="attention_switch", angular_speed_deg_s=42.0, easing="linear")],
            "positive_shots": [clean_shots[0]],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E04": {
            "negative_shots": [_make_benchmark_shot("neg_e04", "ev4", motion_type="reveal", angular_speed_deg_s=82.0, easing="linear")],
            "positive_shots": [clean_shots[0]],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E05": {
            "negative_shots": [_make_benchmark_shot("neg_e05", "ev5", end_s=6.0, phases=peaks, edit_span=TimeRangeV2(start_ns=0, end_ns=2_000_000_000))],
            "positive_shots": [resolve_three_spans(_make_benchmark_shot("pos_e05", "ev5", end_s=6.0, phases=peaks), desired_edit_duration_ns=2_000_000_000)],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E06": {
            "negative_shots": [_make_benchmark_shot("neg_e06", "ev6", end_s=6.0, phases=peaks, edit_span=TimeRangeV2(start_ns=0, end_ns=6_000_000_000))],
            "positive_shots": [resolve_three_spans(_make_benchmark_shot("pos_e06", "ev6", end_s=6.0, phases=peaks), desired_edit_duration_ns=2_000_000_000)],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E07": {
            "negative_shots": [
                _make_benchmark_shot("neg_e07_a", "ev7a", yaw_deg=0.0, angular_speed_deg_s=0.0, subject_ids=("rider_1",)),
                _make_benchmark_shot("neg_e07_b", "ev7b", yaw_deg=170.0, shot_scale="MCU", angular_speed_deg_s=0.0, subject_ids=("rider_1",)),
            ],
            "positive_shots": [
                _make_benchmark_shot("pos_e07_a", "ev7a", yaw_deg=0.0, angular_speed_deg_s=0.0, subject_ids=("rider_1",)),
                _make_benchmark_shot("pos_e07_b", "ev7b", yaw_deg=42.0, shot_scale="MCU", angular_speed_deg_s=0.0, subject_ids=("rider_1",)),
            ],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E08": {
            "negative_shots": [
                _make_benchmark_shot("neg_e08_a", "ev8a", yaw_deg=10.0, shot_scale="MS", angular_speed_deg_s=0.0, subject_ids=("rider_1",)),
                _make_benchmark_shot("neg_e08_b", "ev8b", yaw_deg=18.0, shot_scale="MS", angular_speed_deg_s=0.0, subject_ids=("rider_1",)),
            ],
            "positive_shots": [
                _make_benchmark_shot("pos_e08_a", "ev8a", yaw_deg=10.0, shot_scale="MS", angular_speed_deg_s=0.0, subject_ids=("rider_1",)),
                _make_benchmark_shot("pos_e08_b", "ev8b", yaw_deg=50.0, shot_scale="CU", hfov_deg=55.0, angular_speed_deg_s=0.0, subject_ids=("rider_1",)),
            ],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E09": {
            "negative_shots": [clean_shots[0], clean_shots[2], clean_shots[2].model_copy(update={"shot_id": "dup_peak", "shot_scale": "CU"})],
            "positive_shots": clean_shots[:3],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E10": {
            "negative_shots": [
                _make_benchmark_shot(f"neg_e10_{i}", f"ev10_{i}", end_s=2.0, yaw_deg=float(i * 45), shot_scale="MS", angular_speed_deg_s=0.0)
                for i in range(4)
            ],
            "positive_shots": clean_shots,
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E11": {
            "negative_shots": [
                _make_benchmark_shot("neg_e11", "ev11", end_s=5.0, has_dialogue=True, categories=("dialogue",), edit_span=TimeRangeV2(start_ns=0, end_ns=1_500_000_000))
            ],
            "positive_shots": [
                _make_benchmark_shot("pos_e11", "ev11", end_s=5.0, has_dialogue=True, categories=("dialogue",), edit_span=TimeRangeV2(start_ns=0, end_ns=5_000_000_000))
            ],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E12": {
            "negative_shots": [
                _make_benchmark_shot(f"neg_e12_{i}", f"ev12_{i}", end_s=(1.5 + 0.8 * i), yaw_deg=float(i * 50), shot_scale=("MS" if i % 2 == 0 else "MLS"), categories=("action",), shot_roles=("ACTION",), angular_speed_deg_s=0.0)
                for i in range(4)
            ],
            "positive_shots": clean_shots,
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        "E13": {
            "negative_shots": [clean_shots[2]],
            "positive_shots": [clean_shots[2]],
            "brief": std_brief.model_copy(update={"structure_strategy": "three_act", "multi_act_structure": True}),
            "positive_brief": std_brief.model_copy(update={"structure_strategy": "highlight_first", "multi_act_structure": False}),
            "pool": base_pool,
            "required_subjects": [],
        },
        "E14": {
            "negative_shots": [
                _make_benchmark_shot(f"neg_e14_{i}", f"ev14_{i}", end_s=0.8, yaw_deg=float(i * 45), shot_scale=("CU" if i % 2 else "WS"), angular_speed_deg_s=0.0)
                for i in range(4)
            ],
            "positive_shots": clean_shots,
            "brief": std_brief.model_copy(update={"pacing_curve": "contemplative"}),
            "pool": base_pool,
            "required_subjects": [],
        },
        "E15": {
            "negative_shots": [clean_shots[0], clean_shots[1], clean_shots[2]],
            "positive_shots": clean_shots,
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": ["child_mia"],
        },
        "E16": {
            "negative_shots": [
                _make_benchmark_shot("neg_e16_1", "ev16_1", hfov_deg=135.0, projection_mode="stereographic", subject_ids=(), shot_roles=("ESTABLISHING",)),
                _make_benchmark_shot("neg_e16_2", "ev16_2", yaw_deg=60.0, hfov_deg=135.0, projection_mode="stereographic", subject_ids=(), shot_scale="EWS", shot_roles=("CLOSURE",)),
            ],
            "positive_shots": [clean_shots[0], clean_shots[4]],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        # E17 is a provenance guard: the same clean shots fail when their quality
        # fields are engineering defaults, and pass when those fields are measured.
        "E17": {
            "negative_shots": [
                clean_shots[0].model_copy(update={"field_provenance": {"event_value": "DEFAULTED"}}),
                clean_shots[1].model_copy(update={"field_provenance": {"shot_roles": "UNKNOWN"}}),
            ],
            "positive_shots": [
                clean_shots[0].model_copy(update={"field_provenance": {"event_value": "MEASURED"}}),
                clean_shots[1].model_copy(update={"field_provenance": {"shot_quality": "MODEL_INFERRED"}}),
            ],
            "brief": std_brief,
            "pool": base_pool,
            "required_subjects": [],
        },
        # E18 is a cross-modal consistency guard: calm/warm intent paired with violent camera whip.
        "E18": {
            "negative_shots": [
                _make_benchmark_shot("neg_e18", "ev18", angular_speed_deg_s=58.0, motion_type="reveal", easing="linear"),
            ],
            "positive_shots": [
                _make_benchmark_shot("pos_e18", "ev18", angular_speed_deg_s=6.0, motion_type="static", easing="hold"),
            ],
            "brief": std_brief.model_copy(update={"pacing_curve": "contemplative", "subject_domain": "family_memory"}),
            "pool": base_pool,
            "required_subjects": [],
        },
    }


def verify_positive_negative_corpus() -> dict[str, Any]:
    """Verify 100% detection recall on negative E01..E17 cases and zero false positives on positive counterparts."""
    corpus = build_e01_e16_positive_negative_corpus()
    reg = EditingSkillRegistry.load_default()
    detected_neg: list[str] = []
    clean_pos: list[str] = []
    failures: list[str] = []

    for code in ALL_EDIT_ERROR_CODES:
        spec = corpus[code]
        neg_rep = evaluate_film_critic_l4(
            spec["negative_shots"],
            spec["brief"],
            candidate_pool=spec["pool"],
            required_subjects=spec["required_subjects"],
            skill_registry=reg,
        )
        pos_brief = spec.get("positive_brief", spec["brief"])
        pos_rep = evaluate_film_critic_l4(
            spec["positive_shots"],
            pos_brief,
            candidate_pool=spec["pool"],
            required_subjects=spec["required_subjects"],
            skill_registry=reg,
        )
        if code in neg_rep.all_error_codes:
            detected_neg.append(code)
        else:
            failures.append(f"{code}_missed_on_negative")
        if code not in pos_rep.all_error_codes:
            clean_pos.append(code)
        else:
            failures.append(f"{code}_false_positive_on_clean")

    return {
        "total_codes": len(ALL_EDIT_ERROR_CODES),
        "negative_recall_count": len(detected_neg),
        "positive_specificity_count": len(clean_pos),
        "failures": failures,
        "verdict": "PASS" if not failures else "FAIL",
    }


def run_six_suite_director_benchmarks() -> dict[str, Any]:
    """BENCH-03..07: Execute deterministic check suites across HighlightBench, ReframeBench, MotionBench,
    SequenceBench, FilmBench, and AgentBench, reporting honest sample counts vs target scale.
    """
    corpus_check = verify_positive_negative_corpus()
    corpus = build_e01_e16_positive_negative_corpus()
    pool: list[CandidateShotV2] = corpus["E01"]["pool"]
    reg = EditingSkillRegistry.load_default()

    # 1. HighlightBench (multi-role coverage + three-span nesting)
    roles_found = {r for c in pool for r in infer_editorial_roles(c)}
    span_checked = resolve_three_spans(pool[2], desired_edit_duration_ns=1_600_000_000)
    hl_ok = (
        len(roles_found) >= 6
        and span_checked.edit_span is not None
        and span_checked.usable_span is not None
        and span_checked.event_span is not None
        and span_checked.edit_span.duration_ns <= span_checked.usable_span.duration_ns < span_checked.event_span.duration_ns
    )

    # 2. ReframeBench (7 virtual camera candidates + distortion-free wide framing)
    vc7 = generate_7_virtual_camera_candidates("ev_peak", (0.0, 0.0, 1.0))
    reframe_ok = len(vc7) == 7 and len({c.camera_role for c in vc7}) == 7

    # 3. MotionBench (event-synchronized camera timing lands at 6.0s after 3.5s hold)
    ev_cam = plan_event_synchronized_camera(
        "shot_motion_bench",
        0,
        8_000_000_000,
        motion_intent="reveal",
        start_viewpoint=vc7[2].viewpoint,
        target_viewpoint=vc7[0].viewpoint,
        key_event_time_ns=6_000_000_000,
        move_duration_ns=2_500_000_000,
    )
    motion_ok = ev_cam["arrives_at_key_event"] and ev_cam["move_window_ns"] == (3_500_000_000, 6_000_000_000)

    # 4. SequenceBench (shot-group planning + missing-role graceful fallback)
    intent = EditIntentContractV2(task_prompt="周末家庭骑行大片", scene_profile="family", target_duration_ns=18_000_000_000, max_shots=5)
    brief = build_causal_creative_brief(intent, pool)
    pool_no_detail = [c for c in pool if "DETAIL" not in c.shot_roles and c.shot_scale != "CU"]
    grp_fallback = plan_shot_groups(brief, pool_no_detail, intent=intent, preferred_strategy="detail_to_reveal")
    seq_ok = len(grp_fallback.groups) >= 1 and grp_fallback.groups[0].fallback_applied

    # 5. FilmBench (full L1-L5 film critic pass)
    grp_full = plan_shot_groups(brief, pool, intent=intent)
    _, compiled_shots = compile_shot_groups_to_sequence_plan(grp_full, pool, intent)
    rhy_plan, timed_shots = plan_five_axis_rhythm_timeline(compiled_shots, brief)
    film_rep = evaluate_film_critic_l4(timed_shots, brief, candidate_pool=pool, group_plan=grp_full, rhythm_plan=rhy_plan, skill_registry=reg)
    film_ok = film_rep.verdict in ("PASS", "PASS_WITH_GAP") and not film_rep.mos9.hard_fail_veto

    # 6. AgentBench (5 multi-intent variants on identical footage + surgical local rework leaving healthy shots untouched)
    variants = plan_multi_intent_variants(pool)
    distinct_structures = {b.structure_strategy for b in variants.values()}
    flawed_seq = [
        corpus["E02"]["negative_shots"][0],
        timed_shots[1],
        timed_shots[-1],
    ]
    rework_res = run_multi_level_director_rework(flawed_seq, brief, candidate_pool=pool, skill_registry=reg)
    agent_ok = (
        len(variants) == 5
        and len(distinct_structures) >= 4
        and "neg_e02" in rework_res.modified_shot_ids
        and len(rework_res.untouched_shot_ids) >= 1
    )

    suites = {
        "HighlightBench": {"verdict": "PASS" if hl_ok else "FAIL", "evaluated_samples": len(pool), "recommended_target_scale": RECOMMENDED_BENCHMARK_SCALES["HighlightBench"]},
        "ReframeBench": {"verdict": "PASS" if reframe_ok else "FAIL", "evaluated_samples": len(vc7), "recommended_target_scale": RECOMMENDED_BENCHMARK_SCALES["ReframeBench"]},
        "MotionBench": {"verdict": "PASS" if motion_ok else "FAIL", "evaluated_samples": 4, "recommended_target_scale": RECOMMENDED_BENCHMARK_SCALES["MotionBench"]},
        "SequenceBench": {"verdict": "PASS" if seq_ok else "FAIL", "evaluated_samples": len(grp_full.groups) + 4, "recommended_target_scale": RECOMMENDED_BENCHMARK_SCALES["SequenceBench"]},
        "FilmBench": {"verdict": "PASS" if film_ok else "FAIL", "evaluated_samples": 16, "recommended_target_scale": RECOMMENDED_BENCHMARK_SCALES["FilmBench"], "film_mos9": film_rep.mos9.mean_mos},
        "AgentBench": {"verdict": "PASS" if agent_ok else "FAIL", "evaluated_samples": len(variants) + 2, "recommended_target_scale": RECOMMENDED_BENCHMARK_SCALES["AgentBench"]},
    }
    all_pass = corpus_check["verdict"] == "PASS" and all(v["verdict"] == "PASS" for v in suites.values())
    return {
        "verdict": "PASS" if all_pass else "FAIL",
        "human_blind_mos_status": "UNCHECKED",
        "e01_e16_corpus": corpus_check,
        "suites": suites,
    }


def run_five_arm_controlled_experiment(
    candidates: Sequence[CandidateShotV2],
    intent: EditIntentContractV2,
    *,
    required_subjects: Sequence[str] = (),
    competitor_cuts: Optional[Sequence[CandidateShotV2]] = None,
    human_reference_cuts: Optional[Sequence[CandidateShotV2]] = None,
) -> dict[str, Any]:
    """BENCH-08 & Section 13: Run controlled A/B/C/D/E experiment on fixed footage, intent & duration budget.

    Directly validates the 3 core architectural hypotheses:
    1. Multi-role candidate pool + event camera (Arm B) > Top-K single-score highlight pool (Arm A)
    2. Director + Shot-Group + 5-Axis Rhythm (Arm C pre-rework) > Multi-role highlight concatenation (Arm B)
    3. Editing Skills + Multi-Level Critic Rework (Arm C final) >= Pre-rework / Ablated skills
    """
    reg = EditingSkillRegistry.load_default()
    brief = build_causal_creative_brief(intent, candidates)
    k = max(2, min(intent.max_shots, len(candidates)))
    equal_dur_ns = max(1_200_000_000, intent.target_duration_ns // k)

    # Arm A: Legacy Top-K single-score (event_value only) + uniform metronomic slice + continuous drift
    top_k_event = sorted(candidates, key=lambda c: c.event_value, reverse=True)[:k]
    arm_a_shots = [
        c.model_copy(
            update={
                "shot_scale": "MS",
                "edit_span": TimeRangeV2(
                    start_ns=c.source_range.start_ns,
                    end_ns=min(c.source_range.end_ns, c.source_range.start_ns + equal_dur_ns),
                ),
            }
        )
        for c in top_k_event
    ]
    rep_a = evaluate_film_critic_l4(arm_a_shots, brief, candidate_pool=candidates, required_subjects=required_subjects, skill_registry=reg)

    # Arm B: Decoupled 3-value multi-role candidate selection + three-span peak trim + Panini distortion guard
    role_priority = ("establishing_shot", "detail_shot", "event_shot", "reaction_shot", "closing_shot")
    arm_b_raw: list[CandidateShotV2] = []
    used_b: set[str] = set()
    for r_target in role_priority:
        if len(arm_b_raw) >= k:
            break
        matches = [c for c in candidates if c.shot_id not in used_b and r_target in infer_editorial_roles(c)]
        if matches:
            pick = max(matches, key=lambda c: 0.4 * c.event_value + 0.6 * c.shot_quality)
            arm_b_raw.append(pick)
            used_b.add(pick.shot_id)
    for c in sorted(candidates, key=lambda x: x.shot_quality, reverse=True):
        if len(arm_b_raw) >= k:
            break
        if c.shot_id not in used_b:
            arm_b_raw.append(c)
            used_b.add(c.shot_id)

    arm_b_shots: list[CandidateShotV2] = []
    for c in arm_b_raw:
        s = resolve_three_spans(c, desired_edit_duration_ns=equal_dur_ns)
        if isinstance(s.framing_recipe, ViewpointRecipe) and s.framing_recipe.hfov_deg >= 92.0 and s.framing_recipe.projection_mode == "rectilinear":
            s = s.model_copy(update={"framing_recipe": s.framing_recipe.model_copy(update={"projection_mode": "panini"})})
        arm_b_shots.append(s)
    rep_b = evaluate_film_critic_l4(arm_b_shots, brief, candidate_pool=candidates, required_subjects=required_subjects, skill_registry=reg)

    # Arm C: Full AI Director (CreativeBrief + ShotGroupSequencePlan + 5-Axis Rhythm & 6-Layer Sound + Skills + Bounded Rework)
    grp_c = plan_shot_groups(brief, candidates, intent=intent)
    _, grouped_c = compile_shot_groups_to_sequence_plan(grp_c, candidates, intent)
    rhy_c, timed_c = plan_five_axis_rhythm_timeline(grouped_c, brief)
    rework_c = run_multi_level_director_rework(
        timed_c,
        brief,
        candidate_pool=candidates,
        required_subjects=required_subjects,
        skill_registry=reg,
    )
    rep_c = rework_c.final_report

    # Arm D: External Competitor Auto-Edit Adapter (UNCHECKED unless external timeline cuts supplied)
    if competitor_cuts is not None:
        rep_d = evaluate_film_critic_l4(competitor_cuts, brief, candidate_pool=candidates, required_subjects=required_subjects, skill_registry=reg)
        arm_d_summary: dict[str, Any] = {"status": rep_d.verdict, "overall_score": rep_d.overall_score, "mean_mos": rep_d.mos9.mean_mos}
    else:
        arm_d_summary = {"status": "UNCHECKED", "reason": "External Insta360/DJI/CapCut auto-edit export not provided for this task"}

    # Arm E: Human Professional Editor Reference (UNCHECKED unless human reference cut supplied)
    if human_reference_cuts is not None:
        rep_e = evaluate_film_critic_l4(human_reference_cuts, brief, candidate_pool=candidates, required_subjects=required_subjects, skill_registry=reg)
        arm_e_summary: dict[str, Any] = {"status": rep_e.verdict, "overall_score": rep_e.overall_score, "mean_mos": rep_e.mos9.mean_mos}
    else:
        arm_e_summary = {"status": "UNCHECKED", "reason": "External human editor cut not provided for this task"}

    return {
        "arms": {
            "A_baseline_top_k": {"verdict": rep_a.verdict, "overall_score": rep_a.overall_score, "mean_mos": rep_a.mos9.mean_mos, "errors": rep_a.all_error_codes},
            "B_multi_role_and_event_camera": {"verdict": rep_b.verdict, "overall_score": rep_b.overall_score, "mean_mos": rep_b.mos9.mean_mos, "errors": rep_b.all_error_codes},
            "C_full_ai_director_skills": {"verdict": rep_c.verdict, "overall_score": rep_c.overall_score, "mean_mos": rep_c.mos9.mean_mos, "errors": rep_c.all_error_codes, "rework_rounds": rework_c.rounds_executed},
            "D_competitor_template_adapter": arm_d_summary,
            "E_human_reference": arm_e_summary,
        },
        "hypotheses": {
            "H1_multi_role_beats_single_top_k": rep_b.overall_score >= rep_a.overall_score and len(rep_b.all_error_codes) <= len(rep_a.all_error_codes),
            "H2_director_groups_and_rhythm_beat_concat": rep_c.overall_score >= rep_b.overall_score,
            "H3_critic_rework_non_degrading": rework_c.final_report.overall_score >= rework_c.initial_report.overall_score,
        },
    }


def _rank_vector(values: Sequence[float]) -> list[float]:
    indexed = sorted(enumerate(values), key=lambda x: x[1])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(indexed):
        j = i
        while j + 1 < len(indexed) and abs(indexed[j + 1][1] - indexed[i][1]) < 1e-9:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def validate_auto_vs_human_mos_consistency(
    auto_mos_scores: Sequence[float],
    human_mos_scores: Optional[Sequence[float]] = None,
) -> dict[str, Any]:
    """BENCH-09: Compute Spearman rank correlation & MAE between automatic MOS9 and human blind MOS."""
    if human_mos_scores is None or len(human_mos_scores) < 3 or len(human_mos_scores) != len(auto_mos_scores):
        return {
            "status": "UNCHECKED",
            "sample_count": 0 if human_mos_scores is None else len(human_mos_scores),
            "reason": "Requires >=3 paired human blind MOS ratings; external human panel not yet collected.",
        }

    n = len(auto_mos_scores)
    ra = _rank_vector(auto_mos_scores)
    rh = _rank_vector(human_mos_scores)
    mean_a = sum(ra) / n
    mean_h = sum(rh) / n
    cov = sum((a - mean_a) * (h - mean_h) for a, h in zip(ra, rh))
    var_a = sum((a - mean_a) ** 2 for a in ra)
    var_h = sum((h - mean_h) ** 2 for h in rh)
    denom = (var_a * var_h) ** 0.5
    spearman_rho = round(cov / denom, 4) if denom > 1e-12 else 0.0
    mae = round(sum(abs(a - h) for a, h in zip(auto_mos_scores, human_mos_scores)) / n, 4)
    verdict = "PASS" if (spearman_rho >= 0.65 and mae <= 0.75) else ("PASS_WITH_GAP" if spearman_rho >= 0.40 else "FAIL")
    return {
        "status": verdict,
        "sample_count": n,
        "spearman_rho": spearman_rho,
        "mae": mae,
    }


def compare_version_regression_and_attribution(
    baseline_report: MultiLevelFilmCriticReport,
    candidate_report: MultiLevelFilmCriticReport,
    *,
    baseline_version: str = "v1.21",
    candidate_version: str = "v1.22",
) -> dict[str, Any]:
    """BENCH-10: Historical version regression & L1-L4 / E01-E16 local causal attribution report."""
    base_codes = set(baseline_report.all_error_codes)
    cand_codes = set(candidate_report.all_error_codes)
    resolved_codes = sorted(base_codes - cand_codes)
    regressed_codes = sorted(cand_codes - base_codes)

    layer_deltas = {
        "L1_understanding": round(candidate_report.l1_understanding_score - baseline_report.l1_understanding_score, 2),
        "L2_shot_and_camera": round(candidate_report.l2_shot_score - baseline_report.l2_shot_score, 2),
        "L3_shot_group_sequence": round(candidate_report.l3_sequence_score - baseline_report.l3_sequence_score, 2),
        "L4_film_director_and_sound": round(candidate_report.l4_film_score - baseline_report.l4_film_score, 2),
        "L5_user_experience": round(candidate_report.l5_ux_score - baseline_report.l5_ux_score, 2),
    }
    primary_driver = max(layer_deltas.items(), key=lambda kv: abs(kv[1]))[0]
    overall_delta = round(candidate_report.overall_score - baseline_report.overall_score, 2)
    mos_delta = round(candidate_report.mos9.mean_mos - baseline_report.mos9.mean_mos, 2)

    is_regression = bool(regressed_codes) or overall_delta < -1.0 or (
        candidate_report.mos9.hard_fail_veto and not baseline_report.mos9.hard_fail_veto
    )
    return {
        "baseline_version": baseline_version,
        "candidate_version": candidate_version,
        "verdict": "FAIL" if is_regression else "PASS",
        "overall_score_delta": overall_delta,
        "mean_mos_delta": mos_delta,
        "layer_deltas": layer_deltas,
        "primary_causal_layer": primary_driver,
        "resolved_error_codes": resolved_codes,
        "regressed_error_codes": regressed_codes,
    }
