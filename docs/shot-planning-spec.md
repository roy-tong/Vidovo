# 用四层决策与有界返工把事件证据变成可追溯镜头方案

这份规范规定 Vidovo 从 Understand、Plan、Director 到 Render 与 Critic 的数据结构、打分公式、工程职责分工及局部返工路由。

## 1. 四层决策与系统分工

四层严格自上而下依赖：先理解事件，再决定视角与构图，再生成虚拟摄影机轨迹，最后做序列导演与剪辑。

- **UEP**：时间线（OTIO）、球面重投影、四元数虚拟摄影机与 NLE 导出；不反向依赖 `agent360`。
- **Spatial Graph**：对象轨迹与空间关系的权威数据源；Agent、规划器与渲染器共用同一份姿态状态。
- **Vidovo (`agent360`)**：执行 Understand、Shot Planner、Sequence Director、Shot Critic 与交付回执。

## 2. Understand：L1–L4 多模态分层发现

避免将全部素材逐帧送入 VLM，采用四层漏斗（实现于 `agent360/editorial_understand.py`）：

| 层级 | 输入信号 | 核心输出 |
| --- | --- | --- |
| L1 粗筛 | 视觉突变、IMU 运动峰、音频 RMS/频带突发 | 合并后的候选时间窗 |
| L2 轨迹与关系 | Spatial Graph 主体角速度、多主体球面夹角、接缝/极区安全分 | `SceneGraph`（`org.ovolab.vidovo.scene-graph/1`）与五阶段切分 |
| L3 语义复核（可选） | 粗筛 Top 候选的授权派生帧送 `VLMTaskRouter` | 事件类型与语义评分修正（受预算与 `CloudConsent` 限制） |
| L4 融合输出 | L1–L3 融合或外部 `--editorial-input` | `EventGraph`（`org.ovolab.vidovo.event-graph/1`）与分离的 Candidate Pool |

音频分析同时提取节拍/能量峰值 `beat_times_ns` 与启发式线索（`speech_or_voice`、`cheer_or_applause`、`impact_or_action_sound`、`ambient_or_wind`）。

## 3. Plan：多视角候选与 Viewpoint Utility

对每个入选高光，规划器结合场景、事件类型、主体轨迹与多主体空间关系，生成多组视角与运镜候选，并采用方案统一公式评分：

$$V = 0.30 S + 0.20 C + 0.15 A + 0.15 E + 0.10 Q + 0.10 N$$

其中 $S$ 为主体可见性（球面帽采样），$C$ 为构图质量（锚点偏差、景别占比、头顶留白、边缘安全、地平线误差、球面接缝/极区安全），$A$ 为动作可读性（平滑度、无过冲与完整度），$E$ 为环境与事件关系，$Q$ 为源像素采样比，$N$ 为视角表现力；不同用户需求（`edit_goal`）对六项权重做归一化微调。

### Shot Plan v2 结构化字段（`org.ovolab.vidovo.shot-plan/2`）

| 字段组 | 核心字段 | 说明 |
| --- | --- | --- |
| 身份与溯源 | `shot_id`, `asset_id`, `candidate_id`, `editorial.event_id`, `editorial.evidence_refs`, `confidence` | 关联素材、事件与证据来源 |
| 时间范围 | `source_range_ns`, `requested_source_range_ns`, `target_duration_ns`, `handle_before_ns`, `handle_after_ns`, `editorial.peak_range_ns` | 保留高潮区间与场景化 Handle |
| 摄影与视角 | `editorial.role`, `editorial.scale`, `editorial.viewpoint`, `target_subject`, `editorial.subject_ids`, `camera_action` | 6 角色、6 景别、7 视角、5 运镜 |
| 轨迹与约束 | UEP `VirtualCamera`（四元数姿态、HFOV 曲线）、`framing_constraints`, `quality_constraints`, `editorial.transition` | 姿态与时间线分离管理 |
| 客观质检 | `sampling_qa`, `motion_qa`, `completeness_qa`, `composition_qa`, `viewpoint_utility`, `constraint_status` | 规划期确定性检查与效用拆解 |

## 4. Director：镜头组合、切换原则与节奏

由 `agent360/director.py` 产出 `org.ovolab.vidovo.sequence-plan/1`：
- **一事件多镜头**：S 级且含清晰 `prelude / peak / reaction` 的长事件可拆分为 `Establishing → Action → Reaction`（开启 `--multi-shot`）；双主体夹角 >75° 建议拆为主镜头与 Reaction Shot。
- **场景叙事模板**：运动集锦、家庭回忆、旅行记录、社交短视频（强高潮置顶作 Hook）。
- **六条切换原则**：记录 `cut_on_action`、`cut_on_reaction`、`wide_to_close`、`rhythm_cut`（切点向 250ms 内节拍吸附且不破坏 `peak`）、方向连续性检查（`MATCHED / JUMP_RISK`）及音频桥接建议（`audio_bridge_ms`）。
- **节奏与多样性**：按内容类型校核建议时长（快速运动 1.5–4s、普通运动 2–5s、家庭 3–6s、特写 2–5s、旅行 3–8s、POV 4–10s）；避免连续三个完全相同的 `(camera_action, scale)`；宁短勿凑，绝不为凑满目标时长拉入 C 级低质片段。

## 5. Render 后九项检查与 Critic → Plan 有界返工

渲染完成后由 `evaluate_post_render_shot_critic()`（`org.ovolab.vidovo.shot-critic/1`）逐镜头执行九项检查：主体可见、高潮动作完整、构图达标、无主体出框、运镜平滑无过冲反向、FOV 无反复推拉、无接缝/极区畸变、采样达标、音画同步误差 ≤1 帧。

失败按根因路由局部返工，不整片重剪：
- 构图/视角或出框失败（`ADJUST_VIEWPOINT`）→ 切换同事件次优满足约束的候选视角重新渲染；
- 运镜抖动/过冲失败（`SMOOTH_MOTION`）→ 切换更稳的运镜候选（如 Static）或收紧滤波重算；
- 采样不足（`WIDEN_FOV_OR_DOWNSCALE`）→ 已达 120° 上限则记录降分辨率建议；
- 技术或音画硬错误（`TECHNICAL_FAIL`）→ 阻断并记录缺陷。

## 6. 三级用户交互模式

- **Auto（默认）**：`vidovo edit SOURCE --task "..." --auto-editorial`，一句话输出 MP4。
- **Discovery**：`--mode discovery`，高召回输出全部高光候选与推荐视角供确认。
- **Pro**：`--mode pro`，自动导出 UEP/OTIO 工程，支持关键帧与摄影轨迹精调。

## 边界说明

当前自动局部返工限定单轮有界重试，且声音语义转写与音乐情绪分段仍待外部语音/音乐模型接入。自动生成的 `SequencePlan` 与 `ShotCritic` 报告只证明工程规则执行，不替代独立人工剪辑评审。
