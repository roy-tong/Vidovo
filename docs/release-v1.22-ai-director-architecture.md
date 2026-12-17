# Vidovo v1.22 架构升级交付：从镜头级高光走向成片级 AI 导演与剪辑师

日期：`2026-12-16`  
基线：`v1.14.0` + `v1.15–v1.21`  
知识来源：18 条 B 站全景后期与专业剪辑思维视频（共 143.8 分钟本地逐字稿与时间戳索引）。

## 核心架构升级判断：底层负责确定性执行，Agent 负责成片级叙事与审美决策

单镜头高光准确、运镜平滑并不等于最终成片优秀。`v1.22` 在保留全景与平面双理解引擎及 UEP 确定性执行层的前提下，把规划与审查层扩展为四级创作契约与五级质量评价体系：

`CreativeBrief`（创作意图） → `ShotGroupSequencePlan`（镜头组规划） → `FiveAxisRhythmAndSoundPlan`（五维节奏与六层声音） → `CandidateShotV2`（三区间与多角色候选池） → `MultiLevelFilmCriticReport`（L1–L5 审查与局部修订回路）。

## 四阶段 52 张研发工单交付对照

### 第一阶段：解决选材完整度、空间运镜目的性与连续性（16/16）

| 工单 | 交付能力 | 代码落点 |
| --- | --- | --- |
| `SEL-01` | 事件价值（`event_value`）、镜头质量（`shot_quality`）、叙事价值（`narrative_value`）三值独立存储与按槽位加权，不再混为单一 Top-K 分数 | `360-agent/src/agent360/v2/contracts.py`, `director_v2/sequence_groups.py` |
| `SEL-02` | 扩充 11 类非互斥镜头角色候选池（`event_shot`、`hero_shot`、`establishing_shot`、`detail_shot`、`reaction_shot`、`interaction_shot`、`action_shot`、`b_roll`、`bridge_shot`、`atmosphere_shot`、`closing_shot`） | `360-agent/src/agent360/v2/contracts.py` (`infer_editorial_roles`) |
| `SEL-03` | 连续动作关键阶段（`setup` / `build_up` / `peak` / `outcome` / `reaction` / `tail`）识别与切分 | `360-agent/src/agent360/understanding/shot_selection.py`, `v2/contracts.py` |
| `SEL-04` | `event_span`、`usable_span`、`edit_span` 三区间解耦与单调嵌套校验，支持同一事件按成片节奏输出不同剪辑时长 | `360-agent/src/agent360/v2/contracts.py` (`resolve_three_spans`) |
| `SEL-05` | 等待、犹豫、重复准备等无效区间剔除与 `E06` 审查 | `360-agent/src/agent360/understanding/shot_selection.py`, `qa/multi_level_critic.py` |
| `SEL-06` | 同事件冗余镜头去重、互补角色替换与 `E09` 修复 | `360-agent/src/agent360/director_v2/planner.py`, `qa/multi_level_critic.py` |
| `CAM-01` | 单光心物理边界内生成 7 类虚拟摄像机候选（主体、第一人称、环境、交互对象、反应、细节、创意投影） | `360-agent/src/agent360/cinematography/event_camera.py` (`generate_7_virtual_camera_candidates`) |
| `CAM-02` | 事件驱动运镜反推（`move_start = key_event_time - move_duration`），使运镜结束时刻对齐动作发生时刻 | `360-agent/src/agent360/cinematography/event_camera.py` (`plan_event_synchronized_camera`) |
| `CAM-03` | 运镜前后静止观察区间（`Hold`）显式规划，消除无目的全程漂移 | `360-agent/src/agent360/cinematography/event_camera.py` |
| `CAM-04` | 广角取景主体位置、投影类型与边缘人体形变联合评估及 Panini 自动保护 | `360-agent/src/agent360/cinematography/fov_optimizer.py`, `qa/multi_level_critic.py` |
| `CAM-05` | 7 类全景拍摄场景策略（头盔骑行、自拍杆跟拍、全景无人机、旅行风景、多人对话、极限运动、创意短片）与参考坐标系锁定 | `360-agent/src/agent360/cinematography/event_camera.py` (`SCENE_CINEMATOGRAPHY_POLICIES`) |
| `CAM-06` | 按运镜意图、主体角速度与音乐节拍动态选择 `linear`、`ease_in_out`、`cubic_bezier`、`hold` 曲线 | `360-agent/src/agent360/cinematography/event_camera.py` (`select_motion_curve`) |
| `CAM-07` | 自然投影（`rectilinear` / `panini`）与创意投影（`fisheye` / `stereographic`）受控切换及滥用抑制（`E16`） | `uep/src/uep/reproject.py`, `qa/multi_level_critic.py` |
| `SEQ-01` | 新增 `ShotGroupSequencePlan`（`vidovo.shot-group-plan/1`）镜头组规划层 | `360-agent/src/agent360/director_v2/sequence_groups.py` |
| `SEQ-02` | 相邻镜头 180 度越轴（`E07`）与同景别小角度跳切（`E08`）检测及局部重取景修复 | `360-agent/src/agent360/qa/multi_level_critic.py` |

### 第二阶段：建立成片级导演、镜头组、五维节奏与六层声音能力（14/14）

| 工单 | 交付能力 | 代码落点 |
| --- | --- | --- |
| `DIR-01` | 自然语言与素材特征自动生成 `CreativeBrief`（目标、受众、主题、情绪阶段、优先级、约束与风格配置） | `360-agent/src/agent360/director_v2/creative_director.py` |
| `DIR-02` | 素材证据摘要（`evidence_summary`）驱动叙事节拍构造，无证据支撑不虚构段落 | `360-agent/src/agent360/director_v2/creative_director.py` |
| `DIR-03` | 支持 8 类成片结构策略（`chronological`、`three_act`、`highlight_first`、`emotional_arc`、`contrast`、`accumulative`、`thematic`、`immersive`），并对 `<=12s` 短片自动禁用三幕式套壳 | `360-agent/src/agent360/director_v2/creative_director.py` |
| `DIR-04` | 10 类镜头组策略库（`detail_to_reveal`、`wide_to_detail`、`action_reaction`、`cause_effect`、`multiple_shorts_to_long`、`build_silence_burst`、`a_b_a`、`motion_match`、`motif_match`、`contrast_cut`），缺角色素材自动降级切换策略 | `360-agent/src/agent360/director_v2/sequence_groups.py` |
| `DIR-05` | 情绪阶段曲线（`emotional_stages` 与 `emotional_intensity`）规划 | `360-agent/src/agent360/director_v2/creative_director.py`, `rhythm_and_sound.py` |
| `DIR-06` | 结合画面信息复杂度、景别与叙事职责动态分配 `edit_span` 时长 | `360-agent/src/agent360/director_v2/rhythm_and_sound.py` |
| `DIR-07` | 同一批原始素材输出 5 种实质性差异成片方案（高燃运动、电影旅拍、家庭回忆、趣味反差、真实记录） | `360-agent/src/agent360/director_v2/creative_director.py` (`plan_multi_intent_variants`) |
| `RHY-01` | 联合主体内部运动能量与相机角速度计算 `visual_motion_energy` | `360-agent/src/agent360/director_v2/rhythm_and_sound.py` (`estimate_visual_motion_energy`) |
| `RHY-02` | 五维节奏时间轴（切换频率、画面运动能量、景别张力、声音强度、情绪强度）协同求解，抑制高动态叠加快切 | `360-agent/src/agent360/director_v2/rhythm_and_sound.py` (`plan_five_axis_rhythm_timeline`) |
| `RHY-03` | 两短一长、多短一长、极性景别对比与高潮前减速留白控制 | `360-agent/src/agent360/director_v2/rhythm_and_sound.py` |
| `AUD-01` | 音乐段落结构（`intro`、`verse`、`build_up`、`drop_chorus`、`outro`）与高潮点识别 | `360-agent/src/agent360/director_v2/rhythm_and_sound.py` (`detect_music_sections`) |
| `AUD-02` | 重要人声对白免截断保护与配乐自动闪避（`-14 dB` + J/L-cut） | `360-agent/src/agent360/director_v2/rhythm_and_sound.py` |
| `AUD-03` | 现场环境声（`ambient`）跨切点平滑保留 | `360-agent/src/agent360/director_v2/rhythm_and_sound.py` (`plan_six_layer_sound`) |
| `AUD-04` | 六层声音规划（`bgm`、`dialogue`、`ambient`、`action_sound`、`transition_sound`、`silence`）与爆发前静默反差渲染 | `360-agent/src/agent360/director_v2/rhythm_and_sound.py`, `director_v2/audio_renderer.py` |

### 第三阶段：剪辑知识技能化、多级审查修订与空间探索交互（13/13）

| 工单 | 交付能力 | 代码落点 |
| --- | --- | --- |
| `KNO-01` | 8 大目录共 31 项结构化 `EditingSkill`（`vidovo.editing-skill/1`），每项含完整 10 个决策与证据字段，支持 CLI `vidovo editing-skills` 查询 | `360-agent/src/agent360/editing_skills/registry.py`, `resources/editing-skills/catalog.json` |
| `KNO-02` | 五级约束优先级（`HARD_CONSTRAINT` 至 `PERSONAL_PREFERENCE`）、显式破规例外触发器与消融实验开关（`with_ablation`） | `360-agent/src/agent360/editing_skills/registry.py` |
| `KNO-03` | 参考成片拉片结构化抽取（`ReferenceShot` 与 `vidovo learn-edit`） | `360-agent/src/agent360/eval_v2/director_benchmarks.py` (`pull_film_to_reference_shots`), `cinematography/learn_edit.py` |
| `KNO-04` | 参考作品节奏与景别关系迁移（适应新素材真实动作节点，拒绝死板复制切点） | `360-agent/src/agent360/eval_v2/director_benchmarks.py` (`transfer_reference_style_to_footage`) |
| `REV-01` | L2 单镜头审查（`evaluate_shot_critic_l2`，覆盖 `E01..E06`） | `360-agent/src/agent360/qa/multi_level_critic.py` |
| `REV-02` | L3 镜头组与组接审查（`evaluate_sequence_critic_l3`，覆盖 `E07..E10` 及五项连续性指标） | `360-agent/src/agent360/qa/multi_level_critic.py` |
| `REV-03` | L4 成片整体审查（`evaluate_film_critic_l4`，覆盖 `E11..E16`、L1–L5 汇总与非补偿性 9 维 MOS 一票否决） | `360-agent/src/agent360/qa/multi_level_critic.py` |
| `REV-04` | 局部修订回路（只修改缺陷关联镜头，保留健康镜头与既有修改） | `360-agent/src/agent360/qa/multi_level_critic.py` (`run_multi_level_director_rework`) |
| `REV-05` | 修订无增益自动回退与终止机制（`no_improvement_rolled_back`） | `360-agent/src/agent360/qa/multi_level_critic.py` |
| `UX-01` | Discovery 空间多视角候选探索与空镜池浏览 | `360-agent/src/agent360/discovery_v2.py`, `cinematography/event_camera.py` |
| `UX-02` | Direct 模式自然语言局部导演修订与增量渲染指纹隔离 | `360-agent/src/agent360/qa/repair.py`, `qa/incremental.py`, `qa/multi_level_critic.py` |
| `UX-03` | 用户取舍与历史修订审美偏好记忆（`PersonalCreativeMemory`） | `360-agent/src/agent360/agent/creative_memory.py` |
| `UX-04` | 自由取景 / 体感拖拽轨迹平滑与关键帧化记录器 | `360-agent/src/agent360/cinematography/freeview_recorder.py` (`compile_freeview_recording`) |

### 第四阶段：回归语料、拉片基准与五组对照实验（10/10）

| 工单 | 交付能力 | 代码落点 |
| --- | --- | --- |
| `BENCH-01` | 18 条教程知识来源、时间戳锚点与目标模块机器可读索引（`BILIBILI_18_KNOWLEDGE_INDEX`） | `360-agent/src/agent360/eval_v2/director_benchmarks.py` |
| `BENCH-02` | `E01`–`E16` 正反镜头与序列对测试集（16/16 负例召回、16/16 正例零误报） | `360-agent/src/agent360/eval_v2/director_benchmarks.py` (`verify_positive_negative_corpus`) |
| `BENCH-03..07` | 六大评测集运行器（`HighlightBench`、`ReframeBench`、`MotionBench`、`SequenceBench`、`FilmBench`、`AgentBench`）及 CLI `vidovo director-bench` | `360-agent/src/agent360/eval_v2/director_benchmarks.py`, `cli.py` |
| `BENCH-08` | A/B/C/D/E 五组对照实验框架，固定素材与时长预算验证三项核心增益规律 | `360-agent/src/agent360/eval_v2/director_benchmarks.py` (`run_five_arm_controlled_experiment`) |
| `BENCH-09` | 自动 `MOS9` 与人工盲评 MOS 的 Spearman 秩相关及 MAE 一致性校验器 | `360-agent/src/agent360/eval_v2/director_benchmarks.py` (`validate_auto_vs_human_mos_consistency`) |
| `BENCH-10` | 跨版本回归与 L1–L5 / `E01`–`E16` 局部因果归因报告 | `360-agent/src/agent360/eval_v2/director_benchmarks.py` (`compare_version_regression_and_attribution`) |

## 证据边界

全景虚拟运镜仅改变单光心下的观察方向、投影与视场角，不声称改变物理机位或还原遮挡物背后画面。
本地自动化回归、FFmpeg 音视频重投影渲染与 `E01`–`E16` 正反对照全部实测通过，不把单测通过等同于外部真人盲评结论。
真人双盲 MOS 评分、竞品软件导出对照（实验组 D/E）及 1 小时 8K 物理压力实测在补齐真实外部样本前保持 `UNCHECKED`。
