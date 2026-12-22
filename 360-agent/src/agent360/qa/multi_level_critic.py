"""REV-01..05 (v1.22): Five-Level Evaluation (L1-L5), E01-E16 Defect Taxonomy, 9-Dim MOS Veto & Bounded Rework.

Upgrades Vidovo's quality assurance from single-layer engineering/cut checks to a full 5-level
cinematography & editorial critic hierarchy:
- L1 Material Understanding (event recall, subject coverage, action nodes, multi-role readiness)
- L2 Shot Critic (single-shot quality: E01..E06)
- L3 Sequence Critic (shot-group & adjacent-cut logic: E07..E10)
- L4 Film Critic (complete work: E11..E16 + 9-dimension MOS with non-compensatory hard-fail veto)
- L5 User Experience (intent satisfaction, local revision count, preservation of unaffected shots)

Verdicts strictly use OVO family vocabulary: ``PASS``, ``PASS_WITH_GAP``, ``FAIL``, ``UNCHECKED``.
"""

from __future__ import annotations

import math
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.cinematography.event_camera import plan_event_synchronized_camera
from agent360.director_v2.creative_director import CreativeBrief
from agent360.director_v2.rhythm_and_sound import FiveAxisRhythmAndSoundPlan, plan_five_axis_rhythm_timeline
from agent360.director_v2.sequence_groups import ShotGroupSequencePlan
from agent360.editing_skills.registry import EditingSkillRegistry
from agent360.highlight.spatial_v2 import yaw_pitch_to_quaternion_wxyz
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2, infer_editorial_roles, resolve_three_spans
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe

AggregateVerdict = Literal["PASS", "PASS_WITH_GAP", "FAIL"]
EditErrorCode = Literal[
    "E01",
    "E02",
    "E03",
    "E04",
    "E05",
    "E06",
    "E07",
    "E08",
    "E09",
    "E10",
    "E11",
    "E12",
    "E13",
    "E14",
    "E15",
    "E16",
    "E17",
    "E18",
]

ALL_EDIT_ERROR_CODES: tuple[EditErrorCode, ...] = (
    "E01",
    "E02",
    "E03",
    "E04",
    "E05",
    "E06",
    "E07",
    "E08",
    "E09",
    "E10",
    "E11",
    "E12",
    "E13",
    "E14",
    "E15",
    "E16",
    "E17",
    "E18",
)

ERROR_CODE_DEFINITIONS: dict[EditErrorCode, dict[str, str]] = {
    "E01": {"level": "L2", "name": "subject_lost", "zh": "主体丢失", "criterion": "关键动作发生时主体不在有效视野内"},
    "E02": {"level": "L2", "name": "human_distortion", "zh": "人物畸变", "criterion": "非创意场景出现严重广角边缘人体形变"},
    "E03": {"level": "L2", "name": "meaningless_camera_motion", "zh": "无意义运镜", "criterion": "镜头运动没有增加信息或表达价值"},
    "E04": {"level": "L2", "name": "excessive_camera_motion", "zh": "运镜过度", "criterion": "运镜过快或全程不停留，没有充分时间观察目标画面"},
    "E05": {"level": "L2", "name": "action_truncated", "zh": "动作截断", "criterion": "重要事件的核心动作峰值被剪辑区间切掉"},
    "E06": {"level": "L2", "name": "dead_action_retained", "zh": "无效动作保留", "criterion": "准备、重复动作、等待占用过多时长"},
    "E07": {"level": "L3", "name": "unintended_axis_crossing", "zh": "非预期越轴", "criterion": "方向关系突变导致观众空间理解困难"},
    "E08": {"level": "L3", "name": "unintended_jump_cut", "zh": "非预期跳切", "criterion": "相似构图与景别组接产生明显视觉跳跃"},
    "E09": {"level": "L3", "name": "shot_redundancy", "zh": "镜头冗余", "criterion": "重复表达已经充分交代的同一事件或同类信息"},
    "E10": {"level": "L3", "name": "flat_rhythm", "zh": "节奏平坦", "criterion": "镜头时长、景别、运动强度与情绪缺乏对比变化"},
    "E11": {"level": "L4", "name": "audio_visual_conflict", "zh": "音画冲突", "criterion": "声音破坏画面意图或截断/掩盖重要对白信息"},
    "E12": {"level": "L4", "name": "missing_narrative_relation", "zh": "叙事缺失", "criterion": "缺乏环境交代、铺垫或收束，观众无法理解事件关系"},
    "E13": {"level": "L4", "name": "template_mismatch", "zh": "模板痕迹", "criterion": "素材内容或时长与所套用的结构明显不匹配"},
    "E14": {"level": "L4", "name": "emotion_mismatch", "zh": "情绪失配", "criterion": "配乐、剪辑节奏或运镜与用户表达意图相违背"},
    "E15": {"level": "L4", "name": "personal_significance_lost", "zh": "个人意义丢失", "criterion": "遗漏用户明确重视的人物或核心事件"},
    "E16": {"level": "L4", "name": "effect_overload", "zh": "效果堆砌", "criterion": "不必要的小行星特效、转场音效堆砌干扰内容"},
    "E18": {"level": "L4", "name": "cross_modal_mismatch", "zh": "跨模态冲突", "criterion": "场景情绪氛围与运镜速度或音频强度明显违和"},
}


#: Fields whose value the Film Critic treats as evidence about the footage.
#: A DEFAULTED/UNKNOWN entry for any of them raises E17 and blocks a PASS.
QUALITY_EVIDENCE_FIELDS: tuple[str, ...] = (
    "event_value", "shot_quality", "shot_roles", "information_complexity", "motion_energy",
)


class EditDefectFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: EditErrorCode
    level: Literal["L2", "L3", "L4"]
    severity: Literal["error", "warning"]
    shot_ids: list[str] = Field(default_factory=list)
    message: str
    remedy: str


class ShotCriticL2Report(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shot_id: str
    score: float = Field(ge=0.0, le=100.0)
    verdict: AggregateVerdict
    findings: list[EditDefectFinding] = Field(default_factory=list)


class SequenceCriticL3Report(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: float = Field(ge=0.0, le=100.0)
    verdict: AggregateVerdict
    action_continuity: float = Field(ge=0.0, le=100.0)
    direction_relation: float = Field(ge=0.0, le=100.0)
    information_gain: float = Field(ge=0.0, le=100.0)
    group_rhythm: float = Field(ge=0.0, le=100.0)
    group_emotion: float = Field(ge=0.0, le=100.0)
    findings: list[EditDefectFinding] = Field(default_factory=list)


class MOS9Scorecard(BaseModel):
    """Section 11.3: 9-Dimension Editorial MOS (1-5) with Non-Compensatory Hard-Fail Veto."""

    model_config = ConfigDict(extra="forbid")

    highlight_and_selection: float = Field(ge=1.0, le=5.0)
    composition_and_viewpoint: float = Field(ge=1.0, le=5.0)
    camera_motion: float = Field(ge=1.0, le=5.0)
    shot_sequencing: float = Field(ge=1.0, le=5.0)
    narrative_logic: float = Field(ge=1.0, le=5.0)
    audiovisual_rhythm: float = Field(ge=1.0, le=5.0)
    emotional_impact: float = Field(ge=1.0, le=5.0)
    aesthetic_texture: float = Field(ge=1.0, le=5.0)
    user_intent_satisfaction: float = Field(ge=1.0, le=5.0)
    mean_mos: float = Field(ge=1.0, le=5.0)
    hard_fail_veto: bool = False
    veto_reasons: list[str] = Field(default_factory=list)
    verdict: AggregateVerdict


class MultiLevelFilmCriticReport(BaseModel):
    """Unified L1-L5 Evaluation & Film Critic Report."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["vidovo.film-critic/1"] = Field(
        default="vidovo.film-critic/1", alias="schema"
    )
    verdict: AggregateVerdict
    overall_score: float = Field(ge=0.0, le=100.0)
    l1_understanding_score: float = Field(ge=0.0, le=100.0)
    l2_shot_score: float = Field(ge=0.0, le=100.0)
    l3_sequence_score: float = Field(ge=0.0, le=100.0)
    l4_film_score: float = Field(ge=0.0, le=100.0)
    l5_ux_score: float = Field(ge=0.0, le=100.0)
    shot_reports: list[ShotCriticL2Report] = Field(default_factory=list)
    sequence_report: SequenceCriticL3Report
    l4_findings: list[EditDefectFinding] = Field(default_factory=list)
    all_error_codes: list[EditErrorCode] = Field(default_factory=list)
    mos9: MOS9Scorecard


class MultiLevelReworkResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    initial_report: MultiLevelFilmCriticReport
    final_report: MultiLevelFilmCriticReport
    revised_shots: list[CandidateShotV2]
    rounds_executed: int = Field(ge=0)
    modified_shot_ids: list[str] = Field(default_factory=list)
    untouched_shot_ids: list[str] = Field(default_factory=list)
    repaired_error_codes: list[EditErrorCode] = Field(default_factory=list)
    rolled_back: bool = False
    termination_reason: str


def _wrap_yaw(yaw_deg: float) -> float:
    return ((yaw_deg + 180.0) % 360.0) - 180.0


def _q_yaw_deg(q: tuple[float, float, float, float]) -> float:
    w, x, y, z = q
    siny = 2.0 * (w * y + x * z)
    cosy = 1.0 - 2.0 * (y * y + z * z)
    return math.degrees(math.atan2(siny, cosy))


def _trajectory_signed_yaw_speed(shot: CandidateShotV2) -> float:
    if not isinstance(shot.motion_recipe, QuaternionTrajectory) or len(shot.motion_recipe.keyframes) < 2:
        return 0.0
    k0 = shot.motion_recipe.keyframes[0]
    k1 = shot.motion_recipe.keyframes[-1]
    dt = max(1e-3, (k1.media_time_ns - k0.media_time_ns) / 1e9)
    return _wrap_yaw(_q_yaw_deg(k1.quaternion_wxyz) - _q_yaw_deg(k0.quaternion_wxyz)) / dt


def _has_stationary_hold(shot: CandidateShotV2) -> bool:
    if not isinstance(shot.motion_recipe, QuaternionTrajectory):
        return True
    kfs = shot.motion_recipe.keyframes
    if shot.motion_recipe.motion_type == "static" or shot.motion_recipe.max_angular_speed_deg_s < 3.0:
        return True
    for idx in range(len(kfs) - 1):
        dt_s = (kfs[idx + 1].media_time_ns - kfs[idx].media_time_ns) / 1e9
        dyaw = abs(_wrap_yaw(_q_yaw_deg(kfs[idx + 1].quaternion_wxyz) - _q_yaw_deg(kfs[idx].quaternion_wxyz)))
        dfov = abs(kfs[idx + 1].hfov_deg - kfs[idx].hfov_deg)
        if kfs[idx].easing == "hold" or (dt_s >= 0.35 and dyaw < 1.5 and dfov < 1.5):
            return True
    return False


def _verdict_from_findings(findings: Sequence[EditDefectFinding]) -> AggregateVerdict:
    if any(f.severity == "error" for f in findings):
        return "FAIL"
    if findings:
        return "PASS_WITH_GAP"
    return "PASS"


def _skill_enforced(
    registry: Optional[EditingSkillRegistry],
    skill_id: str,
    context_tags: Sequence[str],
) -> bool:
    if registry is None:
        return True
    return registry.evaluate_rule_applicability(skill_id, active_context_tags=context_tags).enforced


def evaluate_shot_critic_l2(
    shot: CandidateShotV2,
    *,
    skill_registry: Optional[EditingSkillRegistry] = None,
    active_context_tags: Sequence[str] = (),
) -> ShotCriticL2Report:
    """REV-01: Single-Shot Critic evaluating E01..E06."""
    findings: list[EditDefectFinding] = []
    ed_span = shot.edit_span or shot.source_range

    # E01: Subject Lost
    vis_score = (
        float(shot.shot_quality_detail.dimensions.get("subject_visibility", 100.0))
        if shot.shot_quality_detail is not None
        else 100.0
    )
    if "subject_out_of_frame" in shot.risk_flags or vis_score < 60.0:
        findings.append(
            EditDefectFinding(
                code="E01",
                level="L2",
                severity="error",
                shot_ids=[shot.shot_id],
                message=f"{shot.shot_id}: primary subject falls outside effective FOV during action",
                remedy="Reframe viewpoint yaw/pitch toward subject trajectory and ensure safe FOV margin",
            )
        )

    # E02: Human Distortion, Nadir Selfie-Stick Intrusion & Severe Horizon Tilt
    if "severe_horizon_tilt" in shot.risk_flags:
        findings.append(
            EditDefectFinding(
                code="E02",
                level="L2",
                severity="error",
                shot_ids=[shot.shot_id],
                message=f"{shot.shot_id}: rendered horizon is severely tilted (>= 15 deg)",
                remedy="Apply IMU or spherical visual horizon leveling before rendering",
            )
        )
    if _skill_enforced(skill_registry, "cinematography/composition", active_context_tags):
        has_person = bool(shot.subject_ids) or any(c in shot.categories for c in ("emotion", "interaction", "dialogue"))
        if isinstance(shot.framing_recipe, ViewpointRecipe):
            vp = shot.framing_recipe
            edge_risk = has_person and (
                "edge_human_distortion" in shot.risk_flags
                or (vp.projection_mode == "rectilinear" and vp.hfov_deg >= 96.0)
            )
            nadir_risk = (
                "nadir_selfie_stick_intrusion" in shot.risk_flags
                or (vp.projection_mode != "stereographic" and vp.pitch_deg < -42.0)
            )
            if edge_risk or nadir_risk:
                findings.append(
                    EditDefectFinding(
                        code="E02",
                        level="L2",
                        severity="error" if edge_risk else "warning",
                        shot_ids=[shot.shot_id],
                        message=(
                            f"{shot.shot_id}: wide rectilinear FOV ({vp.hfov_deg:.1f} deg) distorts human subject"
                            if edge_risk
                            else f"{shot.shot_id}: downward pitch ({vp.pitch_deg:.1f} deg) enters nadir selfie-stick blind zone"
                        ),
                        remedy="Switch wide human framing to Panini projection / clamp pitch >= -38 deg above nadir",
                    )
                )

    # E03 & E04: Meaningless / Excessive Camera Motion
    if _skill_enforced(skill_registry, "cinematography/camera-motion", active_context_tags):
        if isinstance(shot.motion_recipe, QuaternionTrajectory):
            spd = shot.motion_recipe.max_angular_speed_deg_s
            if spd > 65.0 or (spd > 28.0 and not _has_stationary_hold(shot) and shot.motion_recipe.motion_type != "follow"):
                findings.append(
                    EditDefectFinding(
                        code="E04",
                        level="L2",
                        severity="error" if spd > 75.0 else "warning",
                        shot_ids=[shot.shot_id],
                        message=f"{shot.shot_id}: excessive camera motion ({spd:.1f} deg/s) without observation hold",
                        remedy="Apply event-synchronized camera timing with pre/post stationary Hold windows",
                    )
                )
            if (
                "aimless_camera_motion" in shot.risk_flags
                or (not shot.subject_ids and shot.motion_recipe.motion_type in ("attention_switch", "rhythm_move") and spd > 35.0)
            ):
                findings.append(
                    EditDefectFinding(
                        code="E03",
                        level="L2",
                        severity="warning",
                        shot_ids=[shot.shot_id],
                        message=f"{shot.shot_id}: camera motion lacks target reveal or subject motivation",
                        remedy="Replace unmotivated camera drift with stationary Hold or gentle slow reveal",
                    )
                )

    # E05: Action Truncated (peak phase falls outside edit_span)
    peak_phases = [p for p in shot.event_phases if p.phase == "peak"]
    if peak_phases:
        pk = peak_phases[0]
        overlap = min(ed_span.end_ns, pk.end_ns) - max(ed_span.start_ns, pk.start_ns)
        if overlap < int(0.5 * (pk.end_ns - pk.start_ns)):
            findings.append(
                EditDefectFinding(
                    code="E05",
                    level="L2",
                    severity="error",
                    shot_ids=[shot.shot_id],
                    message=f"{shot.shot_id}: core peak action [{pk.start_ns}..{pk.end_ns}] truncated by edit_span",
                    remedy="Re-anchor edit_span around peak phase via resolve_three_spans",
                )
            )
    elif shot.peak_time_ns is not None and not (ed_span.start_ns <= shot.peak_time_ns <= ed_span.end_ns):
        findings.append(
            EditDefectFinding(
                code="E05",
                level="L2",
                severity="error",
                shot_ids=[shot.shot_id],
                message=f"{shot.shot_id}: peak_time_ns={shot.peak_time_ns} excluded from edit_span",
                remedy="Shift edit_span window to include peak_time_ns",
            )
        )

    # E06: Dead / Invalid Action Retained (excessive setup/tail dead duration inside edit_span)
    if _skill_enforced(skill_registry, "selection/action-selection", active_context_tags):
        dead_phases = [p for p in shot.event_phases if p.phase in ("setup", "tail")]
        dead_overlap_ns = sum(
            max(0, min(ed_span.end_ns, p.end_ns) - max(ed_span.start_ns, p.start_ns))
            for p in dead_phases
        )
        if "dead_hesitation_retained" in shot.risk_flags or (
            ed_span.duration_ns >= 3_500_000_000 and dead_overlap_ns > int(0.52 * ed_span.duration_ns)
        ):
            findings.append(
                EditDefectFinding(
                    code="E06",
                    level="L2",
                    severity="warning",
                    shot_ids=[shot.shot_id],
                    message=f"{shot.shot_id}: >52% of edit_span occupied by dead setup/waiting phases",
                    remedy="Trim edit_span to clean usable_span excluding dead setup/hesitation",
                )
            )

    penalty = sum(22.0 if f.severity == "error" else 10.0 for f in findings)
    score = round(max(0.0, min(100.0, 0.55 * shot.shot_quality + 45.0 - penalty)), 2)
    return ShotCriticL2Report(
        shot_id=shot.shot_id,
        score=score,
        verdict=_verdict_from_findings(findings),
        findings=findings,
    )


def evaluate_sequence_critic_l3(
    shots: Sequence[CandidateShotV2],
    *,
    group_plan: Optional[ShotGroupSequencePlan] = None,
    rhythm_plan: Optional[FiveAxisRhythmAndSoundPlan] = None,
    skill_registry: Optional[EditingSkillRegistry] = None,
    active_context_tags: Sequence[str] = (),
) -> SequenceCriticL3Report:
    """REV-02: Shot-Group & Adjacent-Cut Sequence Critic evaluating E07..E10."""
    if not shots:
        return SequenceCriticL3Report(
            score=0.0,
            verdict="FAIL",
            action_continuity=0.0,
            direction_relation=0.0,
            information_gain=0.0,
            group_rhythm=0.0,
            group_emotion=0.0,
            findings=[],
        )

    findings: list[EditDefectFinding] = []
    continuity_enforced = _skill_enforced(skill_registry, "sequencing/continuity", active_context_tags)
    rhythm_enforced = _skill_enforced(skill_registry, "rhythm/visual-rhythm", active_context_tags)

    axis_errors = 0
    jump_errors = 0
    dup_errors = 0
    seen_events: set[str] = set()

    for idx, s in enumerate(shots):
        # E09: Shot Redundancy (duplicate event_id without distinct multicam dialogue justification)
        if s.event_id in seen_events and not s.has_dialogue:
            dup_errors += 1
            findings.append(
                EditDefectFinding(
                    code="E09",
                    level="L3",
                    severity="warning",
                    shot_ids=[s.shot_id],
                    message=f"{s.shot_id}: repeats already-covered event '{s.event_id}' without new narrative info",
                    remedy="Replace duplicate event clip with complementary reaction, detail, or B-roll shot",
                )
            )
        seen_events.add(s.event_id)

        if idx == 0:
            continue
        prev = shots[idx - 1]
        shared_subjects = set(prev.subject_ids) & set(s.subject_ids)

        if continuity_enforced:
            # E07: Unintended 180-Degree Axis Crossing (opposing strong yaw velocities or >135 deg flip on same subject)
            v_prev = _trajectory_signed_yaw_speed(prev)
            v_curr = _trajectory_signed_yaw_speed(s)
            opposing_pan = (abs(v_prev) >= 16.0 and abs(v_curr) >= 16.0 and (v_prev * v_curr < 0.0))
            flip_180 = False
            if (
                shared_subjects
                and isinstance(prev.framing_recipe, ViewpointRecipe)
                and isinstance(s.framing_recipe, ViewpointRecipe)
            ):
                dyaw = abs(_wrap_yaw(s.framing_recipe.yaw_deg - prev.framing_recipe.yaw_deg))
                if dyaw >= 145.0:
                    flip_180 = True
            if opposing_pan or flip_180 or "axis_crossing" in s.risk_flags:
                axis_errors += 1
                findings.append(
                    EditDefectFinding(
                        code="E07",
                        level="L3",
                        severity="error" if flip_180 else "warning",
                        shot_ids=[prev.shot_id, s.shot_id],
                        message=f"Cut {prev.shot_id} -> {s.shot_id}: unintended screen-direction / 180-axis reversal",
                        remedy="Keep virtual cameras on the same side of the subject axis or insert a direction-neutral bridge shot",
                    )
                )

            # E08: Unintended Jump Cut (<25 deg yaw delta + identical shot scale on same subject/asset)
            if (
                (shared_subjects or prev.asset_id == s.asset_id)
                and prev.shot_scale.upper() == s.shot_scale.upper()
                and isinstance(prev.framing_recipe, ViewpointRecipe)
                and isinstance(s.framing_recipe, ViewpointRecipe)
            ):
                dyaw = abs(_wrap_yaw(s.framing_recipe.yaw_deg - prev.framing_recipe.yaw_deg))
                dfov = abs(s.framing_recipe.hfov_deg - prev.framing_recipe.hfov_deg)
                if dyaw < 25.0 and dfov < 12.0:
                    jump_errors += 1
                    findings.append(
                        EditDefectFinding(
                            code="E08",
                            level="L3",
                            severity="warning",
                            shot_ids=[prev.shot_id, s.shot_id],
                            message=f"Cut {prev.shot_id} -> {s.shot_id}: same-scale <30-deg framing jump ({dyaw:.1f} deg)",
                            remedy="Enforce >=30-deg virtual angle change, shift shot scale, or cut away to B-roll",
                        )
                    )

    # E10: Flat Rhythm (uniform durations + single scale across >=4 shots)
    durs_s = [((s.edit_span or s.source_range).duration_ns) / 1e9 for s in shots]
    dur_ratio = (max(durs_s) / max(0.1, min(durs_s))) if durs_s else 1.0
    unique_scales = len({s.shot_scale.upper() for s in shots})
    if rhythm_enforced and len(shots) >= 3 and dur_ratio < 1.22 and unique_scales <= 1:
        findings.append(
            EditDefectFinding(
                code="E10",
                level="L3",
                severity="warning",
                shot_ids=[s.shot_id for s in shots],
                message=f"Sequence exhibits flat metronomic rhythm (duration ratio={dur_ratio:.2f}, scales={unique_scales})",
                remedy="Apply 5-axis rhythm planner (two-short-one-long + scale contrast)",
            )
        )

    act_cont = max(0.0, 92.0 - 15.0 * jump_errors)
    dir_rel = max(0.0, 94.0 - 25.0 * axis_errors)
    info_gain = max(0.0, 95.0 - 22.0 * dup_errors)
    grp_rhy = min(100.0, 62.0 + 18.0 * min(2.0, dur_ratio - 1.0) + 6.0 * min(3, unique_scales))
    if any(f.code == "E10" for f in findings):
        grp_rhy = min(grp_rhy, 54.0)
    grp_emo = 88.0 if (group_plan is not None and len(group_plan.groups) >= 1) else 76.0
    l3_score = round(0.22 * act_cont + 0.24 * dir_rel + 0.20 * info_gain + 0.18 * grp_rhy + 0.16 * grp_emo, 2)

    return SequenceCriticL3Report(
        score=l3_score,
        verdict=_verdict_from_findings(findings),
        action_continuity=round(act_cont, 2),
        direction_relation=round(dir_rel, 2),
        information_gain=round(info_gain, 2),
        group_rhythm=round(grp_rhy, 2),
        group_emotion=round(grp_emo, 2),
        findings=findings,
    )


def evaluate_film_critic_l4(
    shots: Sequence[CandidateShotV2],
    brief: CreativeBrief,
    *,
    candidate_pool: Optional[Sequence[CandidateShotV2]] = None,
    required_subjects: Sequence[str] = (),
    group_plan: Optional[ShotGroupSequencePlan] = None,
    rhythm_plan: Optional[FiveAxisRhythmAndSoundPlan] = None,
    skill_registry: Optional[EditingSkillRegistry] = None,
    has_technical_hard_error: bool = False,
    local_revision_rounds: int = 0,
) -> MultiLevelFilmCriticReport:
    """REV-03: Full L1-L5 & L4 Film Critic with E01-E16 attribution and 9-Dim MOS Hard-Fail Veto."""
    ctx_tags = [
        brief.subject_domain,
        brief.structure_strategy,
        brief.edit_style_mode,
        brief.style_profile.pacing,
    ]
    pool = list(candidate_pool) if candidate_pool is not None else list(shots)

    shot_reports = [
        evaluate_shot_critic_l2(s, skill_registry=skill_registry, active_context_tags=ctx_tags)
        for s in shots
    ]
    seq_report = evaluate_sequence_critic_l3(
        shots,
        group_plan=group_plan,
        rhythm_plan=rhythm_plan,
        skill_registry=skill_registry,
        active_context_tags=ctx_tags,
    )

    l4_findings: list[EditDefectFinding] = []
    total_dur_s = sum(((s.edit_span or s.source_range).duration_ns) / 1e9 for s in shots)

    # E11: Audio-Visual Conflict (truncated dialogue or unducked loud BGM over dialogue)
    for s in shots:
        if s.has_dialogue:
            usable = s.usable_span or s.source_range
            ed = s.edit_span or s.source_range
            if ed.duration_ns < int(0.85 * usable.duration_ns):
                l4_findings.append(
                    EditDefectFinding(
                        code="E11",
                        level="L4",
                        severity="error",
                        shot_ids=[s.shot_id],
                        message=f"{s.shot_id}: spoken dialogue utterance truncated to {ed.duration_ns / 1e9:.2f}s",
                        remedy="Restore full usable dialogue span and duck BGM -14 dB",
                    )
                )
            if rhythm_plan is not None:
                bgm_cues = [c for c in rhythm_plan.sound_cues if c.shot_id == s.shot_id and c.layer == "bgm" and c.active]
                if any(c.gain_db > -6.0 for c in bgm_cues):
                    l4_findings.append(
                        EditDefectFinding(
                            code="E11",
                            level="L4",
                            severity="error",
                            shot_ids=[s.shot_id],
                            message=f"{s.shot_id}: BGM gain ({bgm_cues[0].gain_db} dB) competes with foreground dialogue",
                            remedy="Duck BGM to <= -12 dB during active speech",
                        )
                    )

    # E12: Missing Narrative Relation (4+ shots consisting solely of isolated peak/action clips with zero context/establishing/reaction/closing)
    all_ed_roles = {r for s in shots for r in infer_editorial_roles(s)}
    supporting_roles = {"establishing_shot", "reaction_shot", "detail_shot", "atmosphere_shot", "closing_shot", "bridge_shot"}
    pool_supporting = {r for c in pool for r in infer_editorial_roles(c)} & supporting_roles
    if len(shots) >= 4 and not (all_ed_roles & supporting_roles) and bool(pool_supporting):
        l4_findings.append(
            EditDefectFinding(
                code="E12",
                level="L4",
                severity="warning",
                shot_ids=[s.shot_id for s in shots],
                message="Film stacks isolated event highlights without any establishing, reaction, or closing shots available in pool",
                remedy="Draw establishing, reaction, or closing roles from multi-role candidate pool",
            )
        )

    # E13: Template Mismatch (forcing multi-act / three-act onto a <=12s short clip)
    if total_dur_s <= 12.0 and (brief.multi_act_structure or brief.structure_strategy == "three_act"):
        l4_findings.append(
            EditDefectFinding(
                code="E13",
                level="L4",
                severity="warning",
                shot_ids=[s.shot_id for s in shots],
                message=f"Three-act / multi-act template forced onto short {total_dur_s:.1f}s clip",
                remedy="Switch <=12s clip structure to highlight_first or immersive",
            )
        )

    # E14: Emotion Mismatch (gentle family/contemplative brief paired with hyper-fast <1.1s average cuts or frantic camera spins)
    avg_dur_s = total_dur_s / max(1, len(shots))
    if brief.pacing_curve == "contemplative" and len(shots) >= 3 and avg_dur_s < 1.2:
        l4_findings.append(
            EditDefectFinding(
                code="E14",
                level="L4",
                severity="error",
                shot_ids=[s.shot_id for s in shots],
                message=f"Contemplative emotional intent violated by frantic {avg_dur_s:.2f}s average cut length",
                remedy="Expand shot durations to contemplative pacing curve",
            )
        )

    # E15: Personal Significance Lost (omitting required_subjects that ARE present in candidate_pool!)
    pool_subjects = {subj for c in pool for subj in c.subject_ids}
    present_subjects = {subj for s in shots for subj in s.subject_ids}
    missing_cherished = sorted((set(required_subjects) & pool_subjects) - present_subjects)
    if missing_cherished:
        l4_findings.append(
            EditDefectFinding(
                code="E15",
                level="L4",
                severity="error",
                shot_ids=[],
                message=f"Omitted user-cherished subjects present in footage: {missing_cherished}",
                remedy="Retrieve best candidate shot containing missing cherished subject into sequence",
            )
        )

    # E16: Effect Overload (>1 stereographic tiny-planet gimmick shot in a non-creative film, or >70% loud transition SFX)
    stereo_shots = [
        s.shot_id
        for s in shots
        if isinstance(s.framing_recipe, ViewpointRecipe) and s.framing_recipe.projection_mode == "stereographic"
    ]
    if len(stereo_shots) >= 2 and brief.subject_domain != "creative_short":
        l4_findings.append(
            EditDefectFinding(
                code="E16",
                level="L4",
                severity="warning",
                shot_ids=stereo_shots,
                message=f"Excessive stereographic Tiny-Planet effects ({len(stereo_shots)} shots) distract from story",
                remedy="Reserve Tiny-Planet projection for at most 1 opening/closing accent; revert others to Panini/rectilinear",
            )
        )

    # E17: Defaulted Evidence
    defaulted_shots = sorted({
        s.shot_id for s in shots
        if any(s.field_provenance.get(field) in ("DEFAULTED", "UNKNOWN") for field in QUALITY_EVIDENCE_FIELDS)
    })
    if defaulted_shots:
        l4_findings.append(EditDefectFinding(
            code="E17", level="L4", severity="warning", shot_ids=defaulted_shots,
            message=f"{len(defaulted_shots)} shot(s) carry DEFAULTED/UNKNOWN quality evidence",
            remedy="Re-measure from source/rendered pixels before judging quality",
        ))
    # E18: Cross-Modal Consistency (Scene/Emotion x Camera Motion x Audio Intensity)
    from agent360.qa.cross_modal_critic import detect_cross_modal_mismatch_e18
    for item in detect_cross_modal_mismatch_e18(shots, brief, rhythm_plan):
        l4_findings.append(EditDefectFinding(**item))  # type: ignore[arg-type]

    # Aggregate L1..L5 scores
    pool_roles_count = len({r for c in pool for r in infer_editorial_roles(c)})
    l1_score = round(min(100.0, 65.0 + 3.5 * min(10, pool_roles_count)), 2) if pool else 0.0
    l2_score = round(sum(r.score for r in shot_reports) / len(shot_reports), 2) if shot_reports else 0.0
    l3_score = seq_report.score
    l4_penalty = sum(24.0 if f.severity == "error" else 11.0 for f in l4_findings)
    if has_technical_hard_error or not shots:
        l4_penalty += 60.0
    l4_score = round(max(0.0, min(100.0, 0.45 * l2_score + 0.45 * l3_score + 10.0 - l4_penalty)), 2)
    l5_score = round(
        max(0.0, min(100.0, 92.0 - (35.0 if missing_cherished else 0.0) - 4.0 * max(0, local_revision_rounds - 1))),
        2,
    )

    all_findings = [f for r in shot_reports for f in r.findings] + list(seq_report.findings) + l4_findings
    all_codes: list[EditErrorCode] = list(dict.fromkeys(f.code for f in all_findings))

    # Build 9-Dimension MOS Scorecard (1.0 - 5.0)
    def _to_mos(val_100: float) -> float:
        return round(min(5.0, max(1.0, 1.0 + 4.0 * (val_100 / 100.0))), 2)

    has_code = set(all_codes)
    m_sel = _to_mos(l1_score - (20.0 if "E06" in has_code or "E09" in has_code else 0.0))
    m_comp = _to_mos(l2_score - (25.0 if "E01" in has_code or "E02" in has_code else 0.0))
    m_mot = _to_mos(l2_score - (22.0 if "E03" in has_code or "E04" in has_code else 0.0))
    m_seq = _to_mos(l3_score)
    m_nar = _to_mos(90.0 - (25.0 if "E12" in has_code else 0.0) - (18.0 if "E13" in has_code else 0.0))
    m_rhy = _to_mos(seq_report.group_rhythm - (22.0 if "E11" in has_code else 0.0))
    m_emo = _to_mos(88.0 - (30.0 if "E14" in has_code else 0.0) - (15.0 if "E10" in has_code else 0.0))
    m_aes = _to_mos(0.5 * l2_score + 0.5 * l4_score - (18.0 if "E16" in has_code else 0.0))
    m_int = _to_mos(l5_score - (35.0 if "E15" in has_code or "E14" in has_code else 0.0))
    dims = [m_sel, m_comp, m_mot, m_seq, m_nar, m_rhy, m_emo, m_aes, m_int]
    mean_mos = round(sum(dims) / len(dims), 2)

    # Non-compensatory Hard-Fail Veto (Section 11.3)
    veto_reasons: list[str] = []
    if has_technical_hard_error or not shots:
        veto_reasons.append("technical_hard_error_or_empty_output")
    if "E01" in has_code:
        veto_reasons.append("E01_key_subject_lost_in_shot")
    if "E05" in has_code:
        veto_reasons.append("E05_core_peak_action_truncated")
    if "E15" in has_code:
        veto_reasons.append("E15_cherished_subject_or_event_lost")
    if "E14" in has_code:
        veto_reasons.append("E14_severe_emotional_intent_mismatch")
    if any("severe_horizon_tilt" in s.risk_flags for s in shots):
        veto_reasons.append("E02_severe_horizon_tilt")

    hard_veto = len(veto_reasons) > 0
    if hard_veto or any(f.severity == "error" for f in all_findings):
        verdict: AggregateVerdict = "FAIL"
    elif all_findings or mean_mos < 3.5:
        verdict = "PASS_WITH_GAP"
    else:
        verdict = "PASS"

    mos9 = MOS9Scorecard(
        highlight_and_selection=m_sel,
        composition_and_viewpoint=m_comp,
        camera_motion=m_mot,
        shot_sequencing=m_seq,
        narrative_logic=m_nar,
        audiovisual_rhythm=m_rhy,
        emotional_impact=m_emo,
        aesthetic_texture=m_aes,
        user_intent_satisfaction=m_int,
        mean_mos=mean_mos,
        hard_fail_veto=hard_veto,
        veto_reasons=veto_reasons,
        verdict=verdict,
    )

    overall = round(0.15 * l1_score + 0.25 * l2_score + 0.25 * l3_score + 0.25 * l4_score + 0.10 * l5_score, 2)
    if hard_veto:
        # Non-compensatory cap: a vetoed sequence must never report an A/B-grade score like 86.02.
        overall = min(overall, 59.0)
    return MultiLevelFilmCriticReport(
        verdict=verdict,
        overall_score=overall,
        l1_understanding_score=l1_score,
        l2_shot_score=l2_score,
        l3_sequence_score=l3_score,
        l4_film_score=l4_score,
        l5_ux_score=l5_score,
        shot_reports=shot_reports,
        sequence_report=seq_report,
        l4_findings=l4_findings,
        all_error_codes=all_codes,
        mos9=mos9,
    )


from agent360.qa.multi_level_rework import run_multi_level_director_rework  # noqa: E402,F401
