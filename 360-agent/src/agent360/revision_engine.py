"""AG-001 & UX-02 (v1.23 upgraded): Unified Natural-Language Local Director ``revise_task`` Engine.

Supports BOTH global multi-turn revisions (e.g. "把刚才滑雪的视频剪得更有速度感，但不要有大幅旋转。
保留我女儿挥手的画面，把其他重复的滑行镜头删掉，最后输出一个 30 秒的竖屏版本。") AND surgical
conversational Direct-mode instructions from Section 10:
- "第2个镜头不要跟着我，转过去看看海" -> targets ordinal 2 and requires observed sea-direction evidence
- "把这个镜头保留久一点 / 延长2秒" -> extends single-shot edit_span without disturbing sibling shots
- "前面太平了，增加一点节奏，换成两短一长，但是别用花哨的转场" -> sets two_short_one_long + minimal_transitions
- "我更喜欢孩子的自然反应，不要全是风景" -> prioritizes child + reaction_view
- "这个运镜很好，但是转得太快 / 多停一会儿" -> slows angular velocity & expands stationary Hold window
- "别用小行星特效" -> downgrades stereographic Tiny-Planet back to natural Panini/rectilinear
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.creative import CreativeLockError, CreativeProjectStore
from agent360.cinematography.event_camera import plan_event_synchronized_camera
from agent360.director_v2.global_optimizer import optimize_global_sequence
from agent360.director_v2.intent import parse_edit_intent_v2
from agent360.director_v2.shot_pool import UnifiedShotPool
from agent360.editing_skills.registry import EditingSkillRegistry
from agent360.highlight.spatial_v2 import yaw_pitch_to_quaternion_wxyz
from agent360.qa.aesthetic_critic import run_bounded_aesthetic_rework
from agent360.qa.incremental import IncrementalRenderDAG, RenderNodeState
from agent360.qa.multi_level_critic import evaluate_film_critic_l4, run_multi_level_director_rework
from agent360.task_versions import TaskVersionStore
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2, resolve_three_spans
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe

REVISION_SCHEMA = "vidovo.task-revision/1"


class RevisionTargetError(ValueError):
    """A local revision was not applied because its target is unknown or ambiguous."""


class RevisionConflictError(ValueError):
    pass


class RevisionLockError(ValueError):
    pass


class RevisionEvidenceError(ValueError):
    pass


_CN_NUM_MAP = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


class RevisionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction: str
    pace: Optional[Literal["fast", "medium", "slow"]] = None
    max_angular_speed_deg_s: Optional[float] = Field(default=None, gt=0.0)
    aspect_ratio: Optional[Literal["16:9", "9:16", "1:1"]] = None
    target_duration_seconds: Optional[int] = Field(default=None, gt=0)
    keep_subjects: list[str] = Field(default_factory=list)
    exclude_subjects: list[str] = Field(default_factory=list)
    deduplicate_strong: bool = False
    remove_shot_ids: list[str] = Field(default_factory=list)
    reframe_shot_ids: list[str] = Field(default_factory=list)
    preserve_original_motion: bool = False
    # v1.23 conversational Direct-mode local slots
    target_shot_ordinal: Optional[int] = None
    target_section: Optional[Literal["opening", "middle", "climax", "ending"]] = None
    yaw_delta_deg: Optional[float] = None
    pitch_delta_deg: Optional[float] = None
    hfov_delta_deg: Optional[float] = None
    viewpoint_role: Optional[str] = None
    environment_query: Optional[str] = None
    requires_spatial_evidence: bool = False
    evidence_refs: list[str] = Field(default_factory=list)
    motion_adjustment: Optional[Literal["hold_static", "slow_down_motion", "add_hold_dwell"]] = None
    shot_duration_delta_sec: Optional[float] = None
    rhythm_formula_override: Optional[str] = None
    disable_tiny_planet: bool = False
    minimal_transitions: bool = False
    actions_summary: list[str] = Field(default_factory=list)


def _wrap_yaw(yaw_deg: float) -> float:
    return ((yaw_deg + 180.0) % 360.0) - 180.0


def parse_revision_instruction(instruction: str) -> RevisionPlan:
    """Parse rich conversational natural-language revision instructions into an executable RevisionPlan."""
    text = instruction.strip()
    lower = text.lower()
    actions: list[str] = []

    # 0. Shot ordinal / section selector ("第2个镜头", "第二个镜头", "shot 2", "开头", "最后一个镜头")
    target_ordinal: Optional[int] = None
    target_section: Optional[Literal["opening", "middle", "climax", "ending"]] = None
    m_ord = re.search(r"第\s*(\d+|[一二两三四五六七八九十])\s*(?:个|条|段)?\s*(?:镜头|片段|画面)", text)
    if not m_ord:
        m_ord = re.search(r"\b(?:shot|clip)\s*#?(\d+)\b", lower)
    if m_ord:
        tok = m_ord.group(1)
        target_ordinal = int(tok) if tok.isdigit() else _CN_NUM_MAP.get(tok, 1)
        actions.append(f"target_shot_ordinal:{target_ordinal}")
    elif any(k in lower for k in ("第一个镜头", "开头镜头", "片头镜头", "first shot")):
        target_ordinal = 1
        target_section = "opening"
        actions.append("target_shot_ordinal:1")
    elif any(k in lower for k in ("最后一个镜头", "结尾镜头", "收尾镜头", "last shot")):
        target_ordinal = -1
        target_section = "ending"
        actions.append("target_shot_ordinal:-1")
    elif any(k in lower for k in ("这里", "这个镜头", "当前镜头", "this shot", "this clip")) and not any(
        k in lower for k in ("所有", "全部", "整体", "整条")
    ):
        target_ordinal = 1
        actions.append("target_shot_ordinal:1")

    if target_section is None:
        if any(k in lower for k in ("前面", "开头", "片头", "opening", "intro")):
            target_section = "opening"
            actions.append("target_section:opening")
        elif any(k in lower for k in ("高潮", "最精彩", "climax", "peak")):
            target_section = "climax"
            actions.append("target_section:climax")
        elif any(k in lower for k in ("结尾", "最后", "收尾", "ending", "outro")):
            target_section = "ending"
            actions.append("target_section:ending")

    # 1. Pace / speed feel (avoid misclassifying "转得太快" as fast pace!)
    pace: Optional[Literal["fast", "medium", "slow"]] = None
    camera_too_fast = any(k in lower for k in ("转得太快", "转太快", "摇得太快", "运镜太快", "pan too fast", "turns too fast"))
    if not camera_too_fast and any(
        k in lower
        for k in ("速度感", "节奏更快", "增加一点节奏", "增加节奏", "更快", "快一点", "动感", "前面太平", "faster", "more speed", "punchier", "energetic")
    ):
        pace = "fast"
        actions.append("set_pace:fast")
    elif any(k in lower for k in ("节奏慢一点", "更慢", "舒缓", "电影感", "slower", "calmer", "cinematic slow")):
        pace = "slow"
        actions.append("set_pace:slow")

    # 2. Motion rotation limit & fine motion adjustment ("转得太快", "多停一会儿", "固定机位")
    max_speed: Optional[float] = None
    motion_adj: Optional[Literal["hold_static", "slow_down_motion", "add_hold_dwell"]] = None
    if any(k in lower for k in ("不要运镜", "固定机位", "静止取景", "别动镜头", "hold camera", "static camera")):
        motion_adj = "hold_static"
        max_speed = 2.0
        actions.append("motion_adjustment:hold_static")
    elif camera_too_fast or any(k in lower for k in ("运镜慢一点", "慢一点转", "转慢点", "slow down camera")):
        motion_adj = "slow_down_motion"
        max_speed = 18.0
        actions.append("motion_adjustment:slow_down_motion")
    elif any(k in lower for k in ("多停一会儿", "停留久一点", "多停留", "hold longer")):
        motion_adj = "add_hold_dwell"
        actions.append("motion_adjustment:add_hold_dwell")

    if any(k in lower for k in ("不要有大幅旋转", "不要大幅旋转", "减少旋转", "稳一点", "no big rotation", "less rotation", "smoother", "reduce spin")):
        max_speed = min(max_speed or 28.0, 28.0)
        actions.append("clamp_angular_speed:28.0deg/s")

    # 3. Directional camera re-aiming & viewpoint role ("不要跟着我，转过去看看海", "往右转30度", "拉远/特写")
    yaw_delta: Optional[float] = None
    pitch_delta: Optional[float] = None
    hfov_delta: Optional[float] = None
    vp_role: Optional[str] = None
    environment_query: Optional[str] = None

    m_deg = re.search(r"(?:往|向)?(左|右|上|下)[^0-9]{0,4}(\d+)\s*(?:度|deg)", lower)
    if m_deg:
        dir_tok, deg_val = m_deg.group(1), float(m_deg.group(2))
        if dir_tok == "右":
            yaw_delta = deg_val
        elif dir_tok == "左":
            yaw_delta = -deg_val
        elif dir_tok == "上":
            pitch_delta = deg_val
        elif dir_tok == "下":
            pitch_delta = -deg_val
        actions.append(f"reaim_{dir_tok}:{deg_val}deg")
    else:
        if any(k in lower for k in ("不要跟着我", "别跟着我", "转过去看", "看看海", "看看风景", "看周围", "look at the sea", "look around")):
            vp_role = "environment_view"
            hfov_delta = 12.0
            environment_query = "sea" if any(k in lower for k in ("海", "sea")) else "environment"
            actions.append(f"request_observed_viewpoint:{environment_query}")
        elif any(k in lower for k in ("往右转", "向右转", "往右看", "向右看", "pan right", "look right")):
            yaw_delta = 35.0
            actions.append("yaw_delta:+35.0deg")
        elif any(k in lower for k in ("往左转", "向左转", "往左看", "向左看", "pan left", "look left")):
            yaw_delta = -35.0
            actions.append("yaw_delta:-35.0deg")

        if any(k in lower for k in ("向上看", "抬头看", "看天空", "tilt up", "look up")):
            pitch_delta = 18.0
            actions.append("pitch_delta:+18.0deg")
        elif any(k in lower for k in ("向下看", "低头看", "tilt down", "look down")):
            pitch_delta = -14.0
            actions.append("pitch_delta:-14.0deg")

    if any(k in lower for k in ("自然反应", "人物反应", "表情", "reaction")):
        vp_role = "reaction_view"
        actions.append("switch_viewpoint:reaction_view")
    elif any(k in lower for k in ("细节", "手部", "特写", "close up", "detail")):
        vp_role = vp_role or "detail_view"
        hfov_delta = -18.0
        actions.append("adjust_fov:tight_detail(-18deg)")
    elif any(k in lower for k in ("拉远一点", "广一点", "更广", "wider", "zoom out")):
        hfov_delta = 15.0
        actions.append("adjust_fov:wider(+15deg)")
    elif any(k in lower for k in ("拉近一点", "近一点", "zoom in", "tighter")):
        hfov_delta = -15.0
        actions.append("adjust_fov:tighter(-15deg)")

    # 4. Single-shot duration tweak vs global target duration
    shot_dur_delta: Optional[float] = None
    m_local_ext = re.search(r"(?:延长|多留|加长|extend)\s*(\d+(?:\.\d+)?)\s*(?:秒|s|sec)", lower)
    m_local_shr = re.search(r"(?:缩短|剪短|减少|shorten)\s*(\d+(?:\.\d+)?)\s*(?:秒|s|sec)", lower)
    if m_local_ext:
        shot_dur_delta = float(m_local_ext.group(1))
        actions.append(f"shot_duration_delta:+{shot_dur_delta}s")
    elif m_local_shr:
        shot_dur_delta = -float(m_local_shr.group(1))
        actions.append(f"shot_duration_delta:{shot_dur_delta}s")
    elif any(k in lower for k in ("保留久一点", "留久一点", "长一点", "多放一会儿", "keep this shot longer")):
        shot_dur_delta = 1.8
        actions.append("shot_duration_delta:+1.8s")
    elif any(k in lower for k in ("剪短一点", "短一点", "切快点", "make this shot shorter")) and target_ordinal is not None:
        shot_dur_delta = -1.2
        actions.append("shot_duration_delta:-1.2s")

    dur_s: Optional[int] = None
    if shot_dur_delta is None:
        m_dur = re.search(r"(\d+)\s*(?:秒|s|sec|seconds?)", lower)
        if m_dur:
            dur_s = max(1, int(m_dur.group(1)))
            actions.append(f"set_target_duration:{dur_s}s")

    # 5. Aspect ratio
    ar: Optional[Literal["16:9", "9:16", "1:1"]] = None
    if any(k in lower for k in ("竖屏", "9:16", "vertical", "shorts", "reels", "抖音", "小红书")):
        ar = "9:16"
        actions.append("set_aspect_ratio:9:16")
    elif any(k in lower for k in ("横屏", "16:9", "horizontal", "landscape", "youtube")):
        ar = "16:9"
        actions.append("set_aspect_ratio:16:9")
    elif any(k in lower for k in ("方形", "1:1", "square")):
        ar = "1:1"
        actions.append("set_aspect_ratio:1:1")

    # 6. Rhythm formula & creative effect restraint ("两短一长", "别用小行星", "别用花哨的转场")
    rhythm_override: Optional[str] = None
    if "两短一长" in lower or "two short one long" in lower:
        rhythm_override = "two_short_one_long"
        actions.append("rhythm_formula:two_short_one_long")
    elif "多短一长" in lower:
        rhythm_override = "ramp_out_release"
        actions.append("rhythm_formula:ramp_out_release")
    elif any(k in lower for k in ("蓄力", "静默爆发", "silence before drop")):
        rhythm_override = "three_stage_silence_drop"
        actions.append("rhythm_formula:three_stage_silence_drop")

    no_tiny_planet = any(k in lower for k in ("别用小行星", "不要小行星", "去掉小行星", "no tiny planet", "remove tiny planet"))
    if no_tiny_planet:
        actions.append("disable_tiny_planet:true")

    min_trans = any(k in lower for k in ("别用花哨", "不要花哨", "少特效", "不要特效", "自然切", "no flashy transition"))
    if min_trans:
        actions.append("minimal_transitions:true")

    # 7. Subject retention / exclusion
    keep_subjects: list[str] = []
    exclude_subjects: list[str] = []
    for token, canonical in (
        ("女儿", "daughter"),
        ("daughter", "daughter"),
        ("孩子", "child"),
        ("child", "child"),
        ("宝宝", "baby"),
        ("狗", "dog"),
        ("dog", "dog"),
        ("猫", "cat"),
        ("cat", "cat"),
    ):
        if token in lower:
            if any(neg in lower for neg in (f"不要{token}", f"删掉{token}", f"remove {token}", f"exclude {token}")):
                if canonical not in exclude_subjects:
                    exclude_subjects.append(canonical)
                    actions.append(f"exclude_subject:{canonical}")
            else:
                if canonical not in keep_subjects:
                    keep_subjects.append(canonical)
                    actions.append(f"keep_subject:{canonical}")

    # 8. Deduplication & explicit shot IDs
    dedup = any(k in lower for k in ("重复", "删掉重复", "去重", "duplicate", "repetitive", "redundant"))
    if dedup:
        actions.append("deduplicate_strong:true")

    remove_ids = re.findall(r"(?:删掉|删除|移除|remove|drop)\s+([a-zA-Z0-9_\-]+)", text, re.IGNORECASE)
    reframe_ids = re.findall(r"(?:重新取景|重拍|构图|reframe)\s+([a-zA-Z0-9_\-]+)", text, re.IGNORECASE)
    preserve_motion = any(k in lower for k in ("保留原运镜", "不要改运镜", "keep original motion"))
    if preserve_motion:
        actions.append("preserve_original_motion:true")

    return RevisionPlan(
        instruction=text,
        pace=pace,
        max_angular_speed_deg_s=max_speed,
        aspect_ratio=ar,
        target_duration_seconds=dur_s,
        keep_subjects=keep_subjects,
        exclude_subjects=exclude_subjects,
        deduplicate_strong=dedup,
        remove_shot_ids=remove_ids,
        reframe_shot_ids=reframe_ids,
        preserve_original_motion=preserve_motion,
        target_shot_ordinal=target_ordinal,
        target_section=target_section,
        yaw_delta_deg=yaw_delta,
        pitch_delta_deg=pitch_delta,
        hfov_delta_deg=hfov_delta,
        viewpoint_role=vp_role,
        environment_query=environment_query,
        requires_spatial_evidence=environment_query is not None,
        motion_adjustment=motion_adj,
        shot_duration_delta_sec=shot_dur_delta,
        rhythm_formula_override=rhythm_override,
        disable_tiny_planet=no_tiny_planet,
        minimal_transitions=min_trans,
        actions_summary=actions or ["general_semantic_refinement"],
    )


def _resolve_semantic_viewpoint(
    shot: CandidateShotV2,
    rev_plan: RevisionPlan,
    spatial_evidence: Optional[dict[str, Any]],
) -> RevisionPlan:
    if not rev_plan.requires_spatial_evidence:
        return rev_plan
    if not isinstance(shot.framing_recipe, ViewpointRecipe):
        raise RevisionEvidenceError("planar footage cannot create a new physical observation direction")
    evidence = spatial_evidence or {}
    shot_evidence = evidence.get(shot.shot_id) or evidence.get(shot.event_id) or {}
    target = shot_evidence.get(rev_plan.environment_query or "environment") if isinstance(shot_evidence, dict) else None
    if not isinstance(target, dict) or target.get("yaw_deg") is None:
        raise RevisionEvidenceError(
            f"observed direction for {rev_plan.environment_query!r} is unavailable; no revision was applied"
        )
    yaw_delta = _wrap_yaw(float(target["yaw_deg"]) - shot.framing_recipe.yaw_deg)
    pitch_delta = rev_plan.pitch_delta_deg
    if target.get("pitch_deg") is not None:
        pitch_delta = float(target["pitch_deg"]) - shot.framing_recipe.pitch_deg
    return rev_plan.model_copy(
        update={
            "yaw_delta_deg": yaw_delta,
            "pitch_delta_deg": pitch_delta,
            "evidence_refs": [str(item) for item in (target.get("evidence_refs") or [])],
        }
    )


def _apply_local_shot_surgery(shot: CandidateShotV2, rev_plan: RevisionPlan) -> CandidateShotV2:
    """Apply conversational yaw/pitch/FOV re-aiming, motion slowing/holding, or duration tweaks to ONE target shot."""
    updated = shot.model_copy(deep=True)
    ed = updated.edit_span or updated.source_range
    s_ns, e_ns = ed.start_ns, ed.end_ns

    # 1. Single-shot duration delta
    if rev_plan.shot_duration_delta_sec is not None:
        delta_ns = int(round(rev_plan.shot_duration_delta_sec * 1_000_000_000))
        usable = updated.usable_span or updated.source_range
        new_dur = max(600_000_000, min(usable.duration_ns, (e_ns - s_ns) + delta_ns))
        updated = resolve_three_spans(updated, desired_edit_duration_ns=new_dur)
        ed = updated.edit_span or updated.source_range
        s_ns, e_ns = ed.start_ns, ed.end_ns

    # 2. Viewpoint re-aiming / FOV / Tiny-Planet removal
    if isinstance(updated.framing_recipe, ViewpointRecipe):
        vp = updated.framing_recipe
        new_yaw = _wrap_yaw(vp.yaw_deg + (rev_plan.yaw_delta_deg or 0.0))
        new_pitch = max(-38.0, min(50.0, vp.pitch_deg + (rev_plan.pitch_delta_deg or 0.0)))
        new_fov = max(42.0, min(115.0, vp.hfov_deg + (rev_plan.hfov_delta_deg or 0.0)))
        new_proj = vp.projection_mode
        if rev_plan.disable_tiny_planet and new_proj == "stereographic":
            new_proj = "panini"
            new_fov = min(102.0, new_fov)
        elif new_fov >= 94.0 and new_proj == "rectilinear":
            new_proj = "panini"

        vp_changed = (
            abs(_wrap_yaw(new_yaw - vp.yaw_deg)) > 1e-3
            or abs(new_pitch - vp.pitch_deg) > 1e-3
            or abs(new_fov - vp.hfov_deg) > 1e-3
            or new_proj != vp.projection_mode
        )
        if vp_changed:
            new_vp = vp.model_copy(
                update={
                    "yaw_deg": round(new_yaw, 2),
                    "pitch_deg": round(new_pitch, 2),
                    "hfov_deg": round(new_fov, 2),
                    "projection_mode": new_proj,
                }
            )
            q_new = yaw_pitch_to_quaternion_wxyz(new_yaw, new_pitch, new_vp.roll_deg)
            ev_cam = plan_event_synchronized_camera(
                updated.shot_id,
                s_ns,
                e_ns,
                motion_intent="hold" if rev_plan.motion_adjustment == "hold_static" else "reveal",
                start_viewpoint=vp if rev_plan.motion_adjustment != "hold_static" else new_vp,
                target_viewpoint=new_vp,
                move_duration_ns=max(800_000_000, int((e_ns - s_ns) * 0.55)),
            )
            updated = updated.model_copy(
                update={
                    "framing_recipe": new_vp,
                    "motion_recipe": ev_cam["trajectory"],
                    "render_state": "PLANNED",
                }
            )

    # 3. Motion slowing or Hold dwell expansion (even when viewpoint angle didn't change)
    if rev_plan.motion_adjustment is not None and isinstance(updated.motion_recipe, QuaternionTrajectory):
        qt = updated.motion_recipe
        if rev_plan.motion_adjustment == "hold_static" and qt.keyframes:
            k0 = qt.keyframes[0]
            static_qt = qt.model_copy(
                update={
                    "motion_type": "static",
                    "max_angular_speed_deg_s": 0.0,
                    "keyframes": [
                        k0.model_copy(update={"media_time_ns": s_ns, "easing": "hold"}),
                        k0.model_copy(update={"media_time_ns": e_ns, "easing": "hold"}),
                    ],
                }
            )
            updated = updated.model_copy(update={"motion_recipe": static_qt, "render_state": "PLANNED"})
        elif rev_plan.motion_adjustment in ("slow_down_motion", "add_hold_dwell") and len(qt.keyframes) >= 2:
            k_first, k_last = qt.keyframes[0], qt.keyframes[-1]
            # Smooth slow-down with 30% stationary hold at end so viewer can observe target framing
            hold_split = s_ns + int((e_ns - s_ns) * (0.65 if rev_plan.motion_adjustment == "add_hold_dwell" else 0.80))
            slow_kfs = [
                QuaternionKeyframe(
                    media_time_ns=s_ns,
                    quaternion_wxyz=k_first.quaternion_wxyz,
                    hfov_deg=k_first.hfov_deg,
                    easing="ease_in_out",
                ),
                QuaternionKeyframe(
                    media_time_ns=max(s_ns + 100_000_000, min(e_ns - 50_000_000, hold_split)),
                    quaternion_wxyz=k_last.quaternion_wxyz,
                    hfov_deg=k_last.hfov_deg,
                    easing="hold",
                ),
                QuaternionKeyframe(
                    media_time_ns=e_ns,
                    quaternion_wxyz=k_last.quaternion_wxyz,
                    hfov_deg=k_last.hfov_deg,
                    easing="hold",
                ),
            ]
            new_spd = round(min(qt.max_angular_speed_deg_s * 0.55, rev_plan.max_angular_speed_deg_s or 18.0), 2)
            updated = updated.model_copy(
                update={
                    "motion_recipe": qt.model_copy(update={"keyframes": slow_kfs, "max_angular_speed_deg_s": new_spd}),
                    "render_state": "PLANNED",
                }
            )

    return updated


def _assert_changed_shots_unlocked(
    store: CreativeProjectStore,
    previous: Optional[dict[str, Any]],
    final_shots: Sequence[CandidateShotV2],
) -> None:
    previous_shots = (previous.get("state") or {}).get("shots") if previous else None
    if not previous_shots:
        return
    final_by_id = {shot.shot_id: shot for shot in final_shots}
    for raw in previous_shots:
        old = CandidateShotV2.model_validate(raw)
        new = final_by_id.get(old.shot_id)
        if new is None or new != old:
            try:
                store.assert_shot_mutable(old.shot_id)
            except CreativeLockError as error:
                raise RevisionLockError(str(error)) from error


def apply_semantic_revision(
    *,
    workspace: Path,
    instruction: str,
    candidate_pool: Sequence[CandidateShotV2],
    prior_render_nodes: Optional[dict[str, RenderNodeState]] = None,
    base_output_config: Optional[dict[str, Any]] = None,
    target_shot_id: Optional[str] = None,
    base_version_id: Optional[str] = None,
    dry_run: bool = False,
    spatial_evidence: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """AG-001 & UX-02: Execute a semantic NL revision, compute incremental dirty DAG, and persist new version."""
    rev_plan = parse_revision_instruction(instruction)
    version_store = TaskVersionStore(workspace)
    creative_store = CreativeProjectStore(workspace)
    prev_ver = version_store.current()
    if base_version_id is not None and (prev_ver is None or prev_ver.get("version_id") != base_version_id):
        actual = prev_ver.get("version_id") if prev_ver else None
        raise RevisionConflictError(f"stale base_version_id: expected {base_version_id}, current {actual}")
    prev_output_cfg = dict((prev_ver.get("state") or {}).get("output_config") or {}) if prev_ver else {}
    output_cfg = {**prev_output_cfg, **(base_output_config or {})}
    if rev_plan.aspect_ratio:
        output_cfg["aspect_ratio"] = rev_plan.aspect_ratio
    if rev_plan.target_duration_seconds:
        output_cfg["target_duration_seconds"] = rev_plan.target_duration_seconds
    if rev_plan.pace:
        output_cfg["pace"] = rev_plan.pace
    output_cfg.setdefault("aspect_ratio", "16:9")

    is_surgical_local = (
        (rev_plan.target_shot_ordinal is not None or target_shot_id is not None)
        and rev_plan.aspect_ratio is None
        and rev_plan.target_duration_seconds is None
        and rev_plan.pace is None
        and not rev_plan.keep_subjects
        and not rev_plan.exclude_subjects
        and not rev_plan.deduplicate_strong
        and not rev_plan.remove_shot_ids
    )

    # Surgical Direct-mode single-shot path: modify ONLY the targeted shot, leaving sibling shots untouched!
    if is_surgical_local:
        prev_shots_raw = (prev_ver.get("state") or {}).get("shots") if prev_ver else None
        if prev_shots_raw:
            base_seq = [CandidateShotV2.model_validate(s) for s in prev_shots_raw]
        elif prior_render_nodes:
            ordered_ids = list(prior_render_nodes.keys())
            by_pool_id = {c.shot_id: c for c in candidate_pool}
            base_seq = [by_pool_id[sid] for sid in ordered_ids if sid in by_pool_id] or list(candidate_pool)
        else:
            base_seq = list(candidate_pool)

        if not base_seq:
            raise RevisionTargetError("local revision target is unavailable: no shots in the current version")
        if target_shot_id is not None:
            matches = [index for index, shot in enumerate(base_seq) if shot.shot_id == target_shot_id]
            if len(matches) != 1:
                raise RevisionTargetError(
                    f"target_shot_id {target_shot_id!r} matched {len(matches)} shots; no revision was applied"
                )
            target_idx = matches[0]
        else:
            ord_val = rev_plan.target_shot_ordinal or 1
            if ord_val == -1:
                target_idx = len(base_seq) - 1
            elif 1 <= ord_val <= len(base_seq):
                target_idx = ord_val - 1
            else:
                raise RevisionTargetError(
                    f"shot ordinal {ord_val} out of range for {len(base_seq)} shots; no revision was applied"
                )
        try:
            creative_store.assert_shot_mutable(base_seq[target_idx].shot_id)
        except CreativeLockError as error:
            raise RevisionLockError(str(error)) from error
        final_shots = list(base_seq)
        rev_plan = _resolve_semantic_viewpoint(base_seq[target_idx], rev_plan, spatial_evidence)
        final_shots[target_idx] = _apply_local_shot_surgery(final_shots[target_idx], rev_plan)

        intent_local = parse_edit_intent_v2(
            instruction,
            target_duration_seconds=output_cfg.get("target_duration_seconds"),
            aspect_ratio=output_cfg.get("aspect_ratio"),
        )
        pool_local = UnifiedShotPool()
        for s in final_shots:
            pool_local.add(s)
        seq_plan, brief = optimize_global_sequence(pool_local, intent_local)
        dag = IncrementalRenderDAG(prior_render_nodes)
        inc_plan = dag.diff(final_shots, output_config=output_cfg)
        reg = EditingSkillRegistry.load_default()
        fc_rep = evaluate_film_critic_l4(final_shots, brief, candidate_pool=candidate_pool, skill_registry=reg)

        version_state = {
            "output_config": output_cfg,
            "creative_brief": brief.model_dump(mode="json", by_alias=True),
            "director_plan": seq_plan.model_dump(mode="json", by_alias=True),
            "shots": [s.model_dump(mode="json", by_alias=True) for s in final_shots],
            "incremental_render_plan": inc_plan.model_dump(mode="json", by_alias=True),
            "film_critic": fc_rep.model_dump(mode="json", by_alias=True),
        }
        version_entry = None
        creative_revision = None
        if not dry_run:
            version_entry = version_store.record_version(
                prompt=instruction,
                state=version_state,
                revision_plan=rev_plan.model_dump(mode="json"),
                note=", ".join(rev_plan.actions_summary),
            )
            for shot in final_shots:
                creative_store.ensure_candidate(shot)
            creative_revision = creative_store.load().revision
        return {
            "schema": REVISION_SCHEMA,
            "version_id": version_entry["version_id"] if version_entry else None,
            "parent_version_id": version_entry["parent_version_id"] if version_entry else (prev_ver or {}).get("version_id"),
            "target_shot_id": base_seq[target_idx].shot_id,
            "base_version_id": base_version_id,
            "dry_run": dry_run,
            "creative_project_revision": creative_revision,
            "revision_plan": rev_plan.model_dump(mode="json"),
            "output_config": output_cfg,
            "selected_shot_ids": [s.shot_id for s in final_shots],
            "reused_shot_ids": inc_plan.reused_shot_ids,
            "dirty_shot_ids": inc_plan.dirty_shot_ids,
            "timeline_dirty": inc_plan.timeline_dirty,
            "rework_outcome": "DRY_RUN" if dry_run else "SURGICAL_LOCAL_APPLIED",
            "film_critic_verdict": fc_rep.verdict,
            "film_critic_mos9": fc_rep.mos9.mean_mos,
            "creative_brief": brief.model_dump(mode="json", by_alias=True),
        }

    # Global / multi-constraint revision path
    filtered_pool: list[CandidateShotV2] = []
    removed_set = set(rev_plan.remove_shot_ids)
    reframe_set = set(rev_plan.reframe_shot_ids)

    for shot in candidate_pool:
        if shot.shot_id in removed_set:
            continue
        if rev_plan.exclude_subjects and (set(shot.subject_ids) & set(rev_plan.exclude_subjects)):
            continue
        updated = shot
        if rev_plan.disable_tiny_planet and isinstance(updated.framing_recipe, ViewpointRecipe) and updated.framing_recipe.projection_mode == "stereographic":
            updated = updated.model_copy(
                update={
                    "framing_recipe": updated.framing_recipe.model_copy(
                        update={"projection_mode": "panini", "hfov_deg": min(102.0, updated.framing_recipe.hfov_deg)}
                    ),
                    "render_state": "PLANNED",
                }
            )
        if (
            rev_plan.max_angular_speed_deg_s is not None
            and isinstance(updated.motion_recipe, QuaternionTrajectory)
            and updated.motion_recipe.max_angular_speed_deg_s > rev_plan.max_angular_speed_deg_s
        ):
            clamped_traj = updated.motion_recipe.model_copy(
                update={"max_angular_speed_deg_s": rev_plan.max_angular_speed_deg_s}
            )
            updated = updated.model_copy(update={"motion_recipe": clamped_traj, "render_state": "PLANNED"})
        if shot.shot_id in reframe_set:
            updated = updated.model_copy(update={"render_state": "PLANNED"})
        filtered_pool.append(updated)

    intent = parse_edit_intent_v2(
        instruction,
        target_duration_seconds=output_cfg.get("target_duration_seconds"),
        aspect_ratio=output_cfg.get("aspect_ratio"),
        preferences={
            "include_subjects": rev_plan.keep_subjects,
            "exclude_subjects": rev_plan.exclude_subjects,
            "deduplicate_strong": rev_plan.deduplicate_strong,
            "preserve_original_motion": rev_plan.preserve_original_motion,
        },
    )
    if rev_plan.pace:
        intent = intent.model_copy(update={"pace": rev_plan.pace})

    unrestricted_intent = intent.model_copy(update={"include_subjects": []})
    pool = UnifiedShotPool()
    by_id: dict[str, CandidateShotV2] = {}
    for s in filtered_pool:
        enriched = pool.add(s)
        by_id[enriched.shot_id] = enriched

    seq_plan, brief = optimize_global_sequence(pool, unrestricted_intent)
    if rev_plan.rhythm_formula_override:
        brief = brief.model_copy(update={"rhythm_formula": rev_plan.rhythm_formula_override})  # type: ignore[arg-type]
    chosen_shots = [by_id[ps.shot_id] for ps in seq_plan.shots if ps.shot_id in by_id]

    rework = run_bounded_aesthetic_rework(
        chosen_shots,
        candidate_pool=filtered_pool,
        required_subjects=rev_plan.keep_subjects,
        max_rounds=3,
        max_angular_speed_deg_s=rev_plan.max_angular_speed_deg_s or 55.0,
    )
    aes_shots = [CandidateShotV2.model_validate(s) for s in rework["shots"]]

    # Also pass through Multi-Level Film Critic rework (E01-E16 + EditingSkillRegistry)
    reg = EditingSkillRegistry.load_default()
    ml_rework = run_multi_level_director_rework(
        aes_shots,
        brief,
        candidate_pool=filtered_pool,
        required_subjects=rev_plan.keep_subjects,
        skill_registry=reg,
    )
    final_shots = ml_rework.revised_shots
    _assert_changed_shots_unlocked(creative_store, prev_ver, final_shots)

    dag = IncrementalRenderDAG(prior_render_nodes)
    inc_plan = dag.diff(final_shots, output_config=output_cfg)

    version_state = {
        "output_config": output_cfg,
        "creative_brief": brief.model_dump(mode="json", by_alias=True),
        "director_plan": seq_plan.model_dump(mode="json", by_alias=True),
        "shots": [s.model_dump(mode="json", by_alias=True) for s in final_shots],
        "incremental_render_plan": inc_plan.model_dump(mode="json", by_alias=True),
        "film_critic": ml_rework.final_report.model_dump(mode="json", by_alias=True),
    }
    version_entry = None
    creative_revision = None
    if not dry_run:
        version_entry = version_store.record_version(
            prompt=instruction,
            state=version_state,
            revision_plan=rev_plan.model_dump(mode="json"),
            note=", ".join(rev_plan.actions_summary),
        )
        for shot in final_shots:
            creative_store.ensure_candidate(shot)
        creative_revision = creative_store.load().revision

    return {
        "schema": REVISION_SCHEMA,
        "version_id": version_entry["version_id"] if version_entry else None,
        "parent_version_id": version_entry["parent_version_id"] if version_entry else (prev_ver or {}).get("version_id"),
        "target_shot_id": target_shot_id,
        "base_version_id": base_version_id,
        "dry_run": dry_run,
        "creative_project_revision": creative_revision,
        "revision_plan": rev_plan.model_dump(mode="json"),
        "output_config": output_cfg,
        "selected_shot_ids": [s.shot_id for s in final_shots],
        "reused_shot_ids": inc_plan.reused_shot_ids,
        "dirty_shot_ids": inc_plan.dirty_shot_ids,
        "timeline_dirty": inc_plan.timeline_dirty,
        "rework_outcome": "DRY_RUN" if dry_run else rework["outcome"],
        "film_critic_verdict": ml_rework.final_report.verdict,
        "film_critic_mos9": ml_rework.final_report.mos9.mean_mos,
        "creative_brief": brief.model_dump(mode="json", by_alias=True),
    }
