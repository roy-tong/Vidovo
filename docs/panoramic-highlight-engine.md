# Vidovo 全景高光引擎：从球面事件到可审阅镜头方案

这份规范定义 Vidovo 独立的全景高光能力：在完整 360° 球面空间中发现问题、判断价值、选择视角、设计运镜、组织剪辑并执行质量审核。它把 **Event（真实发生的事）**、**Highlight（值得保留的事）** 和 **Shot（如何呈现）** 严格分离。

实现入口为 `agent360.highlight`，CLI 为 `vidovo highlight ...`。所有自动结果默认是 `INFERRED` 规划证据；真实双人 Gold Set、10 分钟/1 小时素材、宿主验证和人工 MOS 通过之前，不构成编辑验收。

## 1. 六层架构

```text
Event Understanding
  → Highlight Evaluation
  → Viewpoint Planning
  → Camera Directing
  → Highlight Editing
  → Quality Critic
```

| 层 | 模块 | 职责 | 主要输出 |
| --- | --- | --- | --- |
| 1 Event Understanding | `highlight/understanding.py` | 多模态候选窗口、球面主体运动、五阶段切分、多标签分类 | `EventCandidate` |
| 2 Highlight Evaluation | `highlight/evaluation.py` | Event Value 与 Shot Quality 分开评分 | `Highlight`, `EventValue`, `ShotQuality` |
| 3 Viewpoint Planning | `highlight/viewpoints.py` | 球面粗到细搜索、角度分类、FOV/IFOV、构图与接缝风险 | Top-K `ViewpointSpec` |
| 4 Camera Directing | `highlight/directing.py` | 五种运镜、事件阶段切换、四元数安全轨迹与运动约束 | `CameraPath` |
| 5 Highlight Editing | `highlight/editing.py` | 场景化时长、四阶段结构、去重、多样性与目标预算 | `EditPlan` |
| 6 Quality Critic | `highlight/critic.py` | 主体、构图、运镜、采样、完整性审核与局部返工 | `HighlightCritic` |

上层只消费下层契约，不把六层压成一个“自动剪辑按钮”。LLM/VLM 可以决定摄影意图，但不逐帧输出 Yaw、Pitch、FOV；确定性 Spatial Engine 负责轨迹。

## 2. 对象分离

| 对象 | 回答的问题 | 不允许的做法 |
| --- | --- | --- |
| `EventCandidate` | 真实世界发生了什么？主体是谁？动作阶段如何变化？ | 因为某个视角不好就删除事件 |
| `Highlight` | 在用户目标下是否值得保留？ | 把运动幅度或音量峰值直接当成高光 |
| `ShotDesign` | 用哪个观察方向、FOV、运镜和时长呈现？ | 把事件发现和镜头生成绑死 |

同一个事件可以生成 `best_moment / natural / cinematic` 三个完整 Shot 方案。事件价值低不代表镜头质量低，镜头质量低也不代表事件不精彩；两者分别记录、分别审核。

## 3. 七类高光与八类场景

高光内容七类：`action`、`scenery`、`emotion`、`interaction`、`discovery`、`surprise`、`achievement`。事件允许多标签，例如“完成高难度动作后庆祝”可同时是 `action` 与 `achievement`。

场景 Profile 八类：`ski`、`cycling`、`surfing`、`diving`、`travel`、`family`、`group`、`animal`。每个 Profile 定义：

- 优先高光类别；
- 优先观察角度；
- 优先运镜；
- 默认时长区间；
- 场景专属摄影说明。

场景 Profile 是默认策略，不是硬编码摄影定律。真实素材评测可以校准，但必须保留版本与回执。

## 4. Event Value：事件是否值得保留

七个维度均采用 0–5 分，权重合计 100%：

| 维度 | 权重 | 含义 |
| --- | ---: | --- |
| `goal_relevance` | 20% | 是否符合用户目标 |
| `event_importance` | 20% | 事件重要性、结果和证据强度 |
| `action_emotion_intensity` | 15% | 动作、情绪或互动强度 |
| `narrative_completeness` | 15% | 是否有前因、发展、高潮和结果 |
| `rarity_novelty` | 10% | 稀缺性与新颖性 |
| `subject_environment` | 10% | 主体与环境、他人或对象的关系 |
| `evidence_confidence` | 10% | 检测、追踪和语义证据可信度 |

$$S_{event}=\frac{1}{5}\sum_i s_i w_i \times 100$$

类别和 `edit_goal` 只通过归一化乘数调权，不改变原始维度。分级为 `S ≥ 85`、`A ≥ 75`、`B ≥ 55`、`C < 55`；`strong / normal / general` 分别对应 S/A、B、C。Candidate Pool 与 Selected Highlights 始终分离：C 级事件保留候选记录，但不自动塞进成片。

## 5. Shot Quality：镜头是否呈现得好

| 维度 | 权重 | 检查内容 |
| --- | ---: | --- |
| `subject_visibility` | 20% | 球面帽采样下主体是否持续可见 |
| `action_legibility` | 15% | 动作姿态和关键阶段是否清楚 |
| `composition` | 15% | 锚点、占画面比例、头顶留白、边缘安全 |
| `motion_naturalness` | 15% | 角速度、加速度、Jerk、过冲和 FOV 振荡 |
| `temporal_completeness` | 10% | 阶段覆盖与高潮是否完整 |
| `sampling_quality` | 10% | 源像素采样比是否达到 1.0 |
| `occlusion_distortion` | 10% | 接缝、极区、自拍杆和遮挡风险 |
| `scene_style_match` | 5% | 是否符合场景风格 |

分级：`preferred ≥ 80`、`acceptable 65–79`、`needs_alternative < 65`。Shot Quality 不能反向删除高价值 Event；素材角度不足时，保留事件并标记 `LIMITED / UNUSABLE`。

## 6. 视角规划

### 6.1 相对观察角度

以“主体到摄影机的偏移方向”与“主体运动方向”的夹角分类：

| 角度 | 类别 | 典型价值 |
| ---: | --- | --- |
| 0°–30° | `front` | 表情、正面接近 |
| 30°–60° | `front_side` | 动作姿态、空间纵深 |
| 60°–110° | `side` | 运动轨迹、速度、身体姿态 |
| 110°–150° | `rear_side` | 运动过程、环境 |
| 150°–180° | `rear` | 路线、探索、跟随 |
| Pitch ≥ 45° | `top` | 高度、路径、队形 |
| Pitch ≤ −45° | `bottom` | 低角度冲击或特殊构图 |

### 6.2 FOV 与采样

| 取景 | HFOV 参考 |
| --- | ---: |
| 环境全景 | 100°–120° |
| 大广角 | 85°–105° |
| 动态跟随 | 70°–95° |
| 自然视角 | 55°–75° |
| 中近景 | 40°–60° |
| 特写 | 25°–45° |

横屏：

$$VFOV=2\arctan\left(\tan\frac{HFOV}{2}\cdot\frac{H}{W}\right)$$

ERP 源采样近似：

$$R_h=\frac{W_s \cdot HFOV}{360^\circ \cdot W_o},\qquad
R_v=\frac{H_s \cdot VFOV}{180^\circ \cdot H_o}$$

取 `min(R_h, R_v)` 作为基础采样比；规划器在不突破 120° 的前提下自动放宽 FOV。低于 1.0 记录上采样风险，低于 0.75 建议降低输出分辨率。实际渲染仍需考虑纬度、重投影 Jacobian 和边缘采样，不能只用近似公式验收。

### 6.3 球面风险

规划器对每个方向计算：

- 双镜头 ±90° 与 ERP ±180° 接缝距离；
- 天顶/地底极区拉伸；
- 自拍杆 nadir 遮挡；
- 多主体球面夹角；超过 75° 建议拆主镜头 + Reaction Shot。

### 6.4 Top-K 与三种方案

默认生成 36 个粗搜索方向，再对最佳方向做局部 Yaw/Pitch 细化。按六项效用排序：

$$V=0.30S+0.20C+0.15A+0.15E+0.10Q+0.10N$$

其中 S 可见性、C 构图、A 动作可读性、E 环境关系、Q 采样与球面质量、N 表现力。最终保留：

- `best_moment`：动作或情绪表现最强；
- `natural`：稳定、舒适、少运镜；
- `cinematic`：环境揭示、空间层次和电影感。

三种方案不是三个裁剪框，而是三套完整 Shot Plan。

## 7. 五种运镜与事件阶段

| 运镜 | 定义 | 适用阶段 |
| --- | --- | --- |
| `static_lock` | 基本稳定，让主体完成动作 | 高潮、表情、互动 |
| `follow_tracking` | 预测性跟随，保留运动前方空间 | 发展、滑行、骑行、动物 |
| `reveal` | 缓慢改变方向，让重要内容进入画面 | 风景、探索、从人物转向环境 |
| `lead` | 提前预判并调整观察位置 | 起跳前、加速前、事件前 |
| `zoom` | 通过 FOV 变化调整主体比例 | 细节强调、动作结束后的环境回收 |

默认阶段映射：

| 阶段 | 动作型 | 风景/探索型 |
| --- | --- | --- |
| `prelude` | `lead` | `static_lock` |
| `build_up` | `follow_tracking` | `follow_tracking` |
| `peak` | `static_lock` | `static_lock` |
| `reaction` | `static_lock` / `follow_tracking` | `static_lock` |
| `resolution` | `zoom` | `reveal` |

轨迹用四元数安全插值生成，输出 Yaw/Pitch/Roll/HFOV 关键帧。硬约束默认值：

- 常规角速度 ≤ 45°/s；
- 高潮稳定区间 ≤ 15°/s；
- 角加速度 ≤ 90°/s²；
- Jerk ≤ 300°/s³；
- FOV 变化 ≤ 20°/s；
- 地平线偏差 ≤ 3°；
- 主体可见性 ≥ 0.90；
- 采样比 ≥ 1.0；
- 球面安全分 ≥ 0.50。

两个高价值主体相差 180° 时，不默认快速扫过；优先拆镜头、利用事件顺序或明确转场。单光心 360° 素材不能创造真实视差，不声称 Dolly 或 Orbit。

## 8. 高光剪辑

默认时长区间：

| 类别 | 建议时长 |
| --- | ---: |
| 瞬间表情、手势 | 2.5–4.5s |
| 单次跳跃、技巧动作 | 4–7s |
| 持续运动 | 6–10s |
| 风景揭示 | 5–9s |
| 家庭互动 | 4–8s |
| 多人活动 | 6–12s |
| 探索、穿越 | 6–12s |
| 完整叙事事件 | 8–15s |

每个镜头按四阶段分配：`prelude`、`build_up`、`peak`、`reaction`、`resolution`。Phase 比例来自 `PHASE_RATIOS`，归一化后使用；短事件可折叠为单一 `peak`。

30 秒运动视频建议 4–7 个镜头，60 秒旅行视频建议 7–10 个。多样性规则避免连续三个相同 `(category, scale)`；同一事件只保留一个主镜头。**不为凑满目标时长降低质量线**：素材不足时输出更短的片子，并记录 `SHORTER_THAN_TARGET`。

## 9. 质量审核与局部返工

Critic 至少检查：

- 主体可见性、动作可读性、构图；
- 角速度、加速度、Jerk、峰值稳定性、FOV 稳定性；
- 地平线、采样比、球面安全；
- 时间完整性与事件去重；
- 同一事件是否重复出现。

失败按根因路由，不整片重剪：

| 路由 | 触发 |
| --- | --- |
| `ADJUST_VIEWPOINT` | 主体不可见、动作不可读、构图失败 |
| `SMOOTH_MOTION` | 角速度/加速度/Jerk/峰值/FOV 失败 |
| `WIDEN_FOV` | 采样不足或球面风险 |
| `RETIME` | 高潮或阶段不完整 |
| `REBUILD_SHOT` | 没有可用轨迹 |
| `NONE` | 通过 |

单轮有界返工会把失败镜头替换为同一事件下可接受的 Shot Candidate；若没有替代方案，保留 `unresolved_shot_ids` 并标记 `PARTIAL`。

## 10. CLI

```bash
# 从已完成的 edit job 读取 Candidate Pool + Spatial Graph
vidovo highlight from-job JOB_ID --output highlight.json

# 打印 JSON Schema
vidovo highlight schema document
vidovo highlight schema event

# 从 Spatial Graph + 多模态信号规划高光
vidovo highlight discover graph.json signals.json \
  --output highlight.json \
  --source-duration-ns 60000000000 \
  --scene ski \
  --goal action --goal achievement \
  --edit-goal sports_reel \
  --target-duration-seconds 30 \
  --source-width 5760 --source-height 2880

# 重新运行 Critic
vidovo highlight critique highlight.json --output critiqued.json

# 单轮有界局部返工：失败镜头替换为同事件可接受候选
vidovo highlight rework highlight.json --output reworked.json

# 生成静态 Review HTML + JSON sidecar
vidovo highlight report highlight.json --output review.html

# 分层指标：Candidate Recall / Selected Precision / Temporal IoU / Shot Quality
vidovo highlight metrics highlight.json references.json --source-kind SYNTHETIC_FIXTURE
vidovo highlight benchmark-scaffold D-S01 --output d-s01.json

# 记录人工选择
vidovo highlight review highlight.json --select highlight_event_001

# 无视频、无网络的确定性演示
vidovo highlight demo --output demo.json

# 能力与未验证 Gate
vidovo highlight capabilities
```

`signals.json` 可以是数组，也可以是 `{ "candidates": [...] }` 或 `{ "signals": [...] }`。每个信号至少包含 `source_range_ns`，可选 `kind`、`event_type`、`signal_strength` 和 `description`。

`vidovo edit` 继续负责视频分析、候选池、渲染和 NLE 交付；`vidovo highlight from-job JOB_ID` 读取该 job 的 Candidate Pool 与 Spatial Graph，生成独立的六层高光规划文档。规划文档不替代现有渲染回执，也不把 `PLANNED` 写成 `DELIVERED`。

## 11. 评测与 Gold Set

评测拆成四层，不把最终 MOS 当成唯一指标：

| 层次 | 指标 |
| --- | --- |
| 高光发现 | Candidate Recall ≥ 90%、Selected Precision ≥ 80%、Temporal IoU、Peak Alignment、Completeness、Diversity |
| 最佳视角 | Subject Visibility、Subject Integrity、Action Legibility、Viewpoint Quality、Composition MOS、FOV Quality、IFOV/Sampling、Seam/Distortion |
| 运镜 | Motion Smoothness、Angular Velocity、Acceleration、Jerk、Tracking Accuracy/Lag、Motion Intent、Peak Stability、Horizon Stability |
| 成片 | 高光准确性 30%、视角与构图 25%、运镜质量 20%、叙事完整性 15%、视觉表现力 10% |

测试集规划：

- `D-S01` 动作高光：动作发现与高潮定位；
- `D-S02` 动态跟随：主体追踪与跟随；
- `D-S03` 视角选择：Yaw/Pitch/FOV；
- `D-S04` Reveal：景观和空间揭示；
- `D-S05` 人物互动：多主体与情绪理解；
- `D-S06` 长视频剪辑：高光选择、完整性和节奏。

每个测试集需要真实全景原始素材、人工 Event 标注、起止时间、关键高潮、主体空间轨迹、多个可接受视角、优秀/不合格运镜案例和人工剪辑对照。标注由两位评审独立完成，分歧第三方仲裁。10 分钟和 1 小时真实素材是硬性门槛，不能用几秒合成素材替代。

## 12. 边界与未验证 Gate

- 自动理解输出为 `INFERRED` 或 `MODEL`，不是业务验收。
- `HighlightDocument` 是规划文档，不是 NLE 工程或编辑验收。
- 真实 VLM、双人 Gold Set、10 分钟/1 小时素材、Premiere/Resolve 宿主验证、GPU 对比和真实用户测试仍未完成。
- 单光心 360° 不能创造真实物理机位变化；不声称 Dolly、Orbit 或视差。
- 渲染出的 MP4、Critic 报告和分数不替代 MOS、用户偏好或商业 PMF。
- 任何场景连续三版盲评 MOS 低于 4.0，应冻结参数扩充，先修正该场景的取景与轨迹规则。

## 13. 工单映射

| 阶段 | 工单 | 实现 |
| --- | --- | --- |
| P0 | HL-001–HL-005 | `taxonomy.py`、`contracts.py`、CLI Review、文档与测试 fixture |
| P1 | HL-101–HL-106 | `understanding.py`、球面追踪、阶段切分、`EventValue` |
| P2 | VP-201–VP-206 | `viewpoints.py`、角度分类、FOV/IFOV、接缝/极区、Top-K |
| P3 | CAM-301–CAM-308 | `directing.py`、五种 move、阶段状态机、四元数轨迹与约束 |
| P4 | EDIT-401–EDIT-408、CRITIC-405–408 | `editing.py`、`critic.py`、局部返工 |

## 14. 参考研究

1. Su & Grauman, 2017, *Making 360° Video Watchable in 2D: Learning Videography for Click Free Viewing*, CVPR.
2. Yu, 2018, *A Deep Ranking Model for Spatio-Temporal Highlight Detection From a 360° Video*, AAAI.
3. Pavel et al., 2017, *Shot Orientation Controls for Interactive Cinematography with 360 Video*, UIST.
4. Speicher et al., 2019, *Exploring Visual Guidance in 360-degree Videos*, ACM TVX.
5. NYU Cinema Research Institute, *Staging and Composition in 360 degrees*.
