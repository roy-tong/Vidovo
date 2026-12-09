# OVO Lab · Vidovo 当前进展与优化审计

日期：2026-12-06  
审计对象：当前工作区代码、测试、真实素材任务与交付回执。  
命名：用户侧产品统一为 **OVO Lab · Vidovo**；UEP 仍是独立底层工具链，`360agent` 等名称暂时仅为兼容技术标识。

## 1. 结论

Vidovo 已经证明了以下工程链路：

**DJI OSV + Insta360 INSV → 球面视频 → 确定性动态重投影 → 独立 MP4 → UEP / Premiere XML / Resolve OTIO → 有限回读与单镜头重取景。**

但当前结果不能证明“AI 已理解全景内容”。现有 Discovery 仍以视觉变化、传感器运动和颜色轨迹为主；VLM 未配置，主体关联质量未通过人工 Benchmark。下一阶段不应直接堆叠更多模型调用，而应先修正空间检测几何、建立可信数据集，再实现 Spatial Graph 与主动感知。

## 2. 已验证资产

| 能力 | 当前证据 | 审计结论 |
|---|---|---|
| 双品牌 RAW | `uep/benchmark/raw_vertical_slice_receipt.json` | DJI/OpenOSV 与 X5/INSV Studio 路径已跑通，原始文件哈希保持不变 |
| 时间与空间数学 | `uep/tests/test_temporal.py`、`test_spatial.py` | 整数时间、Clock Alignment、Frame Graph、WXYZ 四元数可作为基线 |
| 动态渲染 | `artifacts/v04/reel-receipt.json` | 两品牌独立镜头及合集已生成，音画同步通过 |
| 异步 Runtime / MCP | `artifacts/runtime/mcp_e2e_receipt.json` | 真实任务提交、查询、产物、审查与取消链路通过 |
| 安装与发布诊断 | 新环境完整安装及 `360agent doctor` | 源码安装可用，不等于独立发行包已发布 |
| UEP / NLE 文件交付 | `artifacts/v11/runtime/job_bb029bb3cc284f3e` | 真实镜头已生成 UEP、Premiere XML、Resolve OTIO 与 Proof Bundle |
| 有限工程回读 | `artifacts/v11/roundtrip-receipt.json` | 重排、裁剪、冲突识别与单镜头重取景通过；DJI 镜头未受影响 |
| 自动化回归 | 开发及全新安装环境 | UEP 60 项、Agent 25 项均通过；测试数量不代表语义质量 |

## 3. 关键问题与优化方向

### P0：新空间能力开始前必须修正

#### BASE/TIME/COORD：先冻结基线、时间和坐标约定

V1.1 尚缺独立基线冻结工单；`uep/specs/spatial/conventions.json` 的 `y=down` 还与当前投影及新合同的 `+Y=up` 冲突。新增 BASE-001、TIME-001、COORD-001，先冻结回归基线、TimeMap 与 CoordinateFrameGraph，再定稿 Graph Schema。

#### GEO-001A/B：数学投影与多视角颜色检测分开验收

`uep/src/uep/tracking.py:83-142` 遍历多个观察方向，但实际检测输入始终是同一个 `view = rgb`，没有调用 `render_perspective`。随后却把 ERP 像素当作透视射线解释。这会重复检测并污染方向与轨迹。

**调整：**GEO-001A 用 ≤1e-6 rad 验证纯数学正反变换；GEO-001B 用分辨率对应的 1–2 等效像素初始目标验证真实检测，再检查跨接缝、去重和极区。当前颜色轨迹继续保持未确认状态，不得转化为语义事实。

#### PIPE-001：当前执行器不是可泛化的 Discovery 决策链

`360-agent/src/agent360/job_executor.py:187-208` 存在三个限制：

- 按品牌硬编码红色或蓝色目标。
- 所有候选统一使用 Follow 相机。
- 自动把全部视觉候选设为 `SELECTED`，没有真正使用联合候选进行人工或 Agent 选择。

**调整：**将 Candidate Pool、Shot Candidate、Selected Highlights 分成独立对象；默认 Discovery 只推荐，选中后才进行高质量渲染。

### P1：影响真实素材质量、成本与复用

#### GRAPH-001：缺少统一 Spatial Graph

当前 `subject_tracking.json`、候选池、相机和 OTIO 分开保存，没有 Object / Region / Motion / Event / Relation 的统一版本化模型。无法保证多模块引用同一空间事实。

**调整：**Spatial Graph 属于 Vidovo Extension，不进入 UEP Core 业务语义。UEP 仅提供命名空间扩展；Graph 增加 ObjectTrack 生命周期、merge/split、证据状态、Provenance、Revision 和局部缓存失效。

#### ACTIVE-001：没有主动感知闭环

`uep/src/uep/vlm.py` 已实现预算与云授权路由，但没有真实 Provider、按需 Viewport 请求、补充多帧或不确定性迭代。

**调整：**实现 `ViewportRequest → 局部透视证据 → VLM Judgment → stop/request_more/abstain`，限制最大迭代与 Token/调用预算；云端授权需明确上传范围、保留策略和撤销方式。

#### SIG-003：IMU 需要独立标准化与特征工单

现有 `uep/src/uep/motion.py` 能生成 MotionCandidate，但不能替代双品牌 IMU 的采样率、单位、传感器坐标、时间漂移、异常处理和证据链验收。V1.3 新增 SIG-003，SIG-002 只做联合候选，不把运动信号直接写成 Event。

#### PLAN-001：Shot Plan 仍是渲染区间，不是摄影意图

`uep/src/uep/editing.py:21-36` 缺少 Target Subject、Narrative Intent、Framing Constraints、Quality Constraints 等字段；执行器也没有 Static / Follow / Reveal 的方案比较。

**调整：**引入 Shot Intent 与 Shot Plan v2，首版只承诺 Static / Follow / Reveal；LLM 只输出语义意图，Spatial Engine 生成四元数和 FOV 轨迹，Lead / Sweep 不进入当前合同。

#### EVAL-001：Benchmark 无法评价新方案

`uep/src/uep/evaluation.py` 目前只有 Temporal IoU、Event Recall 与 Selected Precision。没有主体/动作准确率、角度误差、身份关联、构图 MOS、调用成本及 A–E 对照。

**调整：**先建立标注规范和双人复核数据，再冻结阈值；V1.3 只做空间感知 A–E，V1.4 用独立 EVAL-003 评估 Shot Planning，避免版本依赖倒置。Synthetic Fixtures 与 Real-world Gold Set 分开，不预设“召回 90%”或“IMU 节省 80% 调用”。

#### PERF-001：短垂直切片不能外推长素材性能

`uep/src/uep/raw_workflow.py:89-167` 默认每品牌仅生成 50 帧；真实 V1.1 任务耗时约 556 秒，但有效交付内容很短。`EquirectangularSphericalStream.read_frame` 每次调用都会重新打开媒体容器，`raw_workflow` 的 INSV 路径还逐帧调用拼接程序。

**调整：**先记录冷/热缓存下的原始性能并定位瓶颈，再决定持久解码器、顺序扫描或帧缓存是否保留；建立 10 分钟、1 小时素材 Benchmark，依据实测决定分段、代理和 GPU 后端。

#### HANDLE-001：E1 默认没有前后 Handle

`build_shot_plan` 与 `RenderRecipe` 默认 Handle 为零，而新方案要求可配置 Handle、默认前后 2 秒并受源边界约束。

**调整：**Shot Plan 明确 Handle 策略，渲染、时间线、回读和重取景共享同一时间映射。

### P2：发布与专业工作流仍需补齐

- 候选审查只修改状态，不自动重渲染；需要定点 Shot Plan 修订，而非全任务重跑。
- Discovery 不能只考核 Shot Plan 数量；DISC-003 增加找到目标镜头时间、候选到选定效率、信任度和是否仍需回到原素材寻找。
- 真实视频 UEP Proof Bundle 的 `visual_parity` 仍为 `UNCHECKED`，应把渲染质量结果关联到工程镜头。
- NLE 回读只支持已有 Shot ID 的删除、移动、裁剪；任意新增素材与复杂三方合并不在当前能力内。
- Premiere / Resolve / Final Cut 宿主内 G4、真实 Codex 自然语言、全局 Skill 注册均未验证。
- V1.0 的真实用户工作流、镜头保留率、节省时间、复用与付费意愿尚未验证。
- FFmpeg 与 INSV Studio 的分发许可仍需正式决策。

## 4. 建议保留的架构资产

- OTIO 继续作为唯一时间线内核，不重新发明通用时间线。
- Frame Graph、Clock Alignment、WXYZ 四元数及 RDF 坐标约定继续作为确定性基础。
- UEP 与 Vidovo 保持单向依赖，UEP 不依赖 LLM/VLM。
- MP4 默认交付，UEP/NLE 工程按需生成。
- Candidate Pool 与 Selected Highlights 分离，所有语义结果保留证据与状态。
- ShotPlan、RenderRecipe、Asset、Representation、Clip Instance 身份分离。
- 翻译回执、Proof Bundle、原始素材哈希和宿主 `UNCHECKED` 边界继续保留。

## 5. 新的研发约束

1. BASE/TIME/COORD 与 GEO-001A/B、基准数据未通过前，不宣称主体跟踪、空间理解或高光召回能力。
2. 不把 ERP 直接作为默认 VLM 主输入；局部透视图与多帧证据按需生成。
3. 不让 LLM 逐帧生成 yaw/pitch/FOV；它只生成摄影意图。
4. 不默认渲染全部 Candidate Pool；先低清预览与选择，再高质量渲染。
5. 不用短期耗时推断小时级经济性；所有优化必须记录真实 Benchmark。
6. 不用文件级 OTIO/XML 回读代替真实 NLE 宿主 G4。

## 6. V1.2–V1.5 实施结果（2026-12-06）

V1.2–V1.5 的可开发实现已完成，软件版本更新为 1.5.0。开发环境与全新安装环境均为 UEP 98 项、Agent 55 项测试通过。真实双品牌 Discovery 已交付 Graph、候选池和 Viewport；真实工程的两条视频均达到 visual_parity=PASS，宿主仍为 UNCHECKED。

工单状态为 25 项 Done、12 项外部验收 Blocked，V2.0 的 5 项用户/商业工单未启动。完整证据见 `uep/benchmark/vidovo_v12_v15_delivery_receipt.json` 与 `docs/vidovo-external-blockers.md`。

## 7. Task 1–11 本地执行补记（2026-12-06）

本节是当前执行补记；上文旧测试数量和旧结论作为历史记录保留，不据此改写历史发布文档。

- AGENT-001A、DISC-003A、DISC-003B 的**本地研发部分 Done**，分别见 `.superpowers/sdd/task-1-report.md`、`.superpowers/sdd/task-2-report.md`、`.superpowers/sdd/task-3-report.md`；全局 Codex 和真实 Discovery 用户验收仍未通过。
- 修复前干净非 editable 安装基线为 **UEP 98 passed、Agent 89 passed（合计 187）**，作为历史证据保留在 `docs/evidence/professional-discovery/validation-summary.json`；当前最终修复回归为 **UEP 98 passed、Agent 103 passed（合计 201）**，见 `docs/evidence/professional-discovery/final-fix-validation.json`。原始测试日志仍在 `artifacts/release-check/final/`，仅作本地支持证据，不作为合并后的唯一证据。
- 包资源修复使用 `importlib.resources` 和 package-data，doctor 改为报告真实后端解析结果；完整净化摘要为 `docs/evidence/professional-discovery/validation-summary.json`，本地原始支持证据为 `artifacts/release-check/final/resource-and-backend-validation.log`。本地 `READY_FOR_LOCAL_VALIDATION` 仍不是发布批准，宿主为 `UNCHECKED`，分发为 `REVIEW_REQUIRED`。
- 真实 23.4 秒 DJI Discovery 已交付，实测 32.64 秒、最大 RSS 1,068,597,248 字节；归一化相对 artifact/hash 清单为 `docs/evidence/professional-discovery/short-dji-run.json`。原始日志已集中在 `artifacts/performance/short-dji-runtime-2/raw-timing.log`，但仍含历史绝对路径，不是完全路径可移植证据。没有短片到长素材的外推。
- USER-001 仍为 0 名参与者；可合并通用协议为 `docs/evidence/professional-discovery/user-research-protocol.md`，零参与者与盲评/宿主/Codex/许可边界见 `docs/evidence/professional-discovery/external-gates.md`。USER-002 为 **BLOCKED / NOT_MADE**，没有指标结果或商业验证。预注册为 `docs/vidovo-v20-preregistered-validation.md`，回执为 `artifacts/discovery/user-002/gate-decision.json`。DATA-001 **NOT_RELEASED**，REL-002 **Blocked**。

EVAL-001、ACTIVE-001、EVAL-002、COST-001、EVAL-003、DISC-003、PERF-001、PERF-002、GPU-001、NLE-001、AGENT-001、REL-001、USER-001、USER-002、DATA-001 和 REL-002 的剩余阻塞及逐项回执路径见 `docs/vidovo-external-blockers.md` 的 Task 1–11 补记；没有外部 Gate 因本地执行而改为 Done。

## 8. 用户补充输入后的执行补记（2026-12-07）

- 真实 Provider 已通过 Codex CLI 接入。OpenAI `gpt-6.2-sol` 的帧级 smoke、stop 与 request_more 已实测；直接 provider abstain 未自然出现，ACTIVE-001 保持 PARTIAL。Aries 的 DeepSeek/GLM 文本可用，GLM 视觉上游失败，Kimi 视觉有正确响应但不稳定。Token 与延迟已记录，货币成本仍无计费证据。
- AGENT-001 已通过全局 Skill + Vidovo MCP 的 Discovery、Shot Plan、只读冲突回读各 3 次真实 Codex trial，合计 9/9；真实 NLE 宿主仍为 UNCHECKED。
- FFmpeg 9.0.3 官方源码已用 disable-gpl/disable-nonfree 构建并完成 VideoToolbox 编码。OpenOSV RAW 改为帧序列后由受控 FFmpeg 编码；派生媒体 RenderRecipe 哈希、旧 Recipe 兼容、Provider 上传状态和缓存身份回归均通过。
- 新全景数据完成 DJI Osmo 360 II 与 X5 当前代码真实 Discovery；旧 INSV 的完整解码与后端不兼容分别记录。短素材与固定前 50 帧结果不外推为长素材能力。
- 当前完整测试为 **UEP 124 + Agent 127 = 251 passed，0 failed**，证据为 `docs/evidence/professional-discovery/final-compatibility-validation.json`。所有历史计数保留为阶段基线。
- 当前计划 20 个工单为 5 个 Done、15 个未完成/Blocked/PARTIAL，机器可读状态见 `docs/evidence/professional-discovery/work-order-status.json`。真实人工、长素材、宿主、货币成本、法务和商业 Gate 未完成。

## 9. v1.5.1 架构收敛与专业 Discovery 合并（2026-12-07）

本次把 `feature/vidovo-v1.5.1` 的默认主链路收敛与 `feature/vidovo-professional-discovery` 的专业能力、真实 Provider、编码后端和证据研究合并到同一候选：

| 领域 | 当前实现 | 证据边界 |
|---|---|---|
| 默认 Edit | 完整 RAW → 全局栅格分段 → Spatial Graph → ShotPlanV2 → 确定性渲染 → UEP/Proof | 真实完整素材和外部后端仍需逐次回执 |
| 审核 | Edit 新版本、复用未变化 Shot、只重渲选择变更，旧交付保留 | 进程强杀崩溃一致性未验证 |
| QA | Technical / Visual Parity / Perceptual / Editorial 分层 | Editorial 无人工评价保持 UNCHECKED |
| 运镜 | 角速度、零 roll、主体完整率、连续速度保守认证、方案排序 | 不是人工审美或 MOS |
| 专业 Discovery | 查询相关性、显式 CandidateReview、nDCG、Shot Plan Review HTML | 真实用户 DISC-003 仍 Blocked |
| VLM | Codex CLI 真实 Provider、帧级 smoke、stop/request_more、云提交状态、预算/授权/审计 | 直接 provider abstain、真实 Gold、货币成本未完成 |
| 编码 | FFmpeg 9.0.3 LGPL-only 控制构建、VideoToolbox、OpenOSV 帧序列、编码器身份缓存 | 发布与法务批准仍属 REL-001/002 |
| 评价 | L0–L3、平局、可接受区间、来源标签 | 双人 Gold/MOS/盲评未生成 |
| 产品壳 | 本地 Automatic Edit / Creative Discovery、审核、Range 视频、远程 token/Host 防护 | 非移动端、非商业云产品 |

`AGENT-001` 的 9/9 真实 Codex 自然语言 trial 有效，但 NLE 宿主仍是 `UNCHECKED`。`EVAL-001`、`PERF-001/002`、`GPU-001`、`NLE-001`、`COST-001`、`DISC-003`、`USER-001/002`、`REL-001/002` 未因代码合并或测试增加转为通过。合并后的准确测试数量以最终全量回归和新环境安装回执为准，不沿用合并前任一分支的计数。

### 9.1 真实完整素材端到端（2026-12-07）

| 品牌 | Job | 源帧与时长 | 状态 | 交付与 Gate |
|---|---|---|---|---|
| DJI Osmo 360 II | `job_1813c3504e884c03` | 585 帧 / 23.4s | DELIVERED | 3 shots；Reel 2.4s；MAE 1.756 / 2.026 / 2.085；Technical / Visual Parity / Perceptual PASS |
| Insta360 X5 | `job_e004a03176fd4abb` | 611 帧 / 24.44s | DELIVERED | 3 shots；Reel 2.2s；MAE 1.804 / 2.079 / 1.815；Technical / Visual Parity / Perceptual PASS |

两次运行均为 `full_source_coverage=true`、`source_unchanged=true`、`h264_videotoolbox`，并生成 UEP、Proof Bundle、Premiere XML、Resolve OTIO 和 Review HTML。`editorial_qa` 与 `host_verification` 仍为 `UNCHECKED`。Reel 只有 2.4s / 2.2s 可用内容，未用补帧或重复镜头凑到 6s。这是 23–24 秒真实素材证据，不能外推为 10 分钟或 1 小时长素材能力。

最终源码回归（2026-12-07）：**UEP 229 passed、Agent 306 passed**。全新非 editable wheel 环境：**UEP 229 passed、Agent 306 passed**。wheel 哈希、真实素材 Job 与四层 Gate 见 `docs/release-v1.5.2.md` 的发布回执，不沿用合并前计数。

## 10. v1.6.0–v1.7.0 本地状态（2026-12-09）

v1.6.0–v1.7.0 在 v1.5.2 主链路上增加了四类本地能力，不改变外部 Gate：

| 能力 | 本地实现 | 边界 |
|---|---|---|
| 定点修复 | `repair-shots` 从 checkpoint 找失败 Shot，或强制指定已选 Shot；新版本交付，复用未变化 Shot | 不改变编辑选择；修复不完整保留旧交付 |
| 进程中断恢复 | RUNNING 且 owner 进程消失时标记 `INTERRUPTED`；`--recovery` 只读，`--recover` 显式 resume/repair/blocked/wait | 不是质量验收；真实 kill -9 during render 未单独演练 |
| 镜头偏好 | `learn-camera` 从 ≥2 个已交付、已审核 Edit job 统计人工确认动作；`--save` 写本地具名画像 | 不是训练数据、不是审美判决；DATA-001 仍 NOT_RELEASED |
| 家族任务投影 | `job --task-result` / MCP `get_job(task_result=True)` 输出 `ovo.task-result/1` | `partial_result` 是业务验收未记录，不是产物不完整 |

本轮新增测试覆盖 camera profile 生命周期、learn-camera 投票/平局、repair 多点失败与强制 ID、recovery 状态、CLI/MCP 新工具、task-result 状态矩阵和本地 schema 镜像。当前 editable 回归为 UEP 229 passed、Vidovo 357 passed；准确 wheel 哈希、全新安装和 doctor 回执见 `docs/evidence/v1.7.0-validation.json`。

已知边界见 `docs/vidovo-v17-known-issues.md`。`EVAL-001`、`EVAL-002`、`EVAL-003`、`ACTIVE-001` 剩余项、`COST-001`、`PERF-001/002`、`GPU-001`、`NLE-001`、`REL-001/002`、`DISC-003`、`USER-001/002`、`DATA-001` 均未因本轮本地功能转为通过。
