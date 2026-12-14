# Vidovo 下一阶段研发总计划 V2.1：在现有代码基线上做真实效果攻坚

基线：2026-12-13 · 产品版本 1.12.1 · HEAD `cad0df0`  
依据：`docs/vidovo-roadmap-and-backlog.md`、`docs/panoramic-highlight-engine.md`、当前工作区代码与测试、`artifacts/user-research/askovo-panorama-20261213` 的 123 条编码证据  
用途：把 V2.0 方案收敛成可执行的版本、Gate 和工单清单；本文不是功能验收或商业结论。

## 0. 这次修订的核心判断

V2.0 的架构和主线保留，但研发起点必须改：

1. **全景高光引擎已经有一套可运行代码。** `agent360.highlight` 已实现 taxonomy、contracts、understanding、evaluation、viewpoints、directing、editing、critic、metrics、review、integration 和 CLI；82 项 highlight 测试全部通过，`vidovo highlight` 已能 `discover / from-job / critique / rework / review / report / metrics / demo`。
2. **这套代码仍停在“合成/合同级通过”。** `vidovo highlight capabilities` 明确返回 `real_gold_set` 与 `editorial_acceptance` 均为未验证。它还不能证明真实素材上的高光、视角、运镜和成片质量。
3. **当前工作区还有 29 个已修改文件和一套未提交的 highlight 包。** 在把这些改动冻结成基线之前，新增工单不能假设代码已经稳定。
4. **现有 `spatial/planning.py`、`director.py`、`spatial/critic.py` 与新的 `highlight/` 存在职责重叠。** 必须先决定“哪个是主规划引擎、哪个是兼容层”，否则会出现两套 Shot Plan、两套评分、两套回执。

因此，V2.1 的第一优先级不是“再写一套 HL/VP/CAM”，而是：

**冻结代码基线 → 统一规划引擎 → 用真实素材验证 → 补产品交互、可靠性和交付。**

## 1. 基线核对（GOV-001 的预审计结果）

### 1.1 代码与工作区

| 项目 | 当前事实 | 对计划的影响 |
|---|---|---|
| 产品版本 | `__version__ = "1.12.1"`，`pyproject.toml` 1.12.1 | 版本号从 V1.13 接续 |
| HEAD | `cad0df0`（2026-12-13，README/showcase 提交） | 基线审计以该提交为参照 |
| 工作区 | 29 个修改文件；`??` 新增 `highlight/` 14 个模块、11 个 highlight 测试、`docs/panoramic-highlight-engine.md` | 先提交/隔离，再立项；不能把未提交代码当稳定依赖 |
| Highlight 测试 | 82 项通过 | 说明合同和合成路径可用；不等于真实效果 |
| Highlight 能力 | `MULTIMODAL_HEURISTIC / SEPARATE_EVENT_AND_SHOT_SCORES / SPHERICAL_TOP_K_WITH_FOV_IFOV / STATIC_FOLLOW_REVEAL_LEAD_ZOOM / SCENE_AWARE_DURATION_AND_DIVERSITY / OBJECTIVE_REWORK_ROUTING` | 六层主干已实现 |
| 未验证 Gate | `real_gold_set` 与 `editorial_acceptance` 均为未验证 | V1.13–V1.15 的核心工作是验证，不是重写 |
| 既有真实回执 | CapCut 9.9.0 最小工程 7/7；17 个样本、128 次转换、0 崩溃；16 个可分析、1 个加密阻断；4–5 个完整交付、11 个部分交付 | NLE 保持 P1，按损失矩阵继续，不重做 |
| 既有阻塞 | 10 分钟/1 小时素材、Premiere/Resolve 宿主、双人 Gold Set、GPU 对照、分发许可、真实用户 | 仍是外部 Gate，不能以代码完成替代 |

### 1.1.1 基线复现命令

```bash
git rev-parse --short HEAD                 # cad0df0
git status --porcelain                     # 29 个修改 + 未提交 highlight 包
.venv/bin/python -m pytest 360-agent/tests/test_highlight_*.py -q
# 82 passed
.venv/bin/vidovo highlight capabilities
# real_gold_set / editorial_acceptance 均为未验证
.venv/bin/vidovo highlight demo --output /tmp/demo.json
.venv/bin/vidovo highlight report /tmp/demo.json --output /tmp/review.html
```

这些命令只证明合同、合成路径和 CLI 可用，不证明真实素材效果。

### 1.2 已有高光引擎的模块与工单对应

| 模块 | 已实现内容 | 对应 V2.0 工单 | 当前状态 |
|---|---|---|---|
| `highlight/taxonomy.py` | 七类高光、八类场景、五阶段、角度/景别/运镜枚举 | HL-001–005 | 代码完成，真实标签未校准 |
| `highlight/contracts.py` | Event/Highlight/Shot/Segment/Critic 等 Pydantic 合同 | HL-002、GOV-003 | 代码完成，需与 UEP/Job 合同对齐 |
| `highlight/understanding.py` | 多模态候选窗口、球面主体运动、阶段切分、多标签 | HL-101–106 | 启发式，真实素材未验证 |
| `highlight/evaluation.py` | Event Value 与 Shot Quality 分开评分 | HL-003–106 | 代码完成，权重未校准 |
| `highlight/viewpoints.py` | 球面粗到细搜索、角度分类、FOV/IFOV、接缝/极区、Top-K | VP-201–206 | 代码完成，真实视角未盲评 |
| `highlight/directing.py` | Static/Follow/Reveal/Lead/Zoom、阶段状态机、四元数轨迹、运动约束 | CAM-301–308 | 代码完成，真实运镜未盲评 |
| `highlight/editing.py` | 场景化时长、四阶段结构、去重、多样性、目标预算 | EDIT-401–404 | 代码完成，真实成片未验证 |
| `highlight/critic.py` | 主体/构图/运镜/采样/完整性审核、局部返工路由 | CRITIC-405–408 | 代码完成，真实 MOS 未校准 |
| `highlight/metrics.py` | Recall@K、Precision@K、tIoU、Peak、Shot Quality | EVAL-105 | 代码完成，真实 ReferenceSet 缺失 |
| `highlight/review.py` | 静态 Review HTML + JSON sidecar | UX-602/603/605 | 有只读报告，交互和写回未完成 |
| `highlight/integration.py` | 从完成 job 的 candidate_pool + spatial_graph 生成 highlight 文档 | AGENT-701/INT-001 | 已有 `from-job`，但未进入 `vidovo edit` 主链路 |
| `highlight/cli.py` | discover/from-job/critique/rework/review/report/metrics/demo/capabilities | AGENT-702 | CLI 可用；MCP/Skill 业务命令未完成 |

### 1.3 现有哪些工单已经完成、哪些不能重复建设

| 工单 | 当前状态 | V2.1 处理 |
|---|---|---|
| BASE-001、TIME-001、COORD-001、GEO-001A/B、GRAPH-001/002/003、VIEW-001、DISC-001、RENDER-001、QA-001、PROOF-001、PLAN-001、ENGINE-001、PLAN-002、DISC-002、CRITIC-001、ROUND-002、AGENT-001 | Done（按旧路线图） | 保留，做回归；不重新立项 |
| EVAL-001/002/003、PERF-001/002、GPU-001、NLE-001、ACTIVE-001、COST-001、REL-001 | Blocked/Partial | 保留 ID，继续补真实证据；不新建同义工单 |
| SIG-001/002/003、PERCEPT-001、ACTIVE-002 | Done | 作为 Highlight 引擎的上游；只补集成与真实数据 |
| `highlight` 六层模块 | Code done + 82 tests | 不重写；新增“真实校准、集成、UX、回执”工单 |
| UX-601–605、MEDIA-001–004、REN-501–505、NLE-801–806 | 未实现或部分 | 按 V2.1 新建/补齐 |

### 1.4 必须先解决的架构问题：两套规划引擎

当前同时存在：

- `agent360/spatial/planning.py` + `planning_candidates.py` + `director.py`：旧 Shot Plan v2、候选池、Sequence Director。
- `agent360/highlight/`：新六层高光引擎，包含 viewpoints、directing、editing、critic。

两者都输出 Shot/Plan/评分，如果同时进入 `vidovo edit`，会出现：

- 同一事件两套 shot_id、两套质量分、两套 review 状态；
- 渲染层不知道听谁的；
- 评测指标不可比；
- 用户修改无法回写。

**GOV-004 必须在 V1.13 解决**：明确 `highlight` 是主规划引擎，`spatial/planning` 保留为底层几何/ShotPlan v2 兼容层；或者反过来。无论选哪种，只能有一个权威输出进入 render/UEP。这个决定不做，后面的工单会互相打架。

## 2. 对 V2.0 计划的 10 处修正

### 2.1 不要把已实现的 HL/VP/CAM/EDIT/CRITIC 当成新工单

V2.0 把 HL-001–106、VP-201–206、CAM-301–308、EDIT-401–404、CRITIC-405–408 列为待开发。代码已经存在，82 项测试通过。继续按“新建”立项会重复劳动，也会让团队误以为能力从零开始。

**修正**：这些工单保留 ID，但状态改为 `CODE_DONE`；V1.13–V1.15 只做真实数据校准、集成、UX 和验收。新增的 `HL-107`、`VP-207`、`CAM-309`、`CRITIC-409` 专门负责真实校准。

### 2.2 第一波工单应换成“验证 + 集成”，不是“重写算法”

V2.0 的首批 18 张工单里，HL-001–005 已经实现。首批应改为：

- 冻结 highlight 基线（GOV-001/004）
- 真实 Gold Set（EVAL-001/103）
- 任务级指标（EVAL-108）
- 真实校准（HL-107、VP-207、CAM-309）
- 长素材（MEDIA-001/002、PERF-001）
- 基础 UX（UX-601/606/607）
- 集成（INT-001/002）

### 2.3 基础编辑可靠性必须进 P0

数据里用户先被关键帧重置、导出只跟到前 25 分钟、崩溃丢关键帧、没有网格线、不能撤回、保存状态不清挡住。V2.0 把这些放在 UX-601–605 的 P1，偏低。

**修正**：新增 `UX-606` 编辑可靠性、`UX-607` 审阅反馈、`PERF-003` 资源保护/时间预估、`PERF-004` 取消/恢复/阶段回执，全部 P0。没有这些，Spatial Director 的结果无法稳定交付。

### 2.4 增加 Discovery-only 和 Reframe-only 两条产品路径

数据里专业用户的真实路径是“重取景片段 → NLE”，事件记录者只想“找片段 → 导出”，不是每个人都接受完整自动成片。

**修正**：新增 `UX-608 Discovery-only`、`UX-609 Reframe-only`，并把 `INT-002` 定义为“选中 highlight → 只渲染选中镜头 → 片段/工程交付”。全自动成片仍是 P1，不是唯一入口。

### 2.5 增加 AI 信任与反馈闭环

V2.0 有 UX-604 用户修正，但没有把“拒绝理由影响排序、局部重跑、约束输入”写成独立能力。数据里用户拒绝黑箱 AI Director、AI 重取景、换音乐不同步。

**修正**：新增 `AGENT-704`：拒绝理由进入排序、候选解释、局部重跑、时长/风格/主体/画幅约束、执行前展示计划、不自动发布。

### 2.6 增加入口矩阵与可见失败回执

数据里 INSV 未拼接被静默跳过、X5 半球黑、20GB 传输 30 分钟、GoPro/DJI 格式差异。V2.0 的 MEDIA-001–004 只讲长素材处理，没有格式矩阵和失败回执。

**修正**：新增 `MEDIA-005` 格式矩阵与失败回执、`MEDIA-006` GoPro MAX/.360/Linux、`MEDIA-007` 卡直读/不下载编辑。

### 2.7 增加交付 QC 与各阶段回执

V2.0 的 REN-505 只讲 MP4 导出，没有色彩空间、立体声/空间音频、VR 元数据、平台预设。数据里用户遇到没有色彩空间选项、立体声只有一边、16K 黑帧、元数据丢失。

**修正**：新增 `REN-506` 交付 QC、`REN-507` 各阶段失败/转换回执。回执不只用于 NLE，也用于导入、拼接、渲染、导出。

### 2.8 增加任务级指标

V2.0 有 MOS 和 Recall/Precision，但缺少用户真正关心的“多久拿到可用成片”。

**修正**：新增 `EVAL-108`：Time to First Candidate、Time to Accepted Output、Human Edit Distance、重渲次数、失败/恢复次数。EVAL-106 的 MOS 保留，但不能替代任务指标。

### 2.9 增加事件记录与中文桌面/AMD 样本

V2.0 选运动/旅行两场景，数据里球赛、舞蹈、家庭活动是独立高价值场景；Bilibili 评论集中出现 AMD 无跟踪、PC 端功能不如手机、8K60 预览模糊、不能撤回。

**修正**：新增 `HL-108` 事件记录分类、`EVAL-109` 中文桌面/AMD 样本；场景扩为运动、旅行、事件记录三类，专业 NLE 作为横向层。

### 2.10 叙事 P1、NLE 分层，不要用“电影感”压过高光

数据里找片 134 条、重取景 87 条、NLE 39 条；用户主任务是高光/事件切片，不是每条都做电影感作品。V2.0 的 EDIT-404 把三种风格并列，容易把“电影感”做成近期承诺。

**修正**：EDIT-405 明确“高光集锦/事件记录”为 P1，“电影感”为 P2 风格选项；NLE 分大众 MP4（P1）和专业工程交接（P1，专业用户），不是 P2 全量后置。

## 3. 版本规划与 Gate

版本号沿用产品版本 V1.13–V1.17；旧路线图的 V1.2–V1.5 工单 ID 保留，归入新阶段。版本之间允许并行，但 Gate 不能跳过。

| 版本 | 主题 | 核心目标 | 主要工单 | Gate |
|---|---|---|---|---|
| V1.13 | Evaluation & Baseline | 冻结代码基线，建立真实 Gold Set、任务指标、10 分钟/1 小时基线 | GOV-001–005、EVAL-001、EVAL-102–109、MEDIA-001/002/005、PERF-001/003、UX-601 | G0：真实素材可复现、Gold Set 可审计、基线可重复 |
| V1.14 | Discovery Validation | 用真实素材验证高光发现、事件边界、候选排序、审阅和拒绝反馈 | HL-107/108、EVAL-105/106、UX-602/603/607/608、INT-001/002、AGENT-704 | G1：高价值事件 Recall/Precision/边界达标；用户能独立完成 Discovery |
| V1.15 | Spatial Director Validation | 验证最佳视角、FOV/IFOV、五类运镜、运动约束、Critic | VP-207、CAM-309、CRITIC-409、REN-501–503、UX-604、INT-003 | G2：视角/运镜 MOS 达标；关键动作主体可见；静态镜头不被强制运动 |
| V1.16 | Story, UX & Trust | 高光集锦/事件记录、镜头时长、去重、人工修正、Agent 回执 | EDIT-405/406、CRITIC-408、UX-605/609、AGENT-701–703、REN-504 | G3：成片 MOS、叙事连贯、修改可局部重跑 |
| V1.17 | Production Reliability & Delivery | 长素材、资源保护、渲染质量、专业交付、平台 QC | PERF-002/004、GPU-001、REN-505–507、NLE-801–806、UX-606/610 | G4：1 小时任务完成/恢复；宿主矩阵；交付回执 |

### 3.1 Gate 的证据要求

| Gate | 必须提供 | 不能通过的情况 |
|---|---|---|
| G0 | 真实双品牌素材、56 个 Pilot 案例、140 个 V1 案例规划、双人标注、10 分钟性能报告、1 小时可行性 | 只有合成视频；没有真实事件标注；结果不可复现 |
| G1 | 真实 Gold Set 上的 Recall@K、Precision@K、tIoU、Peak 误差、重复率；5 名用户完成 Discovery | 只报候选数量；没有边界/重复指标；用户仍需回原片找 |
| G2 | 多视角盲评、运镜 MOS、主体可见率、角速度/加速度/jerk、S0/S1 缺陷 | 只看轨迹平滑；静态镜头被强制运动；主体出画 |
| G3 | 成片 MOS、叙事连贯、事件覆盖、重复率、Human Edit Distance | 只报单镜头 MOS；成片节奏/重复问题未解 |
| G4 | 1 小时任务完成/取消/恢复、GPU 降级、NLE 宿主矩阵、平台 QC、Proof Bundle | 以文件解析成功代替宿主；以渲染成功代替用户接受 |

## 4. 工单总表

本计划共 **135 个唯一工单 ID**：42 个来自旧路线图（保留/归并），93 个为 V2.1 新增/补齐 ID。V2.0 的 66 张工单保留，其中约 30 张已有代码或与旧路线图重合，状态改为 `CODE_DONE`/`VERIFY`；本次实际新增 27 张缺口工单，其余为验证、集成、重命名和验收补齐。完整逐项索引见附录 D。

### 4.1 状态说明

| 状态 | 含义 |
|---|---|
| `DONE` | 代码、测试、真实/宿主证据齐全，按旧路线图已验收 |
| `CODE_DONE` | 代码和合成/合同测试通过，真实 Gold Set 或宿主 Gate 未过 |
| `PARTIAL` | 部分实现或部分证据 |
| `BLOCKED` | 外部依赖未满足 |
| `PLANNED` | 未开始 |
| `VERIFY` | 已有代码，需要在集成后重新验证 |

### 4.2 WP0 项目治理与架构基线

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| GOV-001 | P0 | PARTIAL | 版本与代码基线冻结 | HEAD、Commit、未提交变更、模块、测试、已知问题；形成基线报告 | 无 |
| GOV-002 | P0 | CODE_DONE | 需求追溯矩阵 | 用户痛点→能力→模块→工单→指标双向映射 | GOV-001 |
| GOV-003 | P0 | PARTIAL | 核心数据合同 | Event/Highlight/Shot/Plan/Critic/Review 统一 Schema；`media_time_ns`；四元数；正反例测试 | GOV-001 |
| GOV-004 | P0 | PARTIAL | 规划引擎归一 | 明确 `highlight` 与 `spatial/planning` 的主从关系；只保留一个权威 ShotPlan 输出 | GOV-001、GOV-003 |
| GOV-005 | P1 | PLANNED | 工单与证据登记册 | 每张工单有需求 ID、状态、证据路径；禁止重复立项；解决旧路线图与新评测 ID 冲突（新评测使用 EVAL-102–109） | GOV-002 |

### 4.3 WP1 真实素材与评测

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| EVAL-001 | P0 | BLOCKED | 真实全景 Gold Set | 56 Pilot + 140 V1 案例；双品牌；原始文件校验；事件级标注 | GOV-003 |
| EVAL-102 | P0 | PARTIAL | 场景分类与覆盖矩阵 | D-S01–D-S06；正/负/边界/难例；合成与真实分开 | EVAL-001 |
| EVAL-103 | P0 | BLOCKED | 双人标注与仲裁 | 独立标注、分歧、第三方仲裁、一致性报告 | EVAL-001 |
| EVAL-104 | P0 | PLANNED | 镜头与运镜参考集 | 每事件多个合格视角、优秀/不合格运镜、参考时长 | EVAL-001 |
| EVAL-105 | P0 | PARTIAL | 六层自动评测 | L1–L6 指标、按场景/设备/版本统计、失败归因 | EVAL-102/104 |
| EVAL-106 | P0 | PLANNED | MOS 盲评 | 1–5 分、隐藏来源、人工/竞品对照、评审一致性 | EVAL-104 |
| EVAL-107 | P1 | PLANNED | Benchmark 回归与版本 | 数据集/模型/结果版本化；可重放；防污染 | EVAL-105 |
| EVAL-108 | P0 | PLANNED | 任务级指标 | Time to First Candidate、Time to Accepted Output、Human Edit Distance、重渲/恢复次数 | UX-601/602、PERF-001 |
| EVAL-109 | P1 | PLANNED | 中文桌面/AMD 样本 | Windows/AMD/Linux 真实回执；8K60 预览；PC vs 手机功能差 | MEDIA-005/006 |

### 4.4 WP2 入口、媒体与长素材

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| MEDIA-001 | P0 | PARTIAL | 长素材分段解码 | 10 分钟/1 小时完成；分段无重复/遗漏；内存不随时长线性增长 | PERF-001 |
| MEDIA-002 | P0 | PLANNED | 渐进式预览与代理 | 导入后 1 分钟内可浏览；代理时间码一致；不阻塞最终渲染 | MEDIA-001 |
| MEDIA-003 | P0 | PARTIAL | 多阶段增量缓存 | 原始/解码/IMU/视觉/Graph/Plan/Render 缓存；失效规则；命中率可测 | MEDIA-001 |
| MEDIA-004 | P0 | PARTIAL | 中断、恢复、失败补偿 | 复用 JobStore/WAL/Lease；阶段级回执；不重复交付 | MEDIA-001 |
| MEDIA-005 | P0 | CODE_DONE | 格式矩阵与失败回执 | INSV/OSV/.360/MP4；每个机型 PASS/BLOCKED；未拼接/损坏可见原因 | GOV-003 |
| MEDIA-006 | P1 | PLANNED | GoPro MAX/.360/Linux | 至少一段真实 GoPro 素材；Linux/AMD 路径有回执或明确 BLOCKED | MEDIA-005 |
| MEDIA-007 | P1 | PLANNED | 卡直读/不下载编辑 | 20GB 素材传输时间可测；失败可续；代理/原片映射正确 | MEDIA-002 |

### 4.5 WP3 理解与 Discovery

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| HL-001–005 | P0 | CODE_DONE | 分类、合同、标注、边界、评分规范 | 代码/合成测试通过；真实标签待 EVAL-103 | GOV-003 |
| HL-101–106 | P0 | CODE_DONE | 多模态候选、球面检测、跨接缝跟踪、阶段、边界、Event Value | 82 项 highlight 测试通过；真实 Gold Set 未校准 | HL-001–005 |
| HL-107 | P0 | PARTIAL | Event Value 真实权重校准 | 在真实 Gold Set 上校准权重；报告 S/A 召回、Precision、边界 | EVAL-001/103 |
| HL-108 | P1 | PARTIAL | 事件记录分类 | 球赛/舞蹈/家庭/活动子类；正反例；场景 Profile | HL-001、EVAL-102 |
| SIG-001/002/003 | P0 | DONE | 音频/IMU/并集召回 | 保留旧回执；作为 HL 上游 | — |
| PERCEPT-001 | P0 | DONE | 主体检测/跨视角/跨接缝 | 保留；补真实素材回归 | — |
| DISC-001/002/003 | P0 | DONE/DONE/BLOCKED | 候选池、审阅、专业 Discovery 评测 | DISC-003 需 5 名真实用户和计时 | EVAL-108 |

### 4.6 WP4 视角规划

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| VP-201–206 | P0 | CODE_DONE | 多机位、运动方向、动作可读性、FOV/IFOV、接缝/遮挡、排序 | 代码/合成测试通过；真实视角未盲评 | HL-101–106 |
| VP-207 | P0 | PARTIAL | 真实视角校准与用户可见提示 | 真实 Gold Set 上构图/可见性 MOS；界面显示有效分辨率/接缝/遮挡警告 | EVAL-104、VP-201–206 |
| VIEW-001 | P0 | DONE | 按方向/FOV 生成证据 | 保留 | — |

### 4.7 WP5 运镜

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| CAM-301–308 | P0 | CODE_DONE | Static/Follow/Reveal/Lead/Zoom、阶段状态机、四元数轨迹、约束 | 代码/合成测试通过；真实运镜未盲评 | VP-201–206 |
| CAM-309 | P0 | PARTIAL | 真实运镜校准与“少动”指标 | 真实 Gold Set 上运镜 MOS；不必要运镜比例；静态镜头不被强制运动 | EVAL-104、CAM-301–308 |
| ENGINE-001 | P0 | DONE | Primitive/Intent/Template/Trajectory | 保留；与 highlight 轨迹层对齐 | GOV-004 |

### 4.8 WP6 剪辑与叙事

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| EDIT-401–404 | P1 | CODE_DONE | Handle、场景时长、去重、30/60s 编排 | 代码/合成测试通过；真实成片未验证 | HL/VP/CAM |
| EDIT-405 | P1 | PARTIAL | 高光集锦/事件记录/电影感分层 | 前两者 P1；电影感 P2；三种输出有明确验收 | EVAL-104/106 |
| EDIT-406 | P1 | PARTIAL | 换音乐/角度重同步与元数据保留 | 换音乐不丢镜头/角度元数据；可重新对齐 | EDIT-401–404、AGENT-704 |
| CRITIC-405–408 | P0/P1 | CODE_DONE | 构图、运镜、完整性、序列评价 | 代码/合成测试通过；真实 MOS 未校准 | EVAL-104 |
| CRITIC-409 | P1 | PARTIAL | Critic 真实 MOS 校准 | 与盲评一致性、失败归因、S0/S1 检出率 | EVAL-106、CRITIC-405–408 |

### 4.9 WP7 渲染与画质

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| REN-501 | P0 | PARTIAL | 投影/视角一致性 | 几何/坐标/接缝测试；与参考实现误差 | GEO-001A/B、VP |
| REN-502 | P0 | PARTIAL | 稳定化与重构图协同 | 不抖动、不跳地平线、不破坏预期运镜 | CAM-301–308 |
| REN-503 | P0 | PARTIAL | 渲染质量检查器 | 黑帧/丢帧/撕裂/模糊/接缝/音画同步；S0–S3；阻断交付 | QA-001、RENDER-001 |
| REN-504 | P1 | PARTIAL | 增量/局部重渲染 | 改一个镜头不全片重渲；局部=全量对应片段 | REN-501–503 |
| REN-505 | P0 | PARTIAL | 成片导出与交付检查 | MP4/横竖屏/帧数/音频/Proof Bundle | REN-503 |
| REN-506 | P1 | PARTIAL | 交付 QC | 色彩空间、立体声/空间音频、VR 元数据、平台预设 | REN-505、F 证据 |
| REN-507 | P0 | PARTIAL | 各阶段失败/转换回执 | 导入/拼接/分析/渲染/导出逐项保留/烘焙/降级/失败 | MEDIA-005、NLE-805 |

### 4.10 WP8 性能与运行时

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| PERF-001 | P0 | BLOCKED | 10 分钟性能基线 | 各阶段耗时、内存、GPU、磁盘 | MEDIA-001/002 |
| PERF-002 | P0 | BLOCKED | 1 小时性能与恢复 | 完成、取消、恢复、Stage Trace、资源 | PERF-001 |
| PERF-003 | P0 | PARTIAL | 资源保护与时间/成本预估 | 开始前 ETA/磁盘/成本；不足提前停止；不丢进度 | PERF-001 |
| PERF-004 | P0 | PARTIAL | 取消/恢复/阶段回执 UX | 用户可见阶段、原因、恢复入口；不重复交付 | MEDIA-004、PERF-002 |
| GPU-001 | P1 | BLOCKED | GPU 加速与画质 | CPU/GPU/Studio 对照；降级；画质不降 | REN-501–503 |

### 4.11 WP9 产品交互与产品路径

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| UX-601 | P0 | PLANNED | 导入与任务状态 | 可用/处理中/失败/恢复；预计剩余时间 | MEDIA-005、PERF-003 |
| UX-602 | P0 | PLANNED | Discovery 候选界面 | 时间轴、卡片、筛选、高光等级、主体、预览、收藏/排除 | HL-107 |
| UX-603 | P0 | PLANNED | 多视角对比 | 同时间同步、主体位置、景别/FOV、推荐理由、人工选定 | VP-207 |
| UX-604 | P1 | PLANNED | 用户修正与局部重算 | 改边界/方向/FOV/主体/排除；局部重跑；撤销 | UX-602/603、INT-003 |
| UX-605 | P1 | PLANNED | Review 与成片审核 | 播放、缺陷定位、对应 Shot、局部重生成、接受/拒绝 | CRITIC-409、REN-503 |
| UX-606 | P0 | PARTIAL | 基础编辑可靠性 | 网格/安全区、撤销/重做、自动保存、崩溃恢复、起止点一致 | REN-503、Job Runtime |
| UX-607 | P0 | PARTIAL | 审阅反馈与跳转 | 接受/拒绝理由、跳原片时间码/朝向、批量操作、状态保存 | UX-602、INT-003 |
| UX-608 | P0 | PARTIAL | Discovery-only 模式 | 只出候选+片段导出，不强制完整成片 | UX-602/607、INT-002 |
| UX-609 | P0 | PARTIAL | Reframe-only 模式 | 只重取景+片段/工程导出，进 NLE | UX-606、NLE-804 |
| UX-610 | P1 | PLANNED | 移动/桌面/AMD 对齐 | PC 功能不弱于手机；AMD/8K60 有明确提示或降级 | EVAL-109、MEDIA-006 |

### 4.12 WP10 Agent、集成与 NLE

| ID | 优先级 | 状态 | 工单 | 交付/验收 | 依赖 |
|---|---|---|---|---|---|
| AGENT-701 | P0 | PARTIAL | C-01 接入真实 JobService | 四合同贯通；状态/取消/恢复；不以静态合同自检代替 | Job Runtime |
| AGENT-702 | P1 | PARTIAL | 业务级 CLI/MCP/Skill | discover/review/plan/direct/edit/render/review_output；同合同 | AGENT-701 |
| AGENT-703 | P1 | PLANNED | 偏好、确认、回执 | 长期偏好 vs 单次要求；人工确认记录；不可逆操作拦截 | AGENT-702 |
| AGENT-704 | P1 | PARTIAL | AI 信任与反馈 | 拒绝理由进排序、候选解释、局部重跑、约束、执行前确认、不自动发布 | UX-607、HL-107 |
| INT-001 | P0 | CODE_DONE | 规划引擎集成 | `vidovo edit` 可选用 `highlight` 计划；只有一个权威 Plan 进入渲染 | GOV-004 |
| INT-002 | P0 | CODE_DONE | 选中 highlight → 渲染/UEP | 只渲染选中镜头；shot id/时间码/参数一致 | INT-001、REN-505 |
| INT-003 | P1 | PARTIAL | Review 状态 → Job/Render | 接受/拒绝/修改写回；局部重跑；回执 | UX-607、REN-504 |
| INT-004 | P1 | PARTIAL | Highlight 指标 → Proof Bundle | Recall/Precision/tIoU/MOS 进入评测与交付回执 | EVAL-105/108 |
| NLE-801 | P1 | PARTIAL | 转换损失矩阵 | Parse/Import/Open/Edit/Save/Reopen/Export；Exact/Approx/Baked/Unsupported | NLE-001 |
| NLE-802 | P2 | PLANNED | 复杂 Round-trip | 多轨/转场/变速/关键帧/嵌套/音画分离/空间元数据 | NLE-801 |
| NLE-803 | P1 | BLOCKED | Premiere/Resolve 宿主 | 打开/编辑/保存/重开/回读；真实回执 | NLE-001 |
| NLE-804 | P1 | PLANNED | 参数回读与选择性重渲 | 入出点/顺序/重取景变更可回读；只重渲变更镜头 | NLE-803、REN-504 |
| NLE-805 | P1 | PARTIAL | Translation Receipt | 逐项保留/烘焙/降级/丢失；不静默 | NLE-801、REN-507 |
| NLE-806 | P1 | PLANNED | 音频/色彩元数据映射 | 立体声/双 mono/空间音频；色彩空间；回读一致 | NLE-805、REN-506 |

## 5. 依赖与首批工单

### 5.1 关键依赖

```text
GOV-001 → GOV-003 → GOV-004
GOV-001 → EVAL-001 → EVAL-103 → HL-107 → VP-207 → CAM-309 → CRITIC-409
GOV-004 → INT-001 → INT-002 → UX-608/609
MEDIA-001/002 → PERF-001 → PERF-002 → PERF-003/004
UX-606/607 → AGENT-704 → EDIT-405/406
NLE-801 → NLE-803 → NLE-804/805/806
EVAL-108 ← UX-601/602 + PERF-001
```

### 5.2 首批 20 张工单（修正 V2.0 的 18 张）

| # | 工单 | 优先级 | 目的 | 为什么现在做 |
|---|---|---|---|---|
| 1 | GOV-001 | P0 | 冻结真实代码基线 | 工作区有 25 个修改 + 未提交 highlight 包 |
| 2 | GOV-004 | P0 | 归一规划引擎 | 两套 ShotPlan 会互相打架 |
| 3 | GOV-003 | P0 | 统一数据合同 | Event/Highlight/Shot/Plan/Review 必须先定 |
| 4 | EVAL-001 | P0 | 真实 Gold Set | 没有它，HL/VP/CAM 只能调 Demo |
| 5 | EVAL-103 | P0 | 双人标注 | 真实效果不能由算法团队自评 |
| 6 | EVAL-108 | P0 | 任务级指标 | 用户关心“多久拿到可用成片” |
| 7 | HL-107 | P0 | Event Value 真实校准 | 代码已有，缺真实权重 |
| 8 | VP-207 | P0 | 真实视角校准 | 代码已有，缺真实构图/可见性 |
| 9 | CAM-309 | P0 | 真实运镜校准 | 代码已有，缺真实 MOS/少动指标 |
| 10 | MEDIA-001 | P0 | 长素材分段 | 1 小时素材是硬门槛 |
| 11 | MEDIA-002 | P0 | 渐进预览/代理 | 用户不能等全部分析完 |
| 12 | MEDIA-005 | P0 | 格式矩阵/失败回执 | 入口静默失败最伤信任 |
| 13 | PERF-001 | P0 | 10 分钟基线 | 先测量再设 SLA |
| 14 | PERF-003 | P0 | 资源保护/ETA | 20 小时渲染是惊讶，不是可接受 |
| 15 | UX-601 | P0 | 导入/任务状态 | 用户要知道系统在做什么 |
| 16 | UX-606 | P0 | 编辑可靠性 | 关键帧/撤销/保存/恢复是采用门槛 |
| 17 | UX-607 | P0 | 审阅反馈/跳转 | 候选没有审阅就无法被信任 |
| 18 | INT-001 | P0 | highlight 进 edit 主链路 | 代码存在但未成为主路径 |
| 19 | INT-002 | P0 | 选中才渲染 | 只渲选中镜头是时间价值的一半 |
| 20 | AGENT-704 | P1 | AI 信任反馈 | 拒绝理由/局部重跑决定 AI 是否被用 |

其余算法工单可以并行预研，但没有真实 Gold Set 和 Gate 证据，不得标记 `DONE`。

## 6. 统一完成标准与指标

### 6.1 每张工单必须回答

| 字段 | 要求 |
|---|---|
| User Problem | 哪个场景、哪个用户、哪种后果 |
| Objective | 可观察的结果，不是“新增模块” |
| Scope / Non-goals | 做什么、不做什么 |
| Input / Output Contract | Schema、时间基准、状态 |
| Dependencies | 前置工单和数据 |
| Acceptance | 可量化、可复现 |
| Tests | 正常、异常、边界、回归 |
| Evidence | 日志、报告、真实素材、截图、宿主回执 |
| Risk / Fallback | 失败时如何降级 |
| Status | Planned / In Progress / Blocked / Done |

### 6.2 质量等级

- S0：阻断交付。关键事件丢失、错误素材、不可播放、静默丢数据。
- S1：严重缺陷。关键动作被切断、主体长时间出画、导出停在中途。
- S2：明显体验缺陷。构图差、运镜不自然、无意义运动。
- S3：轻微优化。

规则：S0 必须为零；S1 在关键高光镜头不得残留；S2 受控并记录；S3 进入后续队列。

### 6.3 指标影响矩阵

| 模块 | 局部指标 | 必须关注的下游指标 |
|---|---|---|
| Discovery | Recall@K、Precision@K、tIoU | 成片高光质量、回原片次数 |
| Viewpoint | 构图、可见性、采样比 | 镜头 MOS |
| Camera | 角速度/加速度/jerk、主体可见 | 运镜 MOS、成片 MOS、眩晕风险 |
| Editor | 时长、重复率、覆盖 | 叙事 MOS、Human Edit Distance |
| Render | 画质、耗时、失败率 | Time to Accepted Output |
| Agent | 任务成功率 | 人工修改时间、放弃率 |

### 6.4 版本目标（Pilot 后校准再冻结）

| 指标 | V1 目标 |
|---|---|
| S/A 事件 Recall@K | ≥90% |
| 入选候选 Precision@K | ≥80% |
| 事件边界 tIoU | ≥0.70 |
| Follow 关键动作可见率 | ≥95% |
| 视角/运镜 MOS | ≥4.0 |
| 成片 MOS | ≥4.0 |
| 关键事件完整率 | ≥95% |
| S0 缺陷 | 0 |
| Time to First Candidate | 按场景设基线，先测量后冻结 |
| Time to Accepted Output | 按场景设基线，先测量后冻结 |
| Human Edit Distance | 持续下降 |

## 7. 研发管理约束

1. **不允许各模块只优化自己的分数。** Discovery 增加候选提高 Recall，可能拖垮成片；Director 增加运动提高“运镜感”，可能增加眩晕；Editor 增加镜头提高覆盖，可能破坏节奏。每张工单必须写下游指标。
2. **所有自动化结果允许人工纠正。** AI 做大部分发现和决策，用户快速识别错误、只改关键决策、局部重生成；用户修改进入偏好和评测数据。
3. **每轮使用固定 Regression Set。** 当前版本、上一个稳定版本、人工参考、必要竞品参考；对比高光、视角、运镜、成片 MOS、修改时间、渲染耗时。局部指标提升但成片变差，不得合并。
4. **不以测试数量代替产品效果。** 82 项 highlight 测试通过只说明合同和合成路径；真实 Gold Set、1 小时素材、宿主、用户任务未过，保持未验证。
5. **不重复建设。** 每张新工单先查 `docs/vidovo-roadmap-and-backlog.md`、`docs/panoramic-highlight-engine.md` 和 `highlight/` 模块；已有能力只做缺口验证。

## 8. 不做清单

- 不重新发明 UEP 时间线、Spatial Graph、Job Runtime。
- 不把 `highlight` 和 `spatial/planning` 同时作为权威规划输出。
- 不把 LLM 当逐帧 yaw/pitch/FOV 控制器。
- 不用合成视频代替真实 Gold Set。
- 不把 CapCut 最小工程 7/7 当成复杂工程无损兼容。
- 不把“渲染成功”当成“用户接受”。
- 不把电影感/全自动成片作为近期主承诺。
- 不新增大量 MCP 原子工具；只加业务级命令。
- 不用测试数量、模块数量、接口数量作为阶段完成标准。

## 9. 证据边界

本计划基于当前 HEAD `cad0df0`、产品版本 1.12.1、工作区 29 个修改文件、未提交 `highlight/` 包、82 项 highlight 测试通过，以及 123 条公开需求证据。Highlight 引擎的真实 Gold Set、10 分钟/1 小时素材、Premiere/Resolve 宿主、GPU 对照、双人 MOS、真实用户任务仍未完成；相关能力保持“未验证”或 `BLOCKED`。

计划中的工单是研发假设，不是已验收功能、商业承诺或用户接受证明。每个 Gate 必须用真实素材、真实宿主或真实用户任务回执关闭。

## 10. V2.1 代码进度（2026-12-13）

工作区：`临时工作区/vidovo-full-dev-20261213`（从 `cad0df0` 建立，已复制主工作区未提交的 highlight 包与 29 个修改文件）。

### 已完成/部分完成的代码切片

| 工单 | 状态 | 代码/证据 | 验证 |
|---|---|---|---|
| GOV-001 | PARTIAL | `docs/evidence/v2.1/gov-001-baseline.json`：HEAD、版本、29 个修改、14 个 highlight 模块、82 项测试、真实 Gate 未验证 | 手工核对 + 测试 |
| GOV-004 | PARTIAL | `docs/evidence/v2.1/gov-004-canonical-engine.md`：highlight 为产品级规划文档，spatial/planning 为几何/ShotPlan v2 编译层，单一渲染来源 | 决策记录，待负责人确认 |
| INT-001 | CODE_DONE | `edit_pipeline.py` 生成 `highlight_plan` artifact；`highlight/integration.py` 优先读取该 artifact | `test_highlight_integration.py` |
| INT-002 | CODE_DONE | `_select_from_highlight`：按事件时间 IoU 将选中的 highlight 映射到候选池；`vidovo edit --highlight-document` 可驱动选择 | `test_highlight_edit_integration.py`、CLI help test |
| INT-003 | PARTIAL | review 文档可被 `vidovo edit --highlight-document` 读取；资产 ID 不匹配时回退并记录 warning | `test_highlight_cli.py`、`test_highlight_edit_integration.py` |
| INT-004 | PARTIAL | `highlight_metrics.json` artifact：事件/高光/镜头数、critic 状态、真实 Gate 未验证 | `test_highlight_edit_integration.py` |
| MEDIA-005 | CODE_DONE | `vidovo formats --json`：INSV/OSV/GoPro/.360/VR180 支持矩阵；`--check FILE` 检测单文件投影/状态；后端缺失标 `BLOCKED_BACKEND` | `test_formats.py` |
| REN-506 | PARTIAL | `vidovo qc FILE --json`：流、帧数、时长、音频、色彩标签、期望时长；editorial/platform gate 保持未验证 | `test_qc.py` |
| UX-608 | PARTIAL | `vidovo edit --discovery-only`：提交 discovery job，停在候选发现，不渲染 | CLI help/mutual-exclusion test |
| UX-609 | PARTIAL | `vidovo edit --reframe-only`：只导出单片段，跳过 highlight reel | CLI help/mutual-exclusion test |
| NLE-805 | PARTIAL | `vidovo project receipt`：读取 `uep.translation-receipt/1`；`--summary` 输出 mapping/gate 摘要；不升级为宿主通过 | `test_project_receipt.py` |
| PERF-003 | PARTIAL | `vidovo estimate`：只从同一 source 的本地 stage_trace 估算；没有基线返回 `UNKNOWN`，不凭输入大小编 ETA | `test_estimate.py` |
| REN-506+ | PARTIAL | `vidovo qc --require-audio --require-color`：缺音频/色彩标签可升级为 FAIL；editorial/platform 仍为未验证 | `test_qc.py` |
| AGENT-704+ | PARTIAL | `highlight discover --exclude-event`：输入级事件类型约束；不是模型重跑 | `test_highlight_cli.py` |
| REN-504 | PARTIAL | `vidovo render-cache ROOT --json`：列出 stream-render sidecar、recipe hash、输出是否存在；只读，不删除/重渲 | `test_render_cache.py` |
| HL-108 | PARTIAL | 新增 `event` 场景 Profile（比赛/演出/舞蹈/婚礼/家庭活动）与别名；真实事件标注仍未做 | `test_highlight_taxonomy.py` |
| MEDIA-001+ | PARTIAL | `vidovo media-plan --duration-seconds`：长素材分段调度（segment/overlap/覆盖）；实际解码/代理/恢复仍是独立 MEDIA/PERF 工单 | `test_media_plan.py` |
| CRITIC-409 | PARTIAL | `highlight critic-calibration DOCUMENT MOS.json --source-kind REAL_REVIEW`：计算 MAE/Pearson；合成/样本不足保持“未验证” | `test_critic_calibration.py` |
| GOV-002 | CODE_DONE | `requirements-traceability.json` + `agent360/traceability.py` + `scripts/validate_traceability.py`：8 个需求、79 个 ticket 映射；结构/覆盖校验 PASS | `test_traceability.py` |
| UX-601+ | PARTIAL | `/highlight` 页面增加 job 状态条：status、current_stage、progress、error；可手动刷新 | `test_web_app.py` |
| UX-602/603/607+ | PARTIAL | Web 页面 `/highlight` + API：`GET /api/jobs/<id>/highlight` 返回 highlight document + review；`POST /api/jobs/<id>/highlight/review` 写 reviewed copy 和 review sidecar；前端 UI 未接 | `test_web_app.py` |
| UX-606+ | PARTIAL | `agent360/edit_journal.py`：shot-plan revision/undo 后端，保存完整 plan 与 sha256；编辑器网格/撤销 UI 未接 | `test_edit_journal.py` |
| EDIT-405 | PARTIAL | 新增 `highlight_reel` / `event_record` / `cinematic` 编辑目标；时长倍率 0.90/1.20/1.35，事件不丢失 | `test_highlight_editing.py` |
| EDIT-406 | PARTIAL | `highlight retime --target-duration-seconds`：换目标时长/音乐时只重算 cut plan，shot id 与 camera path 保持不变 | `test_highlight_cli.py` |
| PERF-004+ | PARTIAL | `vidovo job <id> --stage-trace`：读取 stage_trace artifact；缺失时返回 `UNAVAILABLE`，不编造阶段 | `test_observability.py` |
| REN-507 | PARTIAL | `failure_receipts.jsonl`：highlight 规划失败、review 文档不可读等写入可见原因；不静默跳过 | `test_failure_receipts.py`、`test_edit_pipeline.py` |
| 校准 Harness | PARTIAL | `highlight metrics --require-real-gold --output`：生成 `highlight-calibration/1`；合成参考只能得到“未验证”，真实 Gold Set 缺失 | `test_highlight_cli.py` |
| 回归修复 | DONE | 合并主工作区最新未提交修复：mixed flat/panoramic 路由、generic equirectangular、camera roll、render_results；`test_mixed_pipeline.py` 通过 | `test_mixed_pipeline.py` |
| 外部 Gate | HARNESS_READY | `360-agent/scripts/v2_1_external_gates.py`：10 分钟/1 小时/GoPro/Premiere/Resolve 输入缺失时输出 `BLOCKED_INPUT`，不伪造通过 | `test_external_gates.py` |
| UX-607 | PARTIAL | review sidecar：reviewer、reason、note、source_range、shot_ids、history；`--undo` 恢复上一批 | `test_highlight_cli.py` |
| AGENT-704 | PARTIAL | 拒绝理由与 review history 已持久化；`from-job --review-state` 可重放 review；`highlight discover --exclude-event` 支持输入约束；真正的模型重跑待补 | `test_highlight_cli.py` |
| PERF-004 | PARTIAL | `stage_trace.json` artifact：stage、progress、elapsed、timestamp；任务结束写入 | `test_edit_pipeline.py` |
| UX-606 | CODE_DONE | 3x3 网格/90% 安全区；`keyframes validate/edit/undo/redo/recover`；自动保存、崩溃恢复、起止点校验 | `test_keyframe_editor.py`、`test_web_app.py` |
| AGENT-701 | CODE_DONE | 真实 JobService planar job 交付后导出 C-01 四合同投影 | `test_c01_integration.py` |
| AGENT-702 | CODE_DONE | `vidovo business discover/review/correct/viewpoints/direct/edit/render/review-output` + MCP 同名工具，统一 `business-result/1` | `test_business_api.py`、`test_mcp_server.py` |
| AGENT-703 | CODE_DONE | 长期偏好/单任务覆盖分离；确认回执；外部动作未确认返回 `BLOCKED` | `test_business_api.py` |
| UX-601/602/603/605 | CODE_DONE | `/highlight` job 状态、时间轴、类别/状态筛选、多机位对比、成片审核面板 | `test_web_app.py` |
| UX-604 | CODE_DONE | 事件起止、yaw/pitch/HFOV、排除事件修正；重排 cut plan；修正回执 | `test_highlight_corrections.py`、`test_web_app.py` |
| UX-607 | CODE_DONE | 事件时间码、朝向、预览 artifact 跳转；review sidecar/撤销 | `test_web_app.py`、`test_highlight_cli.py` |
| UX-609 | CODE_DONE | `--reframe-only` 真实 planar job 只导出片段，不生成 highlight reel | `test_planar_pipeline.py` |
| MEDIA-001 | CODE_DONE | 流式分段解码/逐段统计；`vidovo media-scan`；不整文件载入 | `test_media_decode.py` |
| MEDIA-002 | CODE_DONE | 代理计划/生成；`vidovo media-proxy`；时间段映射与时长容差 | `test_proxy.py` |
| MEDIA-003 | CODE_DONE | 7 阶段内容寻址缓存与下游级联失效 | `test_stage_cache.py` |
| MEDIA-004 | CODE_DONE | 分段 checkpoint、失败重试、只复用带输出哈希的段 | `test_segment_resume.py` |
| INT-004 | CODE_DONE | `highlight_metrics.evaluation` 带 Recall/Precision/tIoU/MOS 字段与 `UNVERIFIED` 状态；artifact/输出摘要可见 | `test_highlight_edit_integration.py` |
| UX-608 | CODE_DONE | Discovery-only 支持通用等距柱状 MP4：候选池 + viewport evidence，不生成 reel | `test_planar_pipeline.py` |

### 回归命令

```bash
cd 临时工作区/vidovo-full-dev-20261213
PYTHONPATH="$PWD/360-agent/src:$PWD/uep/src" /Users/roytong/Documents/ai/01-商业项目/ovo\ family/Vidovo/.venv/bin/python -m pytest 360-agent/tests -q
PYTHONPATH="$PWD/uep/src" /Users/roytong/Documents/ai/01-商业项目/ovo\ family/Vidovo/.venv/bin/python -m pytest uep/tests -q
```

### 仍未完成

- 真实 Gold Set、双人标注、10 分钟/1 小时素材、Premiere/Resolve 宿主、GPU 对照、真实用户任务：保持 `BLOCKED/UNVERIFIED`，只交付 harness。
- UX-608 真实 RAW 发现仍需外部 DJI/Insta360 素材；通用等距柱状 MP4 路径已通过合成测试。
- AGENT-704 真正模型重跑（需真实 VLM provider）；INT-004 的 Recall/Precision/tIoU/MOS 字段已进入 metrics/输出摘要，但真实数值仍待 Gold Set。
- NLE-804–806 参数回读、Translation Receipt、音频/色彩映射。

## 附录 A：既有路线图工单映射

| 旧工单 | 状态 | V2.1 去向 |
|---|---|---|
| BASE-001、TIME-001、COORD-001、GEO-001A/B | Done | 保留，作为 V1.13 回归基线 |
| GRAPH-001/002/003、VIEW-001 | Done | 保留，HL/VP 上游 |
| DISC-001/002 | Done | 保留，UX-602/607 复用 |
| DISC-003、EVAL-001/002/003（旧） | Blocked | 并入 EVAL-001、EVAL-103、EVAL-108 |
| SIG-001/002/003、PERCEPT-001、ACTIVE-002 | Done | 保留，HL-101–106 上游 |
| ACTIVE-001、COST-001 | Partial/Blocked | 保留，V1.14 前补真实 Provider |
| PLAN-001/002、ENGINE-001 | Done | 与 highlight 归一（GOV-004） |
| RENDER-001、QA-001、PROOF-001、CRITIC-001 | Done | 保留，REN-501–505 复用 |
| PERF-001/002、GPU-001 | Blocked | 保留，V1.13/V1.17 继续 |
| NLE-001、ROUND-002 | Blocked/Done | 保留，NLE-801–806 继续 |
| AGENT-001 | Done | 保留，AGENT-701–704 扩展 |
| REL-001/002、USER-001/002、DATA-001/002 | Blocked/Todo | 保留，V1.17 后 |

## 附录 B：Highlight 模块 → 工单

| 模块 | 工单 | 状态 | 下一步 |
|---|---|---|---|
| `taxonomy.py` | HL-001–005 | CODE_DONE | 真实标签校准、事件记录子类 |
| `contracts.py` | HL-002、GOV-003 | CODE_DONE | 与 UEP/Job/Review 合同对齐 |
| `understanding.py` | HL-101–106 | CODE_DONE | 真实素材、跨接缝、阶段边界 |
| `evaluation.py` | HL-003/106 | CODE_DONE | 权重校准、负样本 |
| `viewpoints.py` | VP-201–206 | CODE_DONE | 真实视角盲评、有效分辨率提示 |
| `directing.py` | CAM-301–308 | CODE_DONE | 真实运镜 MOS、少动指标 |
| `editing.py` | EDIT-401–404 | CODE_DONE | 高光集锦/事件记录真实成片 |
| `critic.py` | CRITIC-405–408 | CODE_DONE | 真实 MOS 校准、S0/S1 检出 |
| `metrics.py` | EVAL-105 | CODE_DONE | 真实 ReferenceSet、任务指标 |
| `review.py` | UX-602/603/605 | PARTIAL | 交互写回、对比、局部重生成 |
| `integration.py` | INT-001/002 | PARTIAL | 进入 `vidovo edit` 主链路 |
| `cli.py` | AGENT-702 | PARTIAL | MCP/Skill 业务命令、Host 验证 |

## 附录 C：版本号映射

| V2.0 版本 | V2.1 版本 | 说明 |
|---|---|---|
| V1.13 Evaluation Foundation | V1.13 Evaluation & Baseline | 增加 GOV-004、EVAL-108、MEDIA-005、PERF-003 |
| V1.14 Intelligent Discovery | V1.14 Discovery Validation | HL 代码已有，改为真实校准+审阅 |
| V1.15 Spatial Director | V1.15 Spatial Director Validation | VP/CAM 代码已有，改为真实盲评+Critic |
| V1.16 Story Editor & Critic | V1.16 Story, UX & Trust | 增加 EDIT-405/406、AGENT-704、UX-605/609 |
| V1.17 Production Quality | V1.17 Production Reliability & Delivery | 增加 REN-506/507、NLE-804–806、UX-606/610 |

## 附录 D：完整工单索引

| ID | 版本 | 优先级 | 状态 | 工单 |
|---|---|---|---|---|
| `BASE-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `TIME-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `COORD-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `GEO-001A` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `GEO-001B` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `GRAPH-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `GRAPH-002` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `GRAPH-003` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `VIEW-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `DISC-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `SIG-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `SIG-002` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `SIG-003` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `PERCEPT-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `PLAN-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `ENGINE-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `PLAN-002` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `DISC-002` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `RENDER-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `QA-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `PROOF-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `CRITIC-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `ROUND-002` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `AGENT-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `BRAND-001` | 旧 V1.2 | P0 | DONE | 旧路线图已完成能力 |
| `EVAL-001` | 旧 V1.2/V2.1 | P0 | BLOCKED | Gold Set/标注 Schema（共用） |
| `EVAL-002` | 旧 V1.2/V1.4 | P0 | BLOCKED | 旧路线图空间感知/Shot Planning A–E |
| `EVAL-003` | 旧 V1.2/V1.4 | P0 | BLOCKED | 旧路线图空间感知/Shot Planning A–E |
| `DISC-003` | 旧 V1.4 | P0 | BLOCKED | 专业 Discovery 用户评测 |
| `ACTIVE-001` | 旧 V1.3 | P0 | BLOCKED | 真实 VLM Provider/成本 |
| `COST-001` | 旧 V1.3 | P0 | BLOCKED | 真实 VLM Provider/成本 |
| `ACTIVE-002` | 旧 V1.3 | P0 | DONE | 停止路径/弃权 |
| `PERF-001` | 旧 V1.2–V2.0 | P0/P1 | BLOCKED/TODO | 长素材/宿主/发布/用户/数据 |
| `PERF-002` | 旧 V1.2–V2.0 | P0/P1 | BLOCKED/TODO | 长素材/宿主/发布/用户/数据 |
| `GPU-001` | 旧 V1.2–V2.0 | P0/P1 | BLOCKED/TODO | 长素材/宿主/发布/用户/数据 |
| `NLE-001` | 旧 V1.2–V2.0 | P0/P1 | BLOCKED/TODO | 长素材/宿主/发布/用户/数据 |
| `REL-001` | 旧 V1.2–V2.0 | P0/P1 | BLOCKED/TODO | 长素材/宿主/发布/用户/数据 |
| `REL-002` | 旧 V1.2–V2.0 | P0/P1 | BLOCKED/TODO | 长素材/宿主/发布/用户/数据 |
| `USER-001` | 旧 V1.2–V2.0 | P0/P1 | BLOCKED/TODO | 长素材/宿主/发布/用户/数据 |
| `USER-002` | 旧 V1.2–V2.0 | P0/P1 | BLOCKED/TODO | 长素材/宿主/发布/用户/数据 |
| `DATA-001` | 旧 V1.2–V2.0 | P0/P1 | BLOCKED/TODO | 长素材/宿主/发布/用户/数据 |
| `DATA-002` | 旧 V1.2–V2.0 | P0/P1 | BLOCKED/TODO | 长素材/宿主/发布/用户/数据 |
| `GOV-001` | V1.13 | P0 | CODE_DONE | 基线、追溯、规划引擎归一 |
| `GOV-002` | V1.13 | P0 | CODE_DONE | 基线、追溯、规划引擎归一 |
| `GOV-004` | V1.13 | P0 | CODE_DONE | 基线、追溯、规划引擎归一 |
| `GOV-003` | V1.13 | P0 | CODE_DONE | 核心数据合同 |
| `GOV-005` | V1.13 | P1 | CODE_DONE | 工单与证据登记册 |
| `EVAL-102` | V1.13 | P0/P1 | BLOCKED/PARTIAL/PLANNED | 场景、标注、参考集、六层评测、MOS、回归、任务指标、中文样本 |
| `EVAL-103` | V1.13 | P0/P1 | BLOCKED/PARTIAL/PLANNED | 场景、标注、参考集、六层评测、MOS、回归、任务指标、中文样本 |
| `EVAL-104` | V1.13 | P0/P1 | BLOCKED/PARTIAL/PLANNED | 场景、标注、参考集、六层评测、MOS、回归、任务指标、中文样本 |
| `EVAL-105` | V1.13 | P0/P1 | BLOCKED/PARTIAL/PLANNED | 场景、标注、参考集、六层评测、MOS、回归、任务指标、中文样本 |
| `EVAL-106` | V1.13 | P0/P1 | BLOCKED/PARTIAL/PLANNED | 场景、标注、参考集、六层评测、MOS、回归、任务指标、中文样本 |
| `EVAL-107` | V1.13 | P0/P1 | BLOCKED/PARTIAL/PLANNED | 场景、标注、参考集、六层评测、MOS、回归、任务指标、中文样本 |
| `EVAL-108` | V1.13 | P0/P1 | BLOCKED/PARTIAL/PLANNED | 场景、标注、参考集、六层评测、MOS、回归、任务指标、中文样本 |
| `EVAL-109` | V1.13 | P0/P1 | BLOCKED/PARTIAL/PLANNED | 场景、标注、参考集、六层评测、MOS、回归、任务指标、中文样本 |
| `MEDIA-001` | V1.13 | P0/P1 | PLANNED/PARTIAL | 长素材、预览、缓存、恢复、格式矩阵、GoPro/Linux、卡直读 |
| `MEDIA-002` | V1.13 | P0/P1 | PLANNED/PARTIAL | 长素材、预览、缓存、恢复、格式矩阵、GoPro/Linux、卡直读 |
| `MEDIA-003` | V1.13 | P0/P1 | PLANNED/PARTIAL | 长素材、预览、缓存、恢复、格式矩阵、GoPro/Linux、卡直读 |
| `MEDIA-004` | V1.13 | P0/P1 | PLANNED/PARTIAL | 长素材、预览、缓存、恢复、格式矩阵、GoPro/Linux、卡直读 |
| `MEDIA-005` | V1.13 | P0/P1 | CODE_DONE/PARTIAL | 长素材、预览、缓存、恢复、格式矩阵、GoPro/Linux、卡直读 |
| `MEDIA-006` | V1.13 | P0/P1 | PLANNED/PARTIAL | 长素材、预览、缓存、恢复、格式矩阵、GoPro/Linux、卡直读 |
| `MEDIA-007` | V1.13 | P0/P1 | PLANNED/PARTIAL | 长素材、预览、缓存、恢复、格式矩阵、GoPro/Linux、卡直读 |
| `HL-001` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-002` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-003` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-004` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-005` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-101` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-102` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-103` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-104` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-105` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-106` | V1.14 | P0 | CODE_DONE | 高光分类、合同、边界、多模态候选、球面跟踪、阶段、Event Value |
| `HL-107` | V1.14 | P0/P1 | PARTIAL | Event Value 真实校准、事件记录分类 |
| `HL-108` | V1.14 | P0/P1 | PARTIAL | Event Value 真实校准、事件记录分类 |
| `VP-201` | V1.15 | P0 | CODE_DONE | 多机位、运动方向、动作可读性、FOV/IFOV、接缝/遮挡、排序 |
| `VP-202` | V1.15 | P0 | CODE_DONE | 多机位、运动方向、动作可读性、FOV/IFOV、接缝/遮挡、排序 |
| `VP-203` | V1.15 | P0 | CODE_DONE | 多机位、运动方向、动作可读性、FOV/IFOV、接缝/遮挡、排序 |
| `VP-204` | V1.15 | P0 | CODE_DONE | 多机位、运动方向、动作可读性、FOV/IFOV、接缝/遮挡、排序 |
| `VP-205` | V1.15 | P0 | CODE_DONE | 多机位、运动方向、动作可读性、FOV/IFOV、接缝/遮挡、排序 |
| `VP-206` | V1.15 | P0 | CODE_DONE | 多机位、运动方向、动作可读性、FOV/IFOV、接缝/遮挡、排序 |
| `VP-207` | V1.15 | P0 | PARTIAL | 真实视角校准与用户提示 |
| `CAM-301` | V1.15 | P0 | CODE_DONE | Static/Follow/Reveal/Lead/Zoom、四元数轨迹、约束、阶段切换 |
| `CAM-302` | V1.15 | P0 | CODE_DONE | Static/Follow/Reveal/Lead/Zoom、四元数轨迹、约束、阶段切换 |
| `CAM-303` | V1.15 | P0 | CODE_DONE | Static/Follow/Reveal/Lead/Zoom、四元数轨迹、约束、阶段切换 |
| `CAM-304` | V1.15 | P0 | CODE_DONE | Static/Follow/Reveal/Lead/Zoom、四元数轨迹、约束、阶段切换 |
| `CAM-305` | V1.15 | P0 | CODE_DONE | Static/Follow/Reveal/Lead/Zoom、四元数轨迹、约束、阶段切换 |
| `CAM-306` | V1.15 | P0 | CODE_DONE | Static/Follow/Reveal/Lead/Zoom、四元数轨迹、约束、阶段切换 |
| `CAM-307` | V1.15 | P0 | CODE_DONE | Static/Follow/Reveal/Lead/Zoom、四元数轨迹、约束、阶段切换 |
| `CAM-308` | V1.15 | P0 | CODE_DONE | Static/Follow/Reveal/Lead/Zoom、四元数轨迹、约束、阶段切换 |
| `CAM-309` | V1.15 | P0 | PARTIAL | 真实运镜校准与少动指标 |
| `EDIT-401` | V1.16 | P1 | CODE_DONE | Handle、时长、去重、30/60s 编排 |
| `EDIT-402` | V1.16 | P1 | CODE_DONE | Handle、时长、去重、30/60s 编排 |
| `EDIT-403` | V1.16 | P1 | CODE_DONE | Handle、时长、去重、30/60s 编排 |
| `EDIT-404` | V1.16 | P1 | CODE_DONE | Handle、时长、去重、30/60s 编排 |
| `EDIT-405` | V1.16 | P1 | CODE_DONE | 高光集锦/事件记录/电影感分层、换音乐重同步 |
| `EDIT-406` | V1.16 | P1 | CODE_DONE | 高光集锦/事件记录/电影感分层、换音乐重同步 |
| `CRITIC-405` | V1.15/16 | P0/P1 | CODE_DONE | 构图、运镜、完整性、序列 Critic |
| `CRITIC-406` | V1.15/16 | P0/P1 | CODE_DONE | 构图、运镜、完整性、序列 Critic |
| `CRITIC-407` | V1.15/16 | P0/P1 | CODE_DONE | 构图、运镜、完整性、序列 Critic |
| `CRITIC-408` | V1.15/16 | P0/P1 | CODE_DONE | 构图、运镜、完整性、序列 Critic |
| `CRITIC-409` | V1.16 | P1 | PARTIAL | Critic 真实 MOS 校准 |
| `REN-501` | V1.15/17 | P0 | CODE_DONE | 投影一致性、稳定化、质量检查、成片导出 |
| `REN-502` | V1.15/17 | P0 | CODE_DONE | 投影一致性、稳定化、质量检查、成片导出 |
| `REN-503` | V1.15/17 | P0 | CODE_DONE | 投影一致性、稳定化、质量检查、成片导出 |
| `REN-505` | V1.15/17 | P0 | CODE_DONE | 投影一致性、稳定化、质量检查、成片导出 |
| `REN-504` | V1.16 | P1 | CODE_DONE | 增量/局部重渲染 |
| `REN-506` | V1.17 | P1/P0 | PARTIAL | 交付 QC、各阶段失败/转换回执 |
| `REN-507` | V1.17 | P1/P0 | PARTIAL | 交付 QC、各阶段失败/转换回执 |
| `PERF-003` | V1.13/17 | P0 | CODE_DONE | 资源保护/ETA、取消恢复/阶段回执 |
| `PERF-004` | V1.13/17 | P0 | CODE_DONE | 资源保护/ETA、取消恢复/阶段回执 |
| `UX-601` | V1.13/17 | P0/P1 | PARTIAL | 导入状态、候选 UI、多视角、修正、审核、可靠性、反馈、Discovery-only、Reframe-only、移动/AMD |
| `UX-602` | V1.13/17 | P0/P1 | PARTIAL | 导入状态、候选 UI、多视角、修正、审核、可靠性、反馈、Discovery-only、Reframe-only、移动/AMD |
| `UX-603` | V1.13/17 | P0/P1 | PARTIAL | 导入状态、候选 UI、多视角、修正、审核、可靠性、反馈、Discovery-only、Reframe-only、移动/AMD |
| `UX-604` | V1.13/17 | P0/P1 | PARTIAL | 导入状态、候选 UI、多视角、修正、审核、可靠性、反馈、Discovery-only、Reframe-only、移动/AMD |
| `UX-605` | V1.13/17 | P0/P1 | PARTIAL | 导入状态、候选 UI、多视角、修正、审核、可靠性、反馈、Discovery-only、Reframe-only、移动/AMD |
| `UX-606` | V1.13/17 | P0/P1 | PARTIAL | 导入状态、候选 UI、多视角、修正、审核、可靠性、反馈、Discovery-only、Reframe-only、移动/AMD |
| `UX-607` | V1.13/17 | P0/P1 | PARTIAL | 导入状态、候选 UI、多视角、修正、审核、可靠性、反馈、Discovery-only、Reframe-only、移动/AMD |
| `UX-608` | V1.13/17 | P0/P1 | PARTIAL | 导入状态、候选 UI、多视角、修正、审核、可靠性、反馈、Discovery-only、Reframe-only、移动/AMD |
| `UX-609` | V1.13/17 | P0/P1 | PARTIAL | 导入状态、候选 UI、多视角、修正、审核、可靠性、反馈、Discovery-only、Reframe-only、移动/AMD |
| `UX-610` | V1.13/17 | P0/P1 | PARTIAL | 导入状态、候选 UI、多视角、修正、审核、可靠性、反馈、Discovery-only、Reframe-only、移动/AMD |
| `AGENT-701` | V1.14/16 | P0/P1 | PARTIAL/PLANNED | C-01 JobService、业务 CLI/MCP/Skill、偏好回执、AI 信任反馈 |
| `AGENT-702` | V1.14/16 | P0/P1 | PARTIAL/PLANNED | C-01 JobService、业务 CLI/MCP/Skill、偏好回执、AI 信任反馈 |
| `AGENT-703` | V1.14/16 | P0/P1 | PARTIAL/PLANNED | C-01 JobService、业务 CLI/MCP/Skill、偏好回执、AI 信任反馈 |
| `AGENT-704` | V1.14/16 | P0/P1 | PARTIAL/PLANNED | C-01 JobService、业务 CLI/MCP/Skill、偏好回执、AI 信任反馈 |
| `INT-001` | V1.14/16 | P0/P1 | CODE_DONE | 规划引擎集成、选中渲染、Review 写回、指标进 Proof Bundle |
| `INT-002` | V1.14/16 | P0/P1 | CODE_DONE | 规划引擎集成、选中渲染、Review 写回、指标进 Proof Bundle |
| `INT-003` | V1.14/16 | P0/P1 | PARTIAL | 规划引擎集成、选中渲染、Review 写回、指标进 Proof Bundle |
| `INT-004` | V1.14/16 | P0/P1 | PARTIAL | 规划引擎集成、选中渲染、Review 写回、指标进 Proof Bundle |
| `NLE-801` | V1.17 | P1/P2 | PARTIAL/PLANNED/BLOCKED | 损失矩阵、复杂 round-trip、宿主、参数回读、Translation Receipt、音频/色彩 |
| `NLE-802` | V1.17 | P1/P2 | PARTIAL/PLANNED/BLOCKED | 损失矩阵、复杂 round-trip、宿主、参数回读、Translation Receipt、音频/色彩 |
| `NLE-803` | V1.17 | P1/P2 | PARTIAL/PLANNED/BLOCKED | 损失矩阵、复杂 round-trip、宿主、参数回读、Translation Receipt、音频/色彩 |
| `NLE-804` | V1.17 | P1/P2 | PARTIAL/PLANNED/BLOCKED | 损失矩阵、复杂 round-trip、宿主、参数回读、Translation Receipt、音频/色彩 |
| `NLE-805` | V1.17 | P1/P2 | PARTIAL/PLANNED/BLOCKED | 损失矩阵、复杂 round-trip、宿主、参数回读、Translation Receipt、音频/色彩 |
| `NLE-806` | V1.17 | P1/P2 | PARTIAL/PLANNED/BLOCKED | 损失矩阵、复杂 round-trip、宿主、参数回读、Translation Receipt、音频/色彩 |

说明：旧路线图工单的版本列表示归入 V2.1 的验收阶段，不是原始版本号。`DONE` 表示旧路线图已有代码/测试/回执；`CODE_DONE` 表示代码和合成/合同测试通过、真实 Gate 未过；`PARTIAL`、`BLOCKED`、`PLANNED` 按主表定义。
