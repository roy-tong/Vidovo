"""18-video knowledge index, pull-film ReferenceShot model, and non-mechanical style transfer."""
from __future__ import annotations

from typing import Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.director_v2.creative_director import (
    CreativeBrief,
    NarrativeStructureStrategy,
    build_causal_creative_brief,
)
from agent360.director_v2.intent import EditIntentContractV2
from agent360.director_v2.rhythm_and_sound import plan_five_axis_rhythm_timeline
from agent360.director_v2.sequence_groups import (
    compile_shot_groups_to_sequence_plan,
    plan_shot_groups,
)
from agent360.v2.contracts import CandidateShotV2

BenchmarkSuite6Name = Literal[
    "HighlightBench",
    "ReframeBench",
    "MotionBench",
    "SequenceBench",
    "FilmBench",
    "AgentBench",
]

RECOMMENDED_BENCHMARK_SCALES: dict[BenchmarkSuite6Name, int] = {
    "HighlightBench": 100,
    "ReframeBench": 100,
    "MotionBench": 60,
    "SequenceBench": 60,
    "FilmBench": 30,
    "AgentBench": 50,
}

ExperimentArm = Literal[
    "A_baseline_top_k",
    "B_multi_role_and_event_camera",
    "C_full_ai_director_skills",
    "D_competitor_template_adapter",
    "E_human_reference",
]


class TutorialKnowledgeIndexEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=1, le=18)
    bv_id: str
    title_topic: str
    domain: Literal["panoramic_360", "professional_editing_craft"]
    core_knowledge: list[str]
    timestamp_anchors: list[str]
    target_modules: list[str]
    priority: Literal["P0", "P1", "P2"]


# BENCH-01: Complete 18-video knowledge source & timestamp anchor index
BILIBILI_18_KNOWLEDGE_INDEX: tuple[TutorialKnowledgeIndexEntry, ...] = (
    TutorialKnowledgeIndexEntry(
        index=1,
        bv_id="BV1d3Yi6jEr6",
        title_topic="达芬奇全景后期",
        domain="panoramic_360",
        core_knowledge=["投影切换", "缓进缓出曲线控制", "代理工作流", "全景色彩管理"],
        timestamp_anchors=["01:15", "04:30", "08:10"],
        target_modules=["uep.reproject", "uep.color", "cinematography.event_camera"],
        priority="P1",
    ),
    TutorialKnowledgeIndexEntry(
        index=2,
        bv_id="BV1g56sBHExS",
        title_topic="全景后期全流程",
        domain="panoramic_360",
        core_knowledge=["构图锁定与方向锁定", "运镜前后静止保持", "线性平滑运镜", "单机同音轨多视角对话"],
        timestamp_anchors=["02:05", "05:40", "09:20", "12:15"],
        target_modules=["cinematography.event_camera", "cinematography.dialogue_multicam"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=3,
        bv_id="BV1Y1sse1E5k",
        title_topic="Insta360 剪辑体验",
        domain="panoramic_360",
        core_knowledge=["AI取景与体感取景对比", "1:1现场重温乐趣", "模板化成片不足"],
        timestamp_anchors=["01:50", "04:45", "07:30"],
        target_modules=["cinematography.freeview_recorder", "discovery_v2"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=4,
        bv_id="BV1QpYP6UEj4",
        title_topic="全景快速出片",
        domain="panoramic_360",
        core_knowledge=["关键帧结束与演员动作同步", "广角边缘人体畸变规避", "景别意识", "配乐试配"],
        timestamp_anchors=["01:30", "03:55", "06:20"],
        target_modules=["cinematography.event_camera", "cinematography.fov_optimizer", "qa.multi_level_critic"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=5,
        bv_id="BV1p5WT6JEwE",
        title_topic="镜头组接与蒙太奇",
        domain="professional_editing_craft",
        core_knowledge=["以镜头组为表达单元", "情绪积累", "呼吸感留白"],
        timestamp_anchors=["00:55", "03:40", "06:15"],
        target_modules=["director_v2.sequence_groups", "editing_skills"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=6,
        bv_id="BV17a766sE26",
        title_topic="镜头组接三段式公式",
        domain="professional_editing_craft",
        core_knowledge=["蓄力 -> 静默 -> 爆发", "高潮前声音抽空制造反差"],
        timestamp_anchors=["00:45", "02:35", "04:50"],
        target_modules=["director_v2.sequence_groups", "director_v2.rhythm_and_sound"],
        priority="P1",
    ),
    TutorialKnowledgeIndexEntry(
        index=7,
        bv_id="BV1iSL16hEQT",
        title_topic="AI 视频剪辑思维",
        domain="professional_editing_craft",
        core_knowledge=["越轴与30度跳切判定", "风格化有意破规例外", "声音叙事表达"],
        timestamp_anchors=["01:20", "04:10", "07:05"],
        target_modules=["qa.multi_level_critic", "editing_skills.registry"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=8,
        bv_id="BV1fniyBVEjk",
        title_topic="素材挑选与动作拆解",
        domain="professional_editing_craft",
        core_knowledge=["泡茶连续动作节点拆解", "动作衔接", "剔除无效等待"],
        timestamp_anchors=["01:10", "03:25", "05:50"],
        target_modules=["v2.contracts", "understanding.shot_selection", "qa.multi_level_critic"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=9,
        bv_id="BV1AWnMzaEfo",
        title_topic="旅拍 Vlog 结构",
        domain="professional_editing_craft",
        core_knowledge=["分情绪、分内容、分节奏组织段落", "打破流水账"],
        timestamp_anchors=["01:05", "03:50", "06:40"],
        target_modules=["director_v2.creative_director", "editing_skills"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=10,
        bv_id="BV15T421v7eT",
        title_topic="镜头组节奏公式",
        domain="professional_editing_craft",
        core_knowledge=["两短一长", "多短一长", "极性景别对比"],
        timestamp_anchors=["00:50", "02:40", "05:10"],
        target_modules=["director_v2.sequence_groups", "director_v2.rhythm_and_sound"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=11,
        bv_id="BV1ga4y1p7C7",
        title_topic="Vlog 创作与导演意图",
        domain="professional_editing_craft",
        core_knowledge=["主题先行", "侧重点取舍", "悬念建立", "三幕式叙事"],
        timestamp_anchors=["01:15", "04:05", "07:20"],
        target_modules=["director_v2.creative_director"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=12,
        bv_id="BV1tt4y1i7p3",
        title_topic="趣味性剪辑与废片挽救",
        domain="professional_editing_craft",
        core_knowledge=["情绪停顿强调", "高个人价值微瑕素材挽救", "克制风格化"],
        timestamp_anchors=["01:00", "03:15", "05:45"],
        target_modules=["editing_skills", "director_v2.creative_director"],
        priority="P2",
    ),
    TutorialKnowledgeIndexEntry(
        index=13,
        bv_id="BV1Zp4y1a7ah",
        title_topic="空镜头的四大作用",
        domain="professional_editing_craft",
        core_knowledge=["交代环境", "时空转场", "渲染情绪", "视觉隐喻"],
        timestamp_anchors=["00:55", "02:50", "05:30"],
        target_modules=["v2.contracts", "director_v2.sequence_groups"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=14,
        bv_id="BV1uZ421E72h",
        title_topic="剪辑知识体系与拉片学习法",
        domain="professional_editing_craft",
        core_knowledge=["系统化剪辑知识树", "拉片解构视听语言而非机械模仿"],
        timestamp_anchors=["01:25", "04:30", "08:00"],
        target_modules=["editing_skills", "eval_v2.director_benchmarks", "cinematography.learn_edit"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=15,
        bv_id="BV1zp4y1Y7N7",
        title_topic="专业素材选择四标准",
        domain="professional_editing_craft",
        core_knowledge=["曝光与画质", "构图美感", "稳定有效运镜", "有效人物表演"],
        timestamp_anchors=["01:05", "03:30", "06:10"],
        target_modules=["v2.contracts", "qa.multi_level_critic"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=16,
        bv_id="BV1X5411m7YN",
        title_topic="五种音画组合与分段结构",
        domain="professional_editing_craft",
        core_knowledge=["唯美配乐段", "纪实配乐段", "口播叙事段", "图文信息段", "环境音效段"],
        timestamp_anchors=["01:10", "04:20", "07:45"],
        target_modules=["director_v2.creative_director", "director_v2.rhythm_and_sound"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=17,
        bv_id="BV1R54y1o7tG",
        title_topic="剪辑节奏的本质",
        domain="professional_editing_craft",
        core_knowledge=["节奏源于对比而非BPM", "画面内部运动与信息量决定时长", "高动态不叠加快切"],
        timestamp_anchors=["01:00", "03:45", "06:50"],
        target_modules=["director_v2.rhythm_and_sound", "qa.multi_level_critic"],
        priority="P0",
    ),
    TutorialKnowledgeIndexEntry(
        index=18,
        bv_id="BV1At4y1f7bg",
        title_topic="年终混剪与个人意义叙事",
        domain="professional_editing_craft",
        core_knowledge=["个人珍视人物与记忆优先", "主题章节化", "情绪递进与余韵收尾"],
        timestamp_anchors=["01:20", "04:15", "07:10"],
        target_modules=["director_v2.creative_director", "qa.multi_level_critic"],
        priority="P1",
    ),
)


class ReferenceShot(BaseModel):
    """Section 11.4 & KNO-03: Pull-film structured ReferenceShot annotation."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["vidovo.reference-shot-benchmark/1"] = Field(
        default="vidovo.reference-shot-benchmark/1", alias="schema"
    )
    source_video_id: str
    time_range: tuple[float, float]
    content: str
    shot_scale: str
    camera_motion: str
    subject_position: str
    narrative_role: str
    emotion: str
    visual_energy: Literal["low", "medium", "high"]
    previous_shot_relation: str
    audio_role: str
    editorial_reason: list[str] = Field(min_length=1)

    @property
    def duration_sec(self) -> float:
        return round(max(0.05, self.time_range[1] - self.time_range[0]), 3)


def pull_film_to_reference_shots(
    source_video_id: str,
    shot_boundaries_sec: Sequence[tuple[float, float]],
    *,
    shot_descriptions: Optional[Sequence[str]] = None,
    shot_scales: Optional[Sequence[str]] = None,
    motion_labels: Optional[Sequence[str]] = None,
    visual_energies: Optional[Sequence[Literal["low", "medium", "high"]]] = None,
) -> list[ReferenceShot]:
    """KNO-03: Generate structured pull-film ``ReferenceShot`` analysis from cut boundaries & visual cues."""
    n = len(shot_boundaries_sec)
    out: list[ReferenceShot] = []
    for idx, (t0, t1) in enumerate(shot_boundaries_sec):
        dur = max(0.1, t1 - t0)
        scale = shot_scales[idx] if (shot_scales and idx < len(shot_scales)) else (
            "WS" if dur >= 2.8 else ("CU" if dur <= 1.0 else "MS")
        )
        mot = motion_labels[idx] if (motion_labels and idx < len(motion_labels)) else (
            "hold" if dur <= 0.9 else ("reveal" if scale in ("WS", "EWS") else "follow")
        )
        energy: Literal["low", "medium", "high"] = (
            visual_energies[idx]
            if (visual_energies and idx < len(visual_energies))
            else ("high" if (dur <= 1.1 and idx > 0) else ("low" if dur >= 3.0 else "medium"))
        )
        rel_pos = idx / max(1, n - 1)
        if idx == 0:
            n_role = "opening_setup"
            prev_rel = "opening"
            reasons = ["Establish initial visual hook or spatial anchor"]
        elif idx == n - 1:
            n_role = "closure"
            prev_rel = "release_after_peak"
            reasons = ["Resolve pacing curve and leave resonant final impression"]
        elif abs(rel_pos - 0.65) <= 0.20 or energy == "high":
            n_role = "climax"
            prev_rel = "contrast_burst" if (out and out[-1].visual_energy == "low") else "escalation"
            reasons = ["Deliver primary kinetic or emotional peak"]
        else:
            n_role = "development"
            prev_rel = "scale_contrast" if (out and out[-1].shot_scale != scale) else "motion_match"
            reasons = [
                "Advance spatial/action progression",
                "Modulate pacing tension before next structural beat",
            ]

        out.append(
            ReferenceShot(
                source_video_id=source_video_id,
                time_range=(round(t0, 3), round(t1, 3)),
                content=(shot_descriptions[idx] if (shot_descriptions and idx < len(shot_descriptions)) else f"Segment {idx + 1}"),
                shot_scale=scale,
                camera_motion=mot,
                subject_position="center_safe" if scale in ("WS", "EWS") else "rule_of_thirds",
                narrative_role=n_role,
                emotion="excitement" if energy == "high" else ("calm" if energy == "low" else "focus"),
                visual_energy=energy,
                previous_shot_relation=prev_rel,
                audio_role="ambient_and_music" if n_role != "climax" else "music_climax_and_action_sfx",
                editorial_reason=reasons,
            )
        )
    return out


def transfer_reference_style_to_footage(
    reference_shots: Sequence[ReferenceShot],
    candidates: Sequence[CandidateShotV2],
    intent: EditIntentContractV2,
) -> tuple[CreativeBrief, list[CandidateShotV2]]:
    """KNO-04: Transfer a pulled reference film's expressive rhythm & scale cadence onto new user footage
    WITHOUT mechanically copying fixed timestamps that would truncate user actions or dialogue.
    """
    if not reference_shots:
        brief = build_causal_creative_brief(intent, candidates)
        grp = plan_shot_groups(brief, candidates, intent=intent)
        _, resolved = compile_shot_groups_to_sequence_plan(grp, candidates, intent)
        return brief, resolved

    durs = [r.duration_sec for r in reference_shots]
    short_count = sum(1 for d in durs if d <= 1.2)
    long_count = sum(1 for d in durs if d >= 2.4)
    has_contrast = any(r.previous_shot_relation == "contrast_burst" for r in reference_shots)
    scales = {r.shot_scale.upper() for r in reference_shots}

    if short_count >= 2 and long_count >= 1:
        formula = "two_short_one_long"
    elif has_contrast:
        formula = "three_stage_silence_drop"
    elif len(scales) >= 3:
        formula = "polar_scale_contrast"
    else:
        formula = "standard"

    struct: NarrativeStructureStrategy = (
        "contrast"
        if has_contrast
        else ("accumulative" if sum(1 for r in reference_shots if r.visual_energy == "high") >= 2 else "three_act")
    )
    adapted_intent = intent.model_copy(
        update={"max_shots": max(2, min(intent.max_shots, len(reference_shots), len(candidates)))}
    )
    brief = build_causal_creative_brief(
        adapted_intent,
        candidates,
        rhythm_formula=formula,  # type: ignore[arg-type]
        structure_strategy=struct if adapted_intent.target_duration_ns > 12_000_000_000 else None,
    )
    grp_plan = plan_shot_groups(brief, candidates, intent=adapted_intent)
    _, grouped_shots = compile_shot_groups_to_sequence_plan(grp_plan, candidates, adapted_intent)
    _, timed_shots = plan_five_axis_rhythm_timeline(grouped_shots, brief)
    return brief, timed_shots
