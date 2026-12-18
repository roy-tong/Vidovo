# Vidovo V3.0 产品与研发执行方案
日期：2026-12-18｜基线：公开 main、v1.23.0 工程候选｜性质：建议稿，未修改代码或创建 GitHub 工单

## 0. 决策摘要

- 保留 UEP/OTIO、Understand → Plan → Render、全景/平面独立摄影策略与共享基础设施、Host-first/Local-first。
- 不再新增独立导演引擎、第三套高光分类或替代 OTIO 的格式。现有 v1.19–1.23 已有 CreativeBrief、EventGraph、CandidateShotV2、ShotGroupPlan、节奏/声音规划、Editing Skills、TaskVersionStore、多机位与局部修改。新工作优先收敛契约、接通真实生产路径、评测真实输出。
- 将“同一精彩瞬间，多个有明确表达目的的可观看镜头，用户选定后可精准修改并导出”作为下一阶段 Golden Experience。
- 真实成片的质量与可控性是验收主线。工程能力完成 ≠ 真实质量证明。没有真实可用素材或独立标注时，维持 UNCHECKED。
- 默认输出 MP4/选中片段；UEP/NLE 按需；不得声称单光心全景能够改变物理摄影机位置、恢复遮挡后内容。
- P0：证据/主链一致性、精准找片和取景、Take 对比与锁定、局部修订及缓存正确性、真实效果验证；P1：故事成片、跨素材关联、偏好、工程交接；P2：更广泛创意、生成补镜等独立实验。

## 1. 现状与缺口（公开代码抽样）

1. README 声明 v1.23.0、四机位同步预览与局部重渲、MP4/CapCut/Premiere/Resolve 导出；v1.22–1.23 交付文档声明 11 类镜头角色、三区间、8 种叙事结构、10 种镜头组、五维节奏/六层声音及 31 项 Editing Skills。
2. `spatial/planning.py` 已有 ShotIntent、ShotPlanV2，`v2/contracts.py` 已有 EventDescriptorV2 / CandidateShotV2；`director_v2/event_graph.py` 已有跨素材事件联系，`creative_memory.py` 已有七域记忆；因此不从零新建。
3. `multi_angle_runtime.py::build_multi_angle_options_for_event` 仍有固定 rider/road/environment/reveal 预设与对跖方向推断。预设可以是候选先验，不能把相对 yaw 直接当真实道路/主体；尤其需验证静止、多人、自拍杆、头盔、全景无人机与非运动素材。
4. `multi_angle_runtime.py::apply_highlight_review_to_project` 引用旧 `director` 与 `spatial/planning`；`revision_engine.py` 则主要消费 CandidateShotV2。须证明它们与新 Director 的身份、时间范围、镜头选择和锁定形成同一权威版本。
5. `revision_engine.py::parse_revision_instruction / _apply_local_shot_surgery` 有关键词规则、相对角度、FOV/轨迹修改和镜头序号；越界序号目前可能被 clamp 到其他镜头；局部路径仍构造全局序列规划。需要稳定 ID、证据解析、dry-run、冲突检查与物理重新编译，避免把“转过去看看海”实现成机械转向。
6. `qa/incremental.py::shot_render_fingerprint` 目前所见字段包括 shot_id、asset_id、engine、source_range、framing/motion、output_config；未显式覆盖独立 edit_span、源素材内容 hash、依赖版本及全部输出依赖，需要核对具体调用路径是否已通过其他契约补足；同时 diff 中缓存命中依据为先前状态和 output_path。必须验证文件存在/哈希/配方，建立 Take 与 Clip 级区分，而不是假定此处就是唯一实际缓存实现。
7. `director_v2/production_bridge.py::_synthesize_candidate_from_rendered_shot` 的 legacy 适配有默认 event_value=75、shot_quality=82 等估值及默认视角。抽样看到 edit_pipeline 和 planar_pipeline 的 audit 调用未传 selected_candidates；mixed_pipeline 传入候选/brief/group/rhythm。因此需要把缺失证据标为 UNKNOWN，不允许适配默认值作为事实或通过依据；核对渲染前规划与渲染后审查的实际因果关系。
8. `storyboard.py` 已能读 Folovo 的 ovo.storyboard-handoff/1，并转为候选。应改为适配创作意图、证据检索、空缺标记，不把分镜的计划时间直接当真实源素材时间；禁止无证据镜头自动渲染。
9. 官方文档仍将独立 Gold、物理 1h 素材、Premiere/Resolve 真机、GPU 等外部 Gate 标为未完成。CapCut 9.9.0 最小工程 7/7 是范围有限证据；128 次转换零崩溃不等价于完整兼容。

上述是静态抽样线索而非已复现的运行时缺陷，先在 V0 复核实际入口、测试、产物与调用链。

## 2. 产品边界及四条入口

| 路径 | 一句话任务 | 最小成功输出 | 不强制执行 |
|---|---|---|---|
| Discover | 找出最值得保留的精彩瞬间 | 可播放并可选事件、单片段 MP4 | 成片/新建大项目 |
| Reframe | 我知道哪段好，帮我选视角 | 同步候选 Take、选中镜头 | 重跑全素材分析 |
| Story | 用这些素材讲一个故事 | 证据支持的可播放成片 | 套模板或凑满时长 |
| Revise | 这个镜头太晃/太远/不对 | 目标修改后的对比与新版本 | 全量重剪/覆盖已锁内容 |

用户也可以从参考成片、选中片段、已有项目或 Folovo 已批准分镜进入。故事先行和素材先行共用事实库；草稿不要求用户填写专业字段。摄影知识藏在默认决策和自然语言中，必要时提供精调。无交互时需结构化输出可用结果、拒绝/缺口原因和下一步建议。

## 3. 架构与对象所有权

Host Agent 负责意图、工具选择、对话和授权；Vidovo 负责摄影/剪辑专业策略与结构化状态；UEP 负责时间线、媒体/时基、坐标映射、执行、工程编译；外部模型仅提供语义推断/辅助评审，不可直接写 UEP 或修改锁。

Asset/Projection/MediaClock → Spatial Graph (球面轨迹或观测) / Planar observation → EventGraph (事件时序及证据) → Candidate pool (可用素材机会) → ShotIntent (创作选择) → Take (具体实现及修订) → Clip Instance / OTIO (节目时钟、轨道、切点、转场) → RenderRecipe/Deliverable/Receipt。

- Event：发生什么，候选和语义可修订，引用资产、事件阶段及证据；不强行赋予用户意图。
- ShotIntent：表达什么，目标主体/event/role、必保阶段、表达目标、景别/运动意图、时长范围、风格、约束和偏好，独立于已占用时间线位置；复用既有 ShotIntent/EditorialShot/CandidateShotV2 字段，迁移不重写全部。
- Take：如何实现，为具体 asset hash/source time/engine/recipe/轨迹/投影，拥有 take_id + revision、parent、依赖证据、约束判定、预览和产物引用。一个 intent 可以有不同 Take（必要时跨资产）。Take immutable；修改产生新 revision；语义缺口为 BLOCKED/UNKNOWN。
- Clip Instance：OTIO timeline clip/metadata 持有 clip_id、take_id + pinned revision、timeline range、对 Take source range 的 edit trim、speed/audio/transition（可按实现范围分层 bake）。同一 Take 可多处使用；不跟随最新 Take 自动替换；改一个实例无需改变其他实例。
- Narrative plan：各 ShotIntent/Clip 的组合、角色、节奏、声音及证据引用；相邻关系不回写事实图。保持 CreativeBrief、ShotGroupPlan、RhythmSoundPlan，不另起全套架构。
- UEP 只识别通用工程契约与 namespaced extension。旧 schema 通过只读 decoder/精确映射/可回退的 schema migration；新版本写一个权威状态。
- RenderRecipe 由 Take + 实例覆盖 + output profile 编译；缓存有独立源解码、感知、候选、Take preview、高清渲染、时间线合成、工程交付分层。内容寻址键包含真实依赖；禁止以 shot_id 一项判断相同画面。

## 4. 创作闭环

要求 → 查询事实/召回候选 → 创作意图 → 约束检验 → 双引擎编译 → 动态候选预览 → 用户选中或 Agent 选择 → 像素/声音/Critic 审查 → 修改或锁定 → 交付回执。

例：真实滑雪素材中跳跃，用户要求“突出腾空、动作完整、不要晕”。同一事件可呈现主体跟拍、环境交代、动作侧向（仅当真实视向包含动作）、POV（仅当原机确实具备前向路况证据）。编译前验主体可见、事件峰值完整、视角和分辨率是否可行；无需凑足 4 个。若视角不足，降级可用 Take 并说明，不伪造物理机位。用户点“这个很好”，锁定 Take revision；“其他镜头更快一点”只重新组合邻接区域/其他镜头，不触碰锁定内容。音频衔接若必须改变，显式记录影响并在锁冲突时询问。

### 4.1 双引擎
- 全景：使用球面观察方向、可验证主体轨迹、参考 frame、HFOV/VFOV/IFOV、极区/接缝/自拍杆盲区、输出分辨率约束。视角搜索根据事件阶段、多主体、方向和用户意图；轨迹规划保留静止和加减速区间；运动要有功能，默认勿乱转。
- 平面：遵循原始摄影意图、画面边界、主体可见与源像素裕度；默认保留原构图。只在合理时裁切/二次构图/有限数字推拉；无法生成新物理观察方向，不凭空补边。
- Mixed：在叙事角色与事件证据上合并，不按照素材格式排序，也不直接混合未校准的两引擎分数。保留跨资产同步误差、色彩/音频连续性及不确定性。

### 4.2 高光与叙事
高价值事件 != 高质量画面 != 当前故事最需要镜头。Candidate Recall 优先，Selected Precision 次之；事件阶段完整；可用跨角色空镜/B-roll、人物反应、交代和收束。事件时长使用 event/usable/edit span，按动作边界、对白和节奏变化非固定秒数。初始场景：骑行/滑雪等运动、旅行/风景、家庭/活动。先选择合格事件，再优化表达；真实性约束高于叙事模板。

### 4.3 Agent 与剪辑知识
沿用现有 Host MCP/CLI/Skill，内部提供 discover、propose_takes、preview、choose_take、plan_story、patch、lock、compare、deliver、review 等语义操作，映射既有接口而非公开几十个同义工具。LLM 解析意图和歧义；确定性规划器执行几何、时间、修订、权限；必要时 VLM 针对派生帧补证据。本地保存原始素材，云调用显式授权、预算和停止条件。31 项 Editing Skills 按适用场景、触发证据、例外与收益消融管理；没有独立效果增益的规则降级或退役。

### 4.4 版本事务
Patch = target type/ID + base revision + change scope + preserve fields + lock policy + acceptance check。先 dry-run 显示变化及影响范围；冲突/未知目标拒绝，不能 clamp。执行产生新的 Take/Timeline revision 与 Diff；修改时只触发依赖闭包。按需要选择留在草稿、比较、确认、撤销/重做和恢复分支。时间线顺序变化通常只重组；时长修改要严格区分 Take source range、实例 trim、节目时钟与声音、转场；改变输出尺寸/FPS/色彩可能触发全量重渲。ID 不重用表示不同对象，受锁保护的字段和画面范围明确。允许关联变化时明示并请求确认；不以自动评审分数覆盖用户确认。

## 5. 质量验证（先建立基线，再冻结门槛）

### 非补偿性 Hard Gate
- 0 个错误主体、错误必保事件、受锁字段/镜头 unauthorized change、不可播放、严重接缝/黑帧/音频异常、用户明确要求被违反。
- 非目标实例/Take revision 100% 保持（既定依赖闭包之外），非目标高清镜头重渲 0；缓存实际文件 hash/配方检查，锁冲突必须阻断或明确询问。
- 真实 Follow 关键动作阶段每受测镜头主体可见率 >=95%；候选 S/A 事件召回 >=90%，最终高光精度 >=80%；保留时间边界误差和峰值覆盖。
- 三角色 MOS 至少各一评审（可用已有标准），镜头和成片各场景/意图最低角色均值 >=4.0/5 为目标。不得用自动 MOS 替代人工 MOS。原有综合分可诊断，不能补偿 Hard Fail，也不能替代意图、叙事、工程各门禁。
- 局部修改意图满足率 >=90% 初始目标；版本/锁定不允许未授权变化；同时报告置信区间、样本数与失败类别。
- Long-footage: 10min/1h 真实素材冷/热缓存，首个可用片段耗时、成片验收时间、人工分钟、CPU/GPU/内存/显存/磁盘、失败恢复、实际调用/价格。不由短片线性外推；具体性能门槛按设备/格式/分辨率基线冻结。

### 评测规模分层
Pilot 先用约 12 段授权素材（全景/平面/混合有覆盖，运动/旅行/家庭为核心），约 30–50 个事件、约 20–30 次真实多轮修订；用于发现主要失败和冻结协议，不替代现有真实 Gold 正式要求。正式 Gold 延续已注册的 56 条与 dual-engine 250-task 等各自范围，维护独立数据版本，先厘清协议之间的交叉，不能把小集冒充正式验收。素材划分用视频/拍摄 session 为单位防止候选泄漏；训练调参、回归与冻结盲测隔离。

### 对照与归因
同素材、相同任务/时长、分辨率和预算，随机化匿名成片：
A 人工/传统 baseline；B v1.23 冻结输出；C 新摄影编译/语义候选；D C+叙事与声音；E D+多轮协作/局部修改（另报交互成本）。单独实验旧新感知/规划，不把多个同时变化的因素归因为某一功能。记录 pairwise win/tie/loss、分层 MOS、接受率、人工分钟、每验收片段耗时/成本、严重缺陷。自动审查与人工对照做校准，若不能稳定找出真错或误杀、不得作为自动修复唯一依据。
与传统 NLE/原厂工具使用同任务可比；与 Storyboarder.ai 只比较摄影语义、可控修改和创作效率，不把生成素材和真实拍摄素材的真实性/总分直接比较。

## 6. 版本规划与验收顺序

用阶段编号避免与已发布 v1.23.0 的版本号冲突，建议映射 v1.24–v1.29，实际由 release owner 决定。时间按一名核心开发者+AI 辅助、可并行评测估算；取决于素材、机器与评审，不是承诺。建议最先完成约 1–2 周基线，之后每个阶段 1–3 周，可按结果跳过或合并。已有实现经测试符合则 Close/Verify，不新建同义工程。

| 阶段 | 交付 | Release gate |
|---|---|---|
| R0 / v1.24 收敛 | 冻结 v1.23；真实任务集、单一 ID/证据链、缓存和旧适配修复 | 三管线可追溯，关键回归通过；Pilot 基线可复现 |
| R1 / v1.25 镜头对象 | Intent/Take/Clip、局部 patch、锁定、事务和精确 cache | 稳定 ID、旧项目迁移、无关修改归零 |
| R2 / v1.26 摄影效果 | 数据驱动的多机位、编译、候选预览，实拍验证 | 可观看真实候选；运动稳定、主体/高光指标与优选盲评 |
| R3 / v1.27 创作交互 | Discovery/Reframe/Direct/Story 四入口、自由取景、自然语言修订 | 一条完整多轮任务可独立完成；质量与人工分钟可测 |
| R4 / v1.28 导演与剪辑 | 叙事、素材反向检索、局部重排、节奏声音与混剪 | 不增加无证据段落；新旧盲测质量改善，无场景退化 |
| R5 / v1.29 交付与效率 | 长素材、GPU、可靠性、多 NLE 真机与工程损失说明 | 完成可用长素材；受支持宿主真机验证；不把未测宣称通过 |

正式质量结论独立于版本号及工程发版；外部 Gate 不满足则标注具体未验证能力。R0–R2 为核心，不要让 R4/R5 的扩张拖累首个可用镜头。可将全部版本号压缩为 3 个发布版，但先保留 Gate 次序。

## 7. 研发工单（建议 40 项，先与既有 ID 去重）

表中 P0：阻断下一步或核心体验；P1：影响导演、交付或扩大场景；P2：独立探索。估算 S=0.5–1 人日，M=2–4 人日，L=5–10 人日，仅规划级，素材和外部验证不在代码人日内。现有工单已存在（如 EVAL-001、NLE-001、PERF-001/002、GPU-001）时沿用 ID，不重复创建。

| ID | 阶段/优先级/规模 | 内容及代码落点建议 | 可验证验收 |
|---|---|---|---|
| GOV-NEW-01 | R0 P0 M | 冻结 Git SHA、包/模型/FFmpeg/机器/输入 hash、三主路径调用地图 | 同一冻结任务可重放；区分现有/兼容/待验证 |
| GOV-NEW-02 | R0 P0 M | 收敛旧 spatial/planning/director 和 v2、highlight、review 路由 | 三管线只读写一个权威 selected revision；适配器无静默分歧 |
| PROOF-NEW-01 | R0 P0 M | production_bridge 现有候选透传、删掉默认评分作为事实的可能 | legacy 缺证据 UNKNOWN；无法以默认值获得 PASS；真实 source/shot 对应 |
| PROOF-NEW-02 | R0 P0 M | 规划→执行→像素核验→最终成片因果追踪 | 任一 Take 精确溯源；修改计划能证明影响了实际渲染参数 |
| EVAL-001 | R0 P0 L | 延续真实 Gold 阻塞，建 Pilot 及冻结分层测试 | 双人独立标注与分歧处理；保留负例/素材授权/版本；未达规模标未测 |
| EVAL-108 | R0 P0 M | 统一首可用、验收时间、人工 edit distance、置信区间 | 三种路径记录原始日志，报告同素材基线 |
| CACHE-NEW-01 | R0 P0 M | qa/incremental 与已有 render_cache/recipe 依赖完整性审计 | edit span、源 hash、配置、速度、音频或 renderer 变化命中/失效符合协议 |
| CACHE-NEW-02 | R0 P0 M | 缓存内容校验 | 缓存文件删除、损坏、同路径源被替换，不能错误复用 |
| CRE-01 | R1 P0 M | 合并既有 ShotIntent/EditorialShot/v2 合同字段定义 | 单 intent 跨合理 Take；事件与意图区分；原方案可迁移 |
| CRE-02 | R1 P0 L | Take revision immutable、父子关系、候选索引与产物引用 | A/B 两 Take 可共存；切换回旧版本不会覆盖新版本 |
| CRE-03 | R1 P0 M | Clip Instance / OTIO pinned take refs、instance override | 同 Take 使用两次，改其中一次只改目标实例 |
| CRE-04 | R1 P0 M | 旧项目迁移、schema 版本、可回读与回退 | 使用既有 UEP fixture；原文件不可破坏，未知字段保留或回执 |
| CRE-05 | R1 P0 M | Patch contract、stable target、base_revision、dry-run、preserve | 未知/过期/歧义 target 不执行；范围差异可读 |
| CRE-06 | R1 P0 L | lock policy、依赖传播、冲突提示，TaskVersionStore 扩展 | 局部修订、全局节奏、自动修复均无法覆盖锁；冲突询问 |
| CRE-07 | R1 P0 M | 原子 commit、分支、restore、undo / redo | 重启、失败、取消均能恢复；已提交版本不被静默覆盖 |
| CRE-08 | R1 P0 L | Take/Clip/Assembly 分层增量 DAG | 仅改取景→只重渲目标；只改排序→仅组装；音频/输出变更影响范围正确 |
| CAM-NEW-01 | R2 P0 M | scene-aware 候选生成，弱化固定四机位 heuristic | road/subject 需观测支持；无法支持则输出更少候选及原因 |
| CAM-NEW-02 | R2 P0 L | 摄影语义→双引擎 compiler，主体/动作/构图/稳定约束 | “跟人物/看环境/更近/更稳”由观测驱动，无证据未知；平面禁止新物理机位 |
| CAM-NEW-03 | R2 P0 L | 关键事件驱动轨迹与主体/地平线保护 | 真实峰值时刻可读，静态无需运镜，跨接缝不跳变 |
| CAM-NEW-04 | R2 P0 M | 镜头候选多样性及质量 Pareto 选择 | 合格候选在角色、可见主体/视向、节奏的明确差异；不凑数量 |
| CAM-NEW-05 | R2 P0 M | 源采样/IFOV/目标画幅/分辨率预检 | 不超声称画质，真实输出可检查；超限给出放宽 FOV/分辨率方案 |
| CAM-NEW-06 | R2 P0 M | 同时间源 clock 的快速动态代理预览，首片优先 | scrub 同步/方向/关键动作一致，preview/高清几何一致；失败显示 |
| HL-NEW-01 | R2 P0 L | 真实候选召回与意图检索，时序边界、空镜/反应 | Recall>=90%、Precision>=80% 目标；逐场景报告，真实独立标注 |
| EVAL-003 | R2 P0 L | 现有摄影 A–E 与竞品盲评真实补证据 | 同任务输出匿名对照，MOS/偏好及失败归因 |
| UX-NEW-01 | R3 P0 M | Discover-only 事件浏览、拒绝/选择与导出 | 不新建成片项目也能从真实素材得到 MP4 |
| UX-NEW-02 | R3 P0 M | 直接重取景、关键事件同步 Take 比较 | 选择/自由取景/撤销后保存，预览状态可恢复 |
| UX-NEW-03 | R3 P0 M | UI 对话上下文指向稳定 ID/选中 Clip、dry-run 比较 | “这个/第二个/上一个版本”正确解析，否则询问；越界绝不选错 |
| UX-NEW-04 | R3 P0 M | 局部修订实际执行与明确锁、diff、重渲回执 | 约定修订集目标达成率>=90%，非目标 100% 保持 |
| AG-NEW-01 | R3 P0 M | Skill/MCP/CLI 任务操作收敛与一致语义 | 默认最小工具清单，新旧入口兼容；同任务三入口一致 |
| AG-NEW-02 | R3 P1 M | 不确定性、有界模型补证据/预算、权限与拒绝原因 | 测无素材/未知人物/低置信度/超预算，不编造完成 |
| AG-NEW-03 | R3 P1 M | PersonalCreativeMemory 的偏好生效及撤销 | 显式信号更新；单任务 override 不污染长期偏好；可删除 |
| DIR-NEW-01 | R4 P1 L | Content-first / Story-first 双向证据检索 | 必要故事节点可追溯，空缺显式标注，不产生虚假事件 |
| DIR-NEW-02 | R4 P1 M | ShotGroup / NarrativeRole 的锁定与局部重排 | 不重排已锁时间线；三种用户意图同素材实质不同 |
| DIR-NEW-03 | R4 P1 L | 跨素材 EventGraph、主体关联时钟证据 | 低置信关联 UNKNOWN；错误合并不自动成片；去重复但保留真实不同事件 |
| DIR-NEW-04 | R4 P1 L | 节奏、原声、对白、颜色、转场的局部约束与质检 | 关键对白完整，AV<=1帧目标；不覆盖锁，渲染实际反映计划 |
| DIR-NEW-05 | R4 P1 L | Editing Skills 31 项消融、按场景验证、退役 | 相同任务/预算下比较规则开关；无获益/严重退化规则标记或退役 |
| DIR-NEW-06 | R4 P1 M | Folovo storyboard-handoff → intent slots & retrieval | 计划时间与 source 时间分开；无 evidence 的分镜不能自动宣称可交付 |
| PERF-001/002 | R5 P1 L | 真实 10min/1h 冷/热、取消/恢复、资源检查 | 设备/输入/输出/实测日志，不能外推；错误可恢复 |
| GPU-001/NLE-001 | R5 P1 L | 并行验证 GPU 与原厂、Premiere/Resolve 真机、CapCut 扩样本 | 逐宿主/版本/特性打开编辑保存重开导出；exact/approx/baked/blocked |
| DEL-NEW-01 | R5 P1 M | 多版本输出、工程源引用完整与交付 QC | MP4 可播放，按需 OTIO/UEP 与相应 NLE，差异和失败显式报告 |

（按行共 40 个任务包，已有 ID 的复合任务包应在原 backlog 下拆回其子工单。）

## 8. 前十个工作日建议执行顺序

Day 1：冻结 v1.23 基线，搜集全部已实现对应 ID 与测试证据。Day 2–3：选定授权实拍 Pilot，跑 Discover/Reframe/Story/Revise 四路径，把各产物、调用链、实际 MP4 收齐。Day 4：定位旧新规划、审查适配的分歧与 ID 泄漏；建立 regression。Day 5：核对缓存 edit_span 等依赖，验证“改镜头时长是否真改变输出”“非法序号是否阻断”。Day 6–7：收敛 ShotIntent/Take/Clip 合同与兼容接口，优先单场景纵向打通。Day 8–9：同事件的两个/三个真实可观看 Take + 选择、锁定、局部修订、回滚；记录人工分钟。Day 10：拿 v1.23 原样片做匿名对照，决定是否进入 R2。若质量问题主要来自感知、不可跳过感知修复；若主要来自几何、优先摄影编译；若主要来自版本/失败，优先事务和可靠性。

## 9. 停止条件与留待后续

- 若主链一致性与证据缺口未修复，冻结新增规划器、规则和功能型 success 指标。
- 若新候选不能在真实事件上改善可用率/盲测或提高人工效率，保留简单 baseline，不扩展机位预设；同理无增益的技巧不升级默认策略。
- 若两种引擎在新场景质量退化，不能用混合综合分遮蔽；保持旧路径/回退。
- 文本生成视频、三维重建、新专业 NLE、完整剧本编辑器、自动发布及更广格式扩张不在主计划。后续生成补镜如探索，显式生成标签和用户授权，不能混同真实证据。
- 对 Storyboarder.ai 当前研究只使用用户提供的公开行为归纳；未进行登录运行时追踪，不复刻其界面或内部实现。

## 10. 参考依据与边界
- 用户提供《Storyboarder.ai 深度逆向研究｜对 Vidovo 的产品与架构启示》。
- [README](https://github.com/roy-tong/Vidovo/blob/main/README.md)
- [v1.23 release](https://github.com/roy-tong/Vidovo/blob/main/docs/release-v1.23.0.md)
- [v1.22 director](https://github.com/roy-tong/Vidovo/blob/main/docs/release-v1.22-ai-director-architecture.md)
- [v1.19–1.21](https://github.com/roy-tong/Vidovo/blob/main/docs/release-v1.19-v1.21-bilibili-craft-upgrades.md)
- [双引擎 ADR](https://github.com/roy-tong/Vidovo/blob/main/docs/adr-dual-engine-v2.md)
- [architecture decisions](https://github.com/roy-tong/Vidovo/blob/main/docs/vidovo-architecture-decisions.md)
- [shot planning](https://github.com/roy-tong/Vidovo/blob/main/docs/shot-planning-spec.md)
- [evaluation](https://github.com/roy-tong/Vidovo/blob/main/docs/evaluation-standard.md)
- [external gates](https://github.com/roy-tong/Vidovo/blob/main/docs/vidovo-external-blockers.md)
- [revision](https://github.com/roy-tong/Vidovo/blob/main/360-agent/src/agent360/revision_engine.py), [incremental](https://github.com/roy-tong/Vidovo/blob/main/360-agent/src/agent360/qa/incremental.py), [production bridge](https://github.com/roy-tong/Vidovo/blob/main/360-agent/src/agent360/director_v2/production_bridge.py), [multi-angle](https://github.com/roy-tong/Vidovo/blob/main/360-agent/src/agent360/multi_angle_runtime.py), [storyboard](https://github.com/roy-tong/Vidovo/blob/main/360-agent/src/agent360/storyboard.py)。

本轮只读公开仓库及抽样源码，未下载完整工程、运行测试、验证真实成片或检查本地未提交变更。本文版本编号、分阶段安排、Pilot 规模、部分阈值为研发建议，不代表当前已达成绩。
