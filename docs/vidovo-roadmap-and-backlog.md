# OVO Lab · Vidovo 新架构路线与版本工单

基线：V1.1.0 工程候选  
修订日期：2026-12-06（v1.6.0–v1.7.0 补记：2026-12-09）

状态：V1.2 研发范围、所有权、依赖与 Gate 冻结；Spatial Graph v0.1 仅为实验 Schema，不冻结全部技术规范
架构合同：`docs/vidovo-architecture-decisions.md`  
关联审计：`docs/vidovo-progress-review.md`

## 1. 产品与数据边界

**OVO Lab · Vidovo** 是用户侧 AI 空间摄影与剪辑产品。UEP 是独立基础设施，采用 OTIO + Spatial Metadata Spec + NLE Compiler，不依赖 Vidovo 或任何模型。

- UEP Core 拥有 Timeline、Media Reference、Timebase、Calibration、CoordinateFrameGraph、Camera Trajectory、RenderRecipe 和工程回执。
- Vidovo Extension 拥有 Spatial Graph、Candidate Pool、Shot Intent/Plan、Selection/Preference 及其业务证据。
- UEP 仅提供命名空间 Extension 读写机制，不理解 Vidovo 业务对象。
- `360agent`、`agent360`、`360-editing`、`360-agent/` 暂时保留为兼容技术标识；用户文案使用 Vidovo。
- 默认交付 MP4；需要继续编辑时才生成 UEP/NLE 工程。
- 首个产品突破口是专业创作者的 Discovery：更快找到正确镜头，而非单纯生成更多 AI 镜头。

## 2. 冻结主架构

```text
Understand
MediaStream + SensorStream + SphericalStream
  → TimeMap + CoordinateFrameGraph
  → Sensor / Audio / Visual Recall
  → Adaptive Viewport + Multi-frame VLM
  → Vidovo Spatial Graph

Plan
Spatial Graph + User Intent
  → Shot Intent / Shot Plan（概率性摄影决策）
  → Spatial Engine（确定性约束求解）
  → Quaternion + FOV Camera Trajectory

Render
Camera Trajectory + RenderRecipe
  → Proxy Preview → Selected Highlights → E1 MP4 with Handles
  → OTIO / UEP / NLE Compiler → Translation Receipt / Proof Bundle
```

三层语义不得混用：

| 层 | 内容 | 所有者 |
|---|---|---|
| Scene Understanding | Object、ObjectTrack、Observation、Region、Event、Relation | Vidovo Extension |
| View Understanding | 可见性、遮挡、角范围、FOV、Viewport Evidence | Vidovo Extension；投影执行复用 UEP |
| Shot Understanding | Shot Intent、Shot Plan、构图和质量约束 | Vidovo Extension |
| Time / Coordinate / Trajectory / Render | 时钟、坐标变换、四元数轨迹、编码和 Handle | UEP Core / UEP Spatial |

LLM 不逐帧输出 yaw、pitch、FOV。首版 Shot Intent 只承诺 Static / Follow / Reveal，Lead / Sweep 不进入当前 Agent Contract。

## 3. 版本路线与 Gate

| 版本 | 核心目标 | 必须证明 | 不纳入本版承诺 |
|---|---|---|---|
| V1.1 当前基线 | 确定性渲染与工程链路 | 双品牌 RAW、MP4、UEP/NLE 文件、有限回读 | 语义理解、宿主 G4、商业发布 |
| **V1.2 Spatial Foundation** | 时间、坐标、Graph、Gold Set 与性能基础 | 数学和检测分层验收；Graph 身份/Revision/证据；真实标注与冷/热性能基线 | 真实 VLM、高级 Shot Planning、复杂 NLE 合并 |
| **V1.3 Active Perception** | 分层召回与按需多帧理解 | IMU/音频/视觉并集召回、真实 VLM、空间感知 A–E 对照 | Shot Planning Benchmark、全自动成片 |
| **V1.4 Shot Planning & Discovery** | 多机位、多运镜、选择后渲染 | Static/Follow/Reveal、独立 Planning Benchmark、确定性 QA、Discovery 效率 | Lead/Sweep、任意运镜、复杂三方合并 |
| **V1.5 Production Interop** | 长素材与工程生产化 | 小时级经济性、视觉回执、受限 NLE 闭环、真实 Agent 入口 | 任意工程无损往返、商业 PMF |
| **V2.0 Commercial Release** | 可分发且用户价值成立 | 授权、真实用户完成率/保留率/节省时间/复用/付费 | 以工程测试替代商业验证 |
| V2.1+ | 专业摄影智能资产 | 授权数据、偏好与客观质量分离、规划模型评估 | 默认用用户素材训练 |

### V1.2 Gate

- BASE-001 已冻结 V1.1 基线、依赖版本、双品牌回归和已知问题清单。
- GEO-001A 数学正反变换误差 ≤ `1e-6 rad`；GEO-001B 使用分辨率对应的 1–2 等效像素目标，并报告标注不确定性。
- TimeMap 与 CoordinateFrameGraph 规范及真值测试通过，坐标关键约定先于 Graph Schema 定稿。
- Spatial Graph 属于 Vidovo Extension，支持 ObjectTrack、merge/split、证据状态、Provenance 和 Revision 缓存失效。
- 同一 Graph Revision 被两个 Shot Intent 引用，无需重新扫描。
- Adaptive Viewport 按需生成透视证据，不默认固定六面。
- Synthetic Fixtures 与 Real-world Gold Set 分开；真实双人标注规范与初始数据可用。
- 10 分钟真实素材形成冷/热缓存性能基线，优化前后对照可复现。

### V1.3 Gate

- SIG-003 独立完成双品牌 IMU 解析、标准化、特征、时间映射和异常处理。
- 音频、IMU、视觉候选保留原始证据；输出 EventCandidate/MotionCandidate，不直接输出语义 Event。
- VLM 使用按需透视与多帧；支持 `stop`、`request_more`、`abstain`。
- 云端授权明确素材范围、帧/音频内容、原视频禁令、保留策略和撤销方式，本地处理默认优先。
- 空间感知 A–E 对照完成，其中 E 仅为 Graph 多视角融合与对象关联，不含 Shot Planning。
- Candidate Recall、Selected Precision、Spatial Accuracy 和成本分组报告；阈值按事件类型冻结。

### V1.4 Gate

- 同一 Graph 生成 Static、Follow、Reveal 三类 Shot Plan，支持 16:9 与 9:16。
- Primitive / Motion Intent / Template / Trajectory 分层，轨迹确定可复现。
- 独立 Shot Planning A–E Benchmark 完成，含人工盲评 MOS 和成对偏好。
- 默认低清预览，只有选中镜头进入高质量渲染；Handle 默认 2 秒但可配置。
- QA-001 确定性检查全部通过，高级 CRITIC 不阻塞基础交付。
- Discovery 记录找到目标镜头时间、候选到选定效率和是否仍需回到原素材寻找。

### V1.5 Engineering Gate

- 1 小时素材具有耗时、内存、磁盘、模型调用和单位成本报告，取消/恢复正确。
- 真实视频视觉质量与 Recipe 哈希进入 Proof Bundle。
- Premiere / Resolve 按明确版本、OS 和路径完成受限支持矩阵：入出点、移动、删除、重取景与素材绑定保护。
- 新增片段/轨道、转场、变速按矩阵支持或明确冲突/损耗，不静默破坏编辑。
- AGENT-001 为 P0：真实 Codex 自然语言与全局 Skill 安装通过。
- 安装、依赖诊断和后端异常可复现。

### V2.0 Commercial Gate

- 分发许可、安装包、升级和回滚审计通过。
- 5 人测试仅用于发现工作流问题；扩大测试前预注册最低标准。
- 首次任务完成率、候选保留率、修改率、单位素材节省时间、重复使用率、真实付费转化均有原始记录。
- 不用 5 人反馈或工程 Gate 代替产品市场验证。

## 4. 工单规则

- **重要度**：S0 = 正确性或发布必需；S1 = 重要增强；S2 = 可延后优化。
- **优先级**：P0 = 当前版本强制 Gate；P1 = 非强制或后续释放；P2 = 机会性任务。
- **状态**：Todo / In Progress / Blocked / Done。Gate 必需项不得标为 P1。
- Done 必须有测试、产物、回执或真实用户/宿主证据。
- 当前只释放 V1.2 详细合同，后续工单在上一 Gate 后细化。

## 5. V1.2 工单：Spatial Foundation

| ID | 内容与范围 | 影响范围 | 重要度 | 优先级 | 前置 | 验收与证据 | 状态 |
|---|---|---|---|---|---|---|---|
| BASE-001 | V1.1 基线冻结、依赖版本、双品牌全链路回归、已知问题清单 | 全仓库、benchmark、release | S0 | P0 | 无 | RAW→MP4→UEP/NLE 回归；独立基线回执 | Done |
| TIME-001 | 视频/音频/IMU TimeMap、原始时基、偏移、漂移拟合与残差 | `temporal.py`、sensors、MediaStream | S0 | P0 | BASE-001 | 合成时钟真值 + 双品牌映射；不预设线性漂移 | Done |
| COORD-001 | Sensor/Body/Optical/Horizon/Reference/ERP/Viewport CoordinateFrameGraph | `spatial.py`、reproject、Specs | S0 | P0 | BASE-001 | 各帧转换与命名测试；无深度时禁止 World XYZ | Done |
| GEO-001A | 数学投影、正反变换、四元数、极区和接缝 | `reproject.py`、`spatial.py` | S0 | P0 | COORD-001 | 数学误差 ≤1e-6 rad；无 NaN/翻转 | Done |
| GEO-001B | 多视角检测回写、跨接缝关联、去重与真实像素误差 | `tracking.py`、fixtures | S0 | P0 | GEO-001A | 1–2 等效像素初始目标；关联/极区/分辨率报告 | Done |
| EVAL-001 | 标注规范、Synthetic/Real Gold 分离、Asset/Object/Track/Event/View/Shot Schema | evaluation、specs、fixtures | S0 | P0 | 无 | 双人复核；Shot 实评留 V1.4；初始真实 Manifest | Blocked |
| GRAPH-001 | Vidovo Spatial Graph v0.1、Object/ObjectTrack/Observation、身份作用域 | `360-agent/spatial/`、Extension Schema | S0 | P0 | TIME-001、COORD-001、EVAL-001 | UEP Core 无业务 import；关联置信度、merge/split、UNKNOWN 测试 | Done |
| GRAPH-003 | OBSERVED/INFERRED/UNKNOWN/CONFLICTED/HUMAN_VERIFIED、Provenance、Revision 与缓存失效 | Graph、evidence、indexing | S0 | P0 | GRAPH-001 | 修订链不覆盖；素材/时钟/标定/分析变化触发局部失效 | Done |
| GRAPH-002 | 通过 UEP 命名空间 Extension 持久化与复用 Graph | UEP extension API、Vidovo adapter | S0 | P0 | GRAPH-003 | UEP 不解析业务语义；二次任务不重复扫描 | Done |
| VIEW-001 | 按方向/角范围生成单帧、多帧、联系表与证据哈希 | Vidovo viewport、UEP reproject | S0 | P0 | GEO-001B | 按需方向/FOV/接缝处理；证据可复现 | Done |
| DISC-001 | Discovery Candidate Pool、来源与 Graph 关联；取消品牌硬编码和默认全选 | Runtime、contracts、review | S0 | P0 | GRAPH-002、VIEW-001 | 未选不高渲；未验证不称语义精选；来源可追踪 | Done |
| PERF-001 | 先测量冷/热基线，再按瓶颈优化解码、缓存、顺序扫描 | media、raw workflow、benchmark | S0 | P0 | BASE-001 | 优化前后同帧一致；10 分钟真实报告；不外推小时性能 | Blocked |
| BRAND-001 | OVO Lab · Vidovo 命名、README、Skill 与兼容说明 | docs、Skill | S2 | P0 | 无 | 用户命名统一，旧技术标识可用 | Done |

## 6. V1.3 工单：Active Perception

| ID | 内容与范围 | 影响范围 | 重要度 | 优先级 | 前置 | 验收与证据 | 状态 |
|---|---|---|---|---|---|---|---|
| SIG-003 | 双品牌 IMU 解析、采样率/坐标/单位标准化、姿态/角速度/角加速度/冲击等特征 | sensors、TimeMap、MotionCandidate | S0 | P0 | TIME-001、COORD-001 | 合成运动 + 双品牌真实解析；六类场景；缺失/异常/低置信度回执 | Done |
| SIG-001 | 音频能量、峰值、突发区间与 PTS 对齐，无音轨降级 | MediaStream、audio | S0 | P0 | TIME-001 | 合成音频真值与真实回执 | Done |
| SIG-002 | IMU/音频/视觉并集召回、去重和来源追踪 | discovery、Graph | S0 | P0 | SIG-003、SIG-001、PERCEPT-001 | 六类夹具；只输出 Candidate，不直接输出 Event | Done |
| PERCEPT-001 | 可替换主体检测、跨视角/跨接缝关联与对象生命周期 | vision、ObjectTrack | S0 | P0 | GEO-001B、GRAPH-001 | Precision/Recall、身份关联、角度误差分组报告 | Done |
| ACTIVE-001 | 真实本地/云 Provider、结构化 Judgment、任务级授权与撤销 | VLM、providers、privacy | S0 | P0 | VIEW-001 | 小样本真实验证；未授权/无配置/失败不伪造 | Partial |
| ACTIVE-002 | stop/request_more/abstain、多帧补充、边际收益与预算停止 | active perception、Viewport | S0 | P0 | ACTIVE-001 | 三种停止路径和证据不足弃权测试 | Done |
| EVAL-002 | 空间感知 A–E：ERP/固定视角/传感器透视/主动多帧/Graph 融合 | eval、benchmark | S0 | P0 | EVAL-001、ACTIVE-002 | 不含 Planning；固定 VLM；等预算/等质量与分组报告 | Blocked |
| COST-001 | 调用、Token、本地算力、磁盘与单位成本策略 | Runtime、Router、receipts | S1 | P0 | ACTIVE-002 | 预算可执行；不预设 IMU 节省比例 | Blocked |

## 7. V1.4 工单：Shot Planning 与 Discovery Mode

| ID | 内容与范围 | 影响范围 | 重要度 | 优先级 | 前置 | 验收与证据 | 状态 |
|---|---|---|---|---|---|---|---|
| PLAN-001 | Shot Intent / Shot Plan v2、主体、叙事、画幅、构图、质量、置信度 | Vidovo contracts、Schema | S0 | P0 | GRAPH-003 | v1 兼容；Graph/Plan 分离；仅 Static/Follow/Reveal | Done |
| ENGINE-001 | Primitive / Motion Intent / Template / Trajectory 分层与确定性约束 | UEP Spatial、Vidovo planner | S0 | P0 | PLAN-001 | Static/Follow/Reveal 可复现；角速度和主体完整率报告 | Done |
| PLAN-002 | 每事件 2–3 个候选机位与推荐理由，不默认全部高渲 | director、candidate pool | S0 | P0 | ENGINE-001 | 同事件多方案共享 Graph Revision；横竖屏可比较 | Done |
| DISC-002 | 低清 Review、选择/拒绝和自然语言定点修改 | Review、MCP、Skill、Runtime | S1 | P0 | PLAN-002 | 只改指定 Plan，不全素材重分析；操作回执 | Done |
| DISC-003 | 专业 Discovery 效率与信任评测：找镜头时间、选定效率、回原素材率 | eval、Review、用户研究 | S0 | P0 | DISC-002 | 有原始任务计时与信任记录，不只看 Shot 数量 | Blocked |
| RENDER-001 | 选中后高渲、可配置 Handle（默认 2 秒）、Recipe 身份与缓存失效 | editing、render、delivery | S0 | P0 | DISC-002 | 未选不渲染；边界正确；Graph/Plan/Trajectory/Engine 版本参与缓存 | Done |
| QA-001 | 解码、帧数、时间码、音画同步、分辨率/FPS、黑帧、哈希、Handle | validator、Proof Bundle | S0 | P0 | RENDER-001 | 全部确定性检查有缺陷夹具与真实回执 | Done |
| CRITIC-001 | 高级模糊、遮挡、畸变、稳定性与流畅度评价 | critic、quality | S1 | P1 | ENGINE-001 | 不阻塞 QA；客观质量与偏好分开 | Done |
| EVAL-003 | 独立 Shot Planning A–E Benchmark 与盲评 | eval、Gold Set、planner | S0 | P0 | EVAL-002、PLAN-002 | 固定中心/人工视角/规则/规划/多方案选择；MOS 与成对偏好 | Blocked |

## 8. V1.5 工单：Production Interop

| ID | 内容与范围 | 影响范围 | 重要度 | 优先级 | 前置 | 验收与证据 | 状态 |
|---|---|---|---|---|---|---|---|
| PERF-002 | 长素材分段、并行、断点续跑、增量分析与 1 小时 Benchmark | Runtime、RAW、indexing | S0 | P0 | PERF-001 | 小时级报告；取消/恢复；无重复拼接和内存失控 | Blocked |
| GPU-001 | CPU / FFmpeg v360 / GPU / 原厂 Studio 对照与后端选择 | render、benchmark | S1 | P1 | PERF-001 | 画质、帧率、显存、功耗、平台矩阵；不预设加速比 | Blocked |
| PROOF-001 | 真实 MP4 质量、音画同步、帧数与 Recipe 哈希进入 Proof Bundle | validation、delivery | S0 | P0 | QA-001 | 真实 visual_parity 有证据；缺失保持 UNCHECKED | Done |
| NLE-001 | 指定版本/OS 的 Premiere / Resolve 受限支持矩阵验收 | host、compiler、roundtrip | S0 | P0 | V1.4 | 入出点/移动/删除/重取景/绑定保护；其余行为明确损耗或冲突 | Blocked |
| ROUND-002 | 多级 Relink、新增素材/轨道策略、有限三方合并 | roundtrip、relink | S1 | P1 | NLE-001 | 不静默破坏编辑；不承诺任意工程；非 V1.5 复杂合并 Gate | Done |
| AGENT-001 | 全局 Codex Skill、真实自然语言 MCP 任务与兼容 CLI | Skill、MCP、CLI、安装器 | S1 | **P0** | DISC-002 | 新用户一次任务完成；旧命令兼容；回执可追踪 | Done（9/9，见 §13） |
| REL-001 | 独立安装包、可选后端、许可证、隐私与依赖诊断 | packaging、doctor、release | S0 | P0 | PERF-002 | 无研发环境安装；授权清单；异常可诊断 | Blocked |

## 9. V2.0+ 工单：用户价值与长期资产

| ID | 内容与范围 | 影响范围 | 重要度 | 优先级 | 前置 | 验收与证据 | 状态 |
|---|---|---|---|---|---|---|---|
| USER-001 | 5 名目标创作者封闭测试，仅发现工作流问题 | 产品、Review、支持 | S0 | P0 | V1.5 | 完成率、阻塞点和原始任务记录；不承担 PMF 结论 | Todo |
| USER-002 | 预注册最低标准后扩大测试，验证保留率、修改率、节省时间、复用和付费 | 产品、商业化 | S0 | P0 | USER-001 | 对照报告与真实付费转化；不事后修改门槛 | Todo |
| REL-002 | V2.0 正式发布、支持矩阵、升级与回滚 | Release、docs、分发 | S0 | P0 | REL-001、USER-002 | 外部 Gate 全通过；可安装、升级、回滚 | Todo |
| DATA-001 | Graph→Plan→Render→选择/修改→评价数据链，授权与偏好分离 | knowledge、eval、隐私 | S1 | P1 | USER-001 | 可撤回/删除；未选候选不自动作负样本 | Todo |
| DATA-002 | 镜头规划模型/规则蒸馏与端侧预研 | planner、模型、硬件 | S2 | P2 | DATA-001 | 与通用 LLM 对照；不替代确定性 Spatial Engine | Todo |

## 10. V1.2 释放顺序

### 工作流 A：几何与坐标基础

`BASE-001 → TIME-001 + COORD-001 → GEO-001A → GEO-001B`

TIME 与 COORD 的关键约定未冻结前，GRAPH-001 不定稿。

### 工作流 B：数据模型与评测

`EVAL-001 → GRAPH-001 → GRAPH-003`

Graph 必须等 TIME/COORD 约定；Shot 标注 Schema 可先定义，Shot 实评留 V1.4。

### 工作流 C：性能与工程基础

`PERF-001 → VIEW-001 → GRAPH-002 → DISC-001`

其中 VIEW 依赖 GEO-001B，GRAPH-002 依赖 GRAPH-003，DISC 同时依赖 Graph 与 Viewport。PERF 先测量再优化，冷/热缓存分别记录。

### V1.2 最终五项资产

1. Coordinate System Spec 与 Timebase Spec。
2. Vidovo Spatial Graph v0.1：身份、Revision、证据与不确定性。
3. Adaptive Viewport Engine。
4. Synthetic Fixtures + Real-world Gold Set 与评测规范。
5. 冷/热缓存分明的 10 分钟 Performance Baseline。

## 11. 停止条件

- 数学投影未通过：停止检测、Graph 和 Planning。
- 检测映射未达到分辨率对应阈值：不得用数学 `1e-6` 结果替代真实检测质量。
- Graph 所有权侵入 UEP Core：停止持久化并恢复 Extension 边界。
- VLM 相对低成本透视无显著收益：保留确定性 Discovery，限制模型调用。
- Candidate Recall 低：补视觉基础覆盖，不用精选阈值掩盖漏检。
- 多机位不能缩短用户找镜头时间：减少自动生成，强化搜索、比较与手动控制。
- 长素材成本不可接受：降低采样/分辨率、限制范围；GPU 以实测决定。
- 宿主回读存在静默破坏：停止 apply，只保留只读冲突报告与单向 E1。
- 商业指标未达到预注册标准：按结果收缩产品，不事后修改验收线。

## 12. Task 1–11 本地执行补记（2026-12-06）

本补记只追加执行状态和证据，不改变第 2 节冻结架构，也不把外部 Gate 标为 Done。

- **AGENT-001A：本地 Done。** 专业 Follow Skill、参考实现和项目内安装器已验证；证据为 `.superpowers/sdd/task-1-report.md`。这不等于全局 AGENT-001 通过。
- **DISC-003A / DISC-003B：本地 Done。** 查询相关性、显式候选评价/nDCG 与 Shot Plan Review 已实现；证据为 `.superpowers/sdd/task-2-report.md`、`.superpowers/sdd/task-3-report.md`。真实 DISC-003 用户验收仍 Blocked。
- **修复前干净非 editable 基线（历史证据保留）：UEP 98 + Agent 89，共 187 项通过。** 该基线记录 Skill 包资源和 doctor 后端诊断修复后的结果，可合并摘要为 `docs/evidence/professional-discovery/validation-summary.json`；原始非 editable 日志 `artifacts/release-check/final/uep-tests.log`、`artifacts/release-check/final/agent360-tests.log`、`artifacts/release-check/final/resource-and-backend-validation.log` 和 editable 复核 `artifacts/release-check/editable-resource-validation.log` 仅作本地支持证据。
- **当前最终本地回归：UEP 98 + Agent 103，共 201 项通过。** 最终修复的 focused/full-suite、Python 3.12 editable/non-editable 安装及 Python 3.10/3.11 API 合同单测证据见 `docs/evidence/professional-discovery/final-fix-validation.json`；3.10/3.11 未实际执行，不作运行时通过声明。
- **真实短片性能已保留，但未外推。** 23.4 秒 DJI Discovery 实际交付，墙钟 32.64 秒、最大 RSS 1,068,597,248 字节；见 `artifacts/performance/short-dji-runtime-2/short-performance-receipt.json` 和同目录 `raw-timing.log`。PERF-001/PERF-002 仍需 10 分钟/1 小时授权实测。
- **USER-002 当前 BLOCKED、决策 NOT_MADE。** 九项指标定义及 Go/Hold/Stop 规则见 `docs/vidovo-v20-preregistered-validation.md`，数值门槛必须等 USER-001 baseline、商业约束和干系人签字；回执为 `artifacts/discovery/user-002/gate-decision.json`。DATA-001 保持 **NOT_RELEASED**，REL-002 保持 **Blocked**。

所有剩余外部依赖及其逐项回执集中记录在 `docs/vidovo-external-blockers.md` 的 Task 1–11 补记；本地测试、项目内 Skill、文件级宿主回读和短片性能均未替代外部验收。

## 13. 用户补充输入后的执行补记（2026-12-07）

本节更新第 12 节的部分状态。`AGENT-001` 的 Done 仅指全局 Skill/MCP 集成和 9/9 真实 trial；真实宿主、Gold/MOS、长素材、法务与商业 Gate 不因此改变。

- **AGENT-001：Done。** 全局 Skill + Vidovo MCP 的 Discovery、Shot Plan、只读冲突回读真实 Codex trial 各 3 次，合计 9/9；证据索引为 `docs/evidence/professional-discovery/README.md`。NLE-001 不受文件级结果影响，仍 Blocked。
- **真实 VLM：PARTIAL。** OpenAI 视觉 smoke 与 stop/request_more 已通过；直接 abstain、语义 Gold 评价和货币成本未完成。Aries 模型能力与限制已实测并保留。
- **FFmpeg 技术问题：已解决。** 可控 9.0.3 LGPL 构建、VideoToolbox、OpenOSV 帧序列 RAW 编码和派生媒体哈希均有真实结果；正式法务/发布决定仍属于 REL-001/REL-002。
- **当前回归：UEP 124 + Agent 127 = 251 项通过。** 旧 Recipe、Provider 上传状态和 FFmpeg 缓存身份均有兼容性测试，见 `docs/evidence/professional-discovery/final-compatibility-validation.json`。
- **20 个工单：5 Done、15 未完成。** 详见 `docs/evidence/professional-discovery/work-order-status.json`。真实人工、长素材、宿主、货币成本、法务和商业验收未完成，不把本地评审通过当作外部发布批准。

## 14. v1.5.1 合并后的本地状态（2026-12-07）

本次把 v1.5.1 主链路收敛与 professional-discovery 分支合并为同一工程候选：

| 版本 Gate | 本地代码/证据 | 结论 |
|---|---|---|
| P0 默认主链路 | 完整 RAW、分段/恢复、意图、有限选择、Spatial Plan、UEP、审核版本、四层 QA、原子保护；DJI 585 帧与 INSV 611 帧真实完整素材分别 DELIVERED，Technical / Visual Parity / Perceptual PASS | 本地实现与真实短片端到端完成；10 分钟/1 小时、Editorial、宿主和用户价值仍外部阻塞 |
| AGENT-001 | 全局 Skill + MCP 的 Discovery、Shot Plan、Readback 各 3 次，真实 trial 9/9 | Done；失败历史保留 |
| ACTIVE-001 | Codex CLI 真实帧级 VLM smoke、stop/request_more、预算/授权/审计 | Partial；直接 abstain、真实 Gold、语义质量未完成 |
| EVAL-001/002/003 | 规范、L0–L3、nDCG、平局与参考区间已代码化 | Blocked；双人 Gold、真人 MOS/盲评未完成 |
| PERF-001/002 | 分段、checkpoint、取消、缓存身份与短片真实运行 | Blocked；10 分钟/1 小时未执行 |
| GPU-001 | 平台编码器与受控 FFmpeg | Blocked；GPU/原厂 Studio 对照未执行 |
| NLE-001 | 文件级 OTIO/XML 回读、重取景与冲突保护 | Blocked；真实 Premiere/Resolve 宿主未执行 |
| REL-001/002 | wheel、全新环境、诊断、受控 LGPL 构建 | Blocked；分发模式、法务、升级回滚和正式批准未完成 |
| USER-001/002、DATA-001 | 预注册协议与不可替代规则 | Blocked/Not released；真实参与者为 0 |

最终本地回归：**UEP 229 passed、Agent 306 passed**（开发工作区与全新非 editable wheel 环境均通过）；真实 DJI 585 帧、Insta360 X5 611 帧完整素材独立交付，四层 Gate 与 wheel 哈希见 `docs/release-v1.5.2.md`。

架构冻结边界不变；任何“本地测试通过”“真实 Codex trial 通过”或“文件级 NLE 回读通过”都不替代真实宿主、长素材、Gold/MOS、法务和商业 Gate。

## 15. v1.6.0–v1.7.0 本地状态（2026-12-09）

v1.6.0–v1.7.0 是工程候选增量，不改变 V1.2–V2.0 的 Gate 边界：

- `vidovo repair-shots`：从 checkpoint 修复失败 Shot，或强制重建指定已选 Shot；未变化且 hash 有效的 Shot 复用，修复不完整时保留上一版交付。
- `vidovo learn-camera`：从至少两个 DELIVERED + reviewed 的 Edit job 学习镜头动作；只统计人工选中且 `HUMAN_VERIFIED` 的方案；需要同一动作至少 2 票且严格领先。
- `vidovo camera-profiles` / `camera-profile` / `edit --camera-profile`：本地具名偏好画像，支持读取与显式删除；当前任务的显式动作优先。
- `vidovo job --recovery` / `--recover --action`：进程中断后的只读检查与显式恢复；恢复不声明质量或用户验收。
- `vidovo job --task-result` 与 MCP `get_job(task_result=True)`：只读 `ovo.task-result/1` 投影；`partial_result` 表示产物已生成、业务验收未记录。

契约与治理：

- `docs/vidovo-task-result-contract.md`
- `docs/vidovo-camera-profile-governance.md`
- `docs/vidovo-v17-known-issues.md`
- `docs/evidence/v1.7.0-validation.json`

本轮 editable 回归为 UEP 229 passed、Vidovo 356 passed；测试与安装回执见 `docs/evidence/v1.7.0-validation.json`。外部 Gate（EVAL-001/002/003、ACTIVE-001 剩余项、COST-001、PERF-001/002、GPU-001、NLE-001、REL-001/002、DISC-003、USER-001/002、DATA-001）状态不变；本地测试、短素材、文件级回读和画像能力都不替代这些 Gate。
