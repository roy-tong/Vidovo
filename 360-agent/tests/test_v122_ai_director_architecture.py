"""Comprehensive verification suite for Vidovo v1.22 AI Director & Editor Architecture (52-ticket blueprint)."""

from __future__ import annotations

import json
import math
from pathlib import Path
import struct
import wave

import pytest
from typer.testing import CliRunner

from agent360.cinematography import (
    FreeViewSample,
    PHYSICS_BOUNDARY_NOTE,
    SCENE_CINEMATOGRAPHY_POLICIES,
    compile_freeview_recording,
    generate_7_virtual_camera_candidates,
    plan_event_synchronized_camera,
    select_motion_curve,
)
from agent360.cli import app
from agent360.director_v2 import (
    ALL_SHOT_GROUP_STRATEGIES,
    ALL_SOUND_LAYERS,
    EditIntentContractV2,
    build_causal_creative_brief,
    compile_shot_groups_to_sequence_plan,
    detect_music_sections,
    plan_five_axis_rhythm_timeline,
    plan_multi_intent_variants,
    plan_shot_groups,
)
from agent360.editing_skills import (
    ALL_EDITING_SKILL_CATEGORIES,
    EditingSkillRegistry,
)
from agent360.eval_v2 import (
    BILIBILI_18_KNOWLEDGE_INDEX,
    build_e01_e16_positive_negative_corpus,
    compare_version_regression_and_attribution,
    pull_film_to_reference_shots,
    run_five_arm_controlled_experiment,
    run_six_suite_director_benchmarks,
    transfer_reference_style_to_footage,
    validate_auto_vs_human_mos_consistency,
    verify_positive_negative_corpus,
)
from agent360.qa import (
    ALL_EDIT_ERROR_CODES,
    evaluate_film_critic_l4,
    run_multi_level_director_rework,
)
from agent360.v2.contracts import (
    ALL_EDITORIAL_CANDIDATE_ROLES,
    ALL_SHOT_ROLES_V2,
    CandidateShotV2,
    EventPhaseV2,
    TimeRangeV2,
    infer_editorial_roles,
    resolve_three_spans,
)


def _sample_shot(
    shot_id: str,
    event_id: str,
    *,
    dur_s: float = 8.0,
    event_value: float = 80.0,
    shot_quality: float = 86.0,
    narrative_value: float = 84.0,
    categories: tuple[str, ...] = ("action",),
    shot_roles: tuple[str, ...] = ("PEAK",),
    subject_ids: tuple[str, ...] = ("cyclist",),
    shot_scale: str = "MS",
    has_dialogue: bool = False,
    complexity: float = 0.5,
    motion_energy: float = 0.45,
) -> CandidateShotV2:
    corpus = build_e01_e16_positive_negative_corpus()
    template: CandidateShotV2 = corpus["E01"]["pool"][2]
    end_ns = int(round(dur_s * 1e9))
    phases = [
        EventPhaseV2(phase="setup", start_ns=0, end_ns=int(end_ns * 0.25)),
        EventPhaseV2(phase="build_up", start_ns=int(end_ns * 0.25), end_ns=int(end_ns * 0.45)),
        EventPhaseV2(phase="peak", start_ns=int(end_ns * 0.45), end_ns=int(end_ns * 0.70)),
        EventPhaseV2(phase="tail", start_ns=int(end_ns * 0.70), end_ns=end_ns),
    ]
    return template.model_copy(
        update={
            "shot_id": shot_id,
            "event_id": event_id,
            "source_range": TimeRangeV2(start_ns=0, end_ns=end_ns),
            "event_phases": phases,
            "event_value": event_value,
            "shot_quality": shot_quality,
            "narrative_value": narrative_value,
            "categories": list(categories),
            "shot_roles": list(shot_roles),
            "subject_ids": list(subject_ids),
            "shot_scale": shot_scale,
            "has_dialogue": has_dialogue,
            "information_complexity": complexity,
            "motion_energy": motion_energy,
            "event_span": None,
            "usable_span": None,
            "edit_span": None,
        }
    )


def test_wp1_decoupled_values_11_editorial_roles_and_three_spans() -> None:
    assert len(ALL_EDITORIAL_CANDIDATE_ROLES) == 11
    assert len(ALL_SHOT_ROLES_V2) == 12

    # Sunset empty shot: very low event_value (18), high shot_quality (94) & high narrative_value (95)
    sunset = _sample_shot(
        "shot_sunset",
        "ev_sunset",
        event_value=18.0,
        shot_quality=94.0,
        narrative_value=95.0,
        categories=("visual", "memory", "sensory"),
        shot_roles=("ESTABLISHING", "CLOSURE"),
        subject_ids=(),
        shot_scale="EWS",
        motion_energy=0.15,
    )
    roles = infer_editorial_roles(sunset)
    assert "hero_shot" in roles
    assert "establishing_shot" in roles
    assert "atmosphere_shot" in roles
    assert "closing_shot" in roles
    assert "b_roll" in roles
    assert "event_shot" not in roles

    # Same jump event yields two completely different Edit Spans (1.5s short burst vs 3.5s full move)
    jump = _sample_shot("shot_jump", "ev_jump", dur_s=10.0)
    fast_trim = resolve_three_spans(jump, desired_edit_duration_ns=1_500_000_000)
    long_trim = resolve_three_spans(jump, desired_edit_duration_ns=3_500_000_000)

    assert fast_trim.event_span is not None and fast_trim.usable_span is not None and fast_trim.edit_span is not None
    assert fast_trim.event_span.duration_ns == 10_000_000_000
    assert fast_trim.usable_span.duration_ns == 4_500_000_000  # strips setup (0..2.5s) & tail (7.0..10.0s)
    assert fast_trim.edit_span.duration_ns == 1_500_000_000
    assert long_trim.edit_span is not None and long_trim.edit_span.duration_ns == 3_500_000_000
    # Peak midpoint (5.75s) is preserved inside both edit spans!
    assert fast_trim.edit_span.start_ns <= 5_750_000_000 <= fast_trim.edit_span.end_ns
    assert long_trim.edit_span.start_ns <= 5_750_000_000 <= long_trim.edit_span.end_ns

    # Nesting violation must raise ValueError
    with pytest.raises(ValueError, match="edit_span must lie within usable_span"):
        bad_payload = fast_trim.model_dump()
        bad_payload["edit_span"] = {"start_ns": 0, "end_ns": 9_000_000_000}
        CandidateShotV2.model_validate(bad_payload)


def test_wp2_virtual_cameras_event_synced_motion_scene_policies_and_freeview() -> None:
    assert len(SCENE_CINEMATOGRAPHY_POLICIES) == 7
    candidates = generate_7_virtual_camera_candidates("ev_ride", (0.0, 0.0, 1.0))
    assert len(candidates) == 7
    assert {c.camera_role for c in candidates} == {
        "subject_view",
        "first_person_pov",
        "environment_view",
        "interaction_partner_view",
        "reaction_view",
        "detail_view",
        "creative_projection_view",
    }
    assert all(c.physics_boundary == PHYSICS_BOUNDARY_NOTE for c in candidates)

    # Curve selection differentiates linear tracking vs ease_in_out reveal vs hold
    assert select_motion_curve("follow") == "linear"
    assert select_motion_curve("reveal", scene_strategy="travel_landscape") == "ease_in_out"
    assert select_motion_curve("transition", music_beat_driven=True) == "cubic_bezier"
    assert select_motion_curve("hold") == "hold"

    # Section 4.3 exact timing verification: 8s clip, key event at 6.0s, move duration 2.5s -> move [3.5s, 6.0s] + pre/post holds
    res = plan_event_synchronized_camera(
        "shot_reveal_6s",
        0,
        8_000_000_000,
        motion_intent="reveal",
        start_viewpoint=candidates[2].viewpoint,
        target_viewpoint=candidates[0].viewpoint,
        key_event_time_ns=6_000_000_000,
        move_duration_ns=2_500_000_000,
        timing_alignment="arrive_at_event",
        scene_strategy="travel_landscape",
    )
    assert res["arrives_at_key_event"] is True
    assert res["move_window_ns"] == (3_500_000_000, 6_000_000_000)
    assert (0, 3_500_000_000) in res["hold_windows_ns"]
    assert (6_000_000_000, 8_000_000_000) in res["hold_windows_ns"]

    # UX-04 FreeView interactive gyro/drag recorder across +/-180 deg seam
    raw_samples = [
        FreeViewSample(
            media_time_ns=i * 100_000_000,
            yaw_deg=((170.0 + i * 2.0 + 180.0) % 360.0) - 180.0 + (0.4 if i % 2 else -0.4),
            pitch_deg=5.0,
            hfov_deg=90.0,
        )
        for i in range(25)
    ]
    rec = compile_freeview_recording("shot_vr_explore", raw_samples)
    assert rec["raw_sample_count"] == 25
    assert 2 <= rec["keyframe_count"] < 12
    assert rec["trajectory"].horizon_locked is True


def test_wp3_wp4_eight_structures_short_clip_restraint_multi_intent_and_shot_groups() -> None:
    corpus = build_e01_e16_positive_negative_corpus()
    pool: list[CandidateShotV2] = corpus["E01"]["pool"]

    # Short-clip restraint: <=12s clip must NOT force three_act or multi_act_structure
    short_intent = EditIntentContractV2(
        task_prompt="8秒滑雪起跳瞬间",
        scene_profile="sports",
        target_duration_ns=8_000_000_000,
        max_shots=2,
    )
    short_brief = build_causal_creative_brief(short_intent, pool)
    assert short_brief.structure_strategy == "highlight_first"
    assert short_brief.multi_act_structure is False

    # DIR-07: Same footage -> 5 genuinely differentiated CreativeBriefs
    variants = plan_multi_intent_variants(pool, base_duration_ns=45_000_000_000)
    assert set(variants.keys()) == {
        "high_energy_sports",
        "travel_cinematic",
        "family_memory",
        "playful_vlog",
        "authentic_record",
    }
    assert len({b.structure_strategy for b in variants.values()}) == 5
    assert len({b.rhythm_formula for b in variants.values()}) >= 4

    # WP4: ShotGroupSequencePlan (10 strategies + graceful missing-role fallback)
    assert len(ALL_SHOT_GROUP_STRATEGIES) == 10
    full_intent = EditIntentContractV2(
        task_prompt="周末骑行探索之旅",
        scene_profile="travel",
        target_duration_ns=24_000_000_000,
        max_shots=5,
    )
    full_brief = build_causal_creative_brief(full_intent, pool)
    grp_plan = plan_shot_groups(full_brief, pool, intent=full_intent, preferred_strategy="detail_to_reveal")
    assert len(grp_plan.groups) >= 1
    assert grp_plan.groups[0].strategy == "detail_to_reveal"
    assert grp_plan.groups[0].fallback_applied is False

    seq_plan, resolved_shots = compile_shot_groups_to_sequence_plan(grp_plan, pool, full_intent)
    assert len(seq_plan.shots) == len(resolved_shots) >= 3
    assert all(s.edit_span is not None for s in resolved_shots)

    # Remove all detail shots -> detail_to_reveal must gracefully fall back instead of forcing a bad template!
    pool_without_detail = [c for c in pool if "DETAIL" not in c.shot_roles and c.shot_scale != "CU"]
    fb_plan = plan_shot_groups(full_brief, pool_without_detail, intent=full_intent, preferred_strategy="detail_to_reveal")
    assert fb_plan.groups[0].requested_strategy == "detail_to_reveal"
    assert fb_plan.groups[0].strategy != "detail_to_reveal"
    assert fb_plan.groups[0].fallback_applied is True
    assert "detail_shot" in fb_plan.groups[0].fallback_reason


def test_wp5_music_sections_five_axis_rhythm_and_six_layer_sound(tmp_path: Path) -> None:
    # Write a real synthetic WAV with quiet intro, rising build-up, loud chorus drop, quiet outro
    wav_path = tmp_path / "test_bgm.wav"
    sr = 8000
    amps = [2000, 3500, 6000, 11000, 26000, 24000, 5000]
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for amp in amps:
            for k in range(sr // 2):
                val = int(amp * math.sin(2.0 * math.pi * 220.0 * (k / sr)))
                frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))

    music_struct = detect_music_sections(wav_path, sample_hop_s=0.5)
    kinds = [s.kind for s in music_struct.sections]
    assert "intro" in kinds
    assert "drop_chorus" in kinds
    assert "outro" in kinds
    assert music_struct.climax_time_ns >= 1_500_000_000

    shots = [
        _sample_shot("s_detail", "e1", dur_s=5.0, shot_scale="CU", categories=("action",), shot_roles=("DETAIL",), complexity=0.15, motion_energy=0.30),
        _sample_shot("s_dlg", "e2", dur_s=4.2, shot_scale="MCU", categories=("dialogue",), shot_roles=("CONTEXT",), has_dialogue=True, complexity=0.45, motion_energy=0.20),
        _sample_shot("s_fast_chaos", "e3", dur_s=5.0, shot_scale="CU", categories=("action",), shot_roles=("BUILD_UP",), complexity=0.10, motion_energy=0.95),
        _sample_shot("s_peak", "e4", dur_s=6.0, shot_scale="WS", categories=("action", "achievement"), shot_roles=("PEAK",), complexity=0.85, motion_energy=0.75),
        _sample_shot("s_close", "e5", dur_s=6.0, shot_scale="EWS", categories=("visual",), shot_roles=("CLOSURE",), complexity=0.80, motion_energy=0.20),
    ]
    intent = EditIntentContractV2(task_prompt="高燃骑行冲顶", scene_profile="sports", pace="fast", target_duration_ns=15_000_000_000, max_shots=5)
    brief = build_causal_creative_brief(intent, shots)
    rhy_plan, timed = plan_five_axis_rhythm_timeline(shots, brief, music_structure=music_struct)

    assert len(rhy_plan.points) == 5
    # Dialogue clip protected from fast-pace beat truncation
    assert "s_dlg" in rhy_plan.dialogue_protected_shot_ids
    dlg_pt = next(p for p in rhy_plan.points if p.shot_id == "s_dlg")
    assert dlg_pt.planned_duration_ns >= int(4.2 * 0.45 * 1e9)
    # High-motion + hyper-fast cut overload prevented
    assert rhy_plan.overload_prevented_count >= 1 or rhy_plan.pre_climax_breathing_applied is True
    assert rhy_plan.pre_climax_breathing_applied is True
    assert rhy_plan.duration_contrast_ratio >= 1.35
    # All 6 sound layers planned and active across the film
    assert set(ALL_SOUND_LAYERS).issubset({c.layer for c in rhy_plan.sound_cues})
    assert len(rhy_plan.active_layers_present) == 6


def test_wp6_editing_skills_catalog_exceptions_and_ablation() -> None:
    reg = EditingSkillRegistry.load_default()
    assert len(reg.all_skills) == 31
    assert {s.category for s in reg.all_skills} == set(ALL_EDITING_SKILL_CATEGORIES)

    # Continuity rule enforced in standard mode, relaxed under stylized_contrast exception
    dec_std = reg.evaluate_rule_applicability("sequencing/continuity", active_context_tags=["continuity"])
    assert dec_std.enforced is True and dec_std.overridden_by_exception is False

    dec_style = reg.evaluate_rule_applicability("sequencing/continuity", active_context_tags=["stylized_contrast"])
    assert dec_style.enforced is False and dec_style.overridden_by_exception is True
    assert "stylized_contrast" in dec_style.matched_exception_triggers

    # HARD_CONSTRAINT cannot be overridden or ablated!
    ablated = reg.with_ablation(
        disabled_skill_ids=["cinematography/panoramic-reframing", "rhythm/visual-rhythm"],
        disabled_categories=["genres"],
    )
    hard_dec = ablated.evaluate_rule_applicability("cinematography/panoramic-reframing", active_context_tags=["stylized_contrast"])
    assert hard_dec.enforced is True and hard_dec.ablated is False
    soft_dec = ablated.evaluate_rule_applicability("rhythm/visual-rhythm")
    assert soft_dec.enforced is False and soft_dec.ablated is True
    assert ablated.query_skills(category="genres") == []


def test_wp7_e01_e16_corpus_mos9_veto_bounded_rework_benchmarks_and_cli() -> None:
    assert len(BILIBILI_18_KNOWLEDGE_INDEX) == 18
    # E01-E16 are the corpus-backed defect codes; E17 (defaulted evidence) is a
    # provenance guard raised by the critic itself and has no corpus entry.
    assert len(ALL_EDIT_ERROR_CODES) == 17
    assert ALL_EDIT_ERROR_CODES[-1] == "E17"

    # 17/17 negative recall & 17/17 positive specificity (E17 = defaulted evidence)
    corpus_res = verify_positive_negative_corpus()
    assert corpus_res["verdict"] == "PASS", corpus_res["failures"]
    assert corpus_res["negative_recall_count"] == 17
    assert corpus_res["positive_specificity_count"] == 17

    # Non-compensatory MOS9 hard-fail veto on missing cherished person (E15) + local rework recovery
    corpus = build_e01_e16_positive_negative_corpus()
    e15_case = corpus["E15"]
    reg = EditingSkillRegistry.load_default()
    vetoed = evaluate_film_critic_l4(
        e15_case["negative_shots"],
        e15_case["brief"],
        candidate_pool=e15_case["pool"],
        required_subjects=["child_mia"],
        skill_registry=reg,
    )
    assert vetoed.verdict == "FAIL"
    assert vetoed.mos9.hard_fail_veto is True
    assert "E15_cherished_subject_or_event_lost" in vetoed.mos9.veto_reasons

    reworked = run_multi_level_director_rework(
        e15_case["negative_shots"],
        e15_case["brief"],
        candidate_pool=e15_case["pool"],
        required_subjects=["child_mia"],
        skill_registry=reg,
    )
    assert "E15" in reworked.repaired_error_codes
    assert reworked.final_report.mos9.hard_fail_veto is False
    assert len(reworked.untouched_shot_ids) >= 2  # surgical local edit preserves healthy shots!

    # Version attribution report (BENCH-10)
    attr = compare_version_regression_and_attribution(vetoed, reworked.final_report)
    assert attr["verdict"] == "PASS"
    assert "E15" in attr["resolved_error_codes"]
    assert attr["overall_score_delta"] > 0

    # Pull-film ReferenceShot & non-mechanical style transfer (KNO-03 & KNO-04)
    refs = pull_film_to_reference_shots(
        "ref_bili_10",
        [(0.0, 0.7), (0.7, 1.3), (1.3, 4.3)],
        shot_descriptions=["佩戴头盔", "踩下踏板", "骑行出发"],
    )
    assert len(refs) == 3 and refs[0].duration_sec == 0.7
    tr_brief, tr_shots = transfer_reference_style_to_footage(
        refs,
        e15_case["pool"],
        EditIntentContractV2(task_prompt="参考短镜头揭示节奏", scene_profile="sports", target_duration_ns=15_000_000_000, max_shots=3),
    )
    assert tr_brief.rhythm_formula == "two_short_one_long"
    assert len(tr_shots) >= 2

    # 6-Suite Benchmark + 5-Arm Controlled Experiment + MOS Consistency
    bench6 = run_six_suite_director_benchmarks()
    assert bench6["verdict"] == "PASS"
    assert bench6["human_blind_mos_status"] == "UNCHECKED"

    exp5 = run_five_arm_controlled_experiment(
        e15_case["pool"],
        EditIntentContractV2(task_prompt="家庭骑行纪念成片", scene_profile="family", target_duration_ns=18_000_000_000, max_shots=5),
        required_subjects=["child_mia"],
    )
    assert exp5["hypotheses"]["H1_multi_role_beats_single_top_k"] is True
    assert exp5["hypotheses"]["H2_director_groups_and_rhythm_beat_concat"] is True
    assert exp5["hypotheses"]["H3_critic_rework_non_degrading"] is True
    assert exp5["arms"]["D_competitor_template_adapter"]["status"] == "UNCHECKED"
    assert exp5["arms"]["E_human_reference"]["status"] == "UNCHECKED"

    mos_unchecked = validate_auto_vs_human_mos_consistency([3.2, 4.1, 4.6], None)
    assert mos_unchecked["status"] == "UNCHECKED"
    mos_checked = validate_auto_vs_human_mos_consistency([2.5, 3.4, 4.1, 4.7], [2.6, 3.2, 4.2, 4.8])
    assert mos_checked["status"] == "PASS"
    assert mos_checked["spearman_rho"] >= 0.9

    # CLI commands verification
    runner = CliRunner()
    r_skills = runner.invoke(app, ["editing-skills", "--category", "sequencing", "--context", "stylized_contrast"])
    assert r_skills.exit_code == 0
    assert json.loads(r_skills.stdout)["total_catalog_skills"] == 31

    r_bench = runner.invoke(app, ["director-bench"])
    assert r_bench.exit_code == 0
    assert json.loads(r_bench.stdout)["verdict"] == "PASS"
