# Vidovo V1.2–V1.5 外部依赖与阻塞证据

日期：2026-12-13（初稿 2026-12-06）
原则：代码和合成/真实短片验证可以完成，但以下外部验收不能用模拟结果替代。

| 外部依赖 | 当前证据 | 受影响工单 | 解除条件 |
|---|---|---|---|
| 授权 10 分钟真实素材 | 当前只有短垂直切片；性能回执明确不外推 | PERF-001 | 提供素材并完成冷/热缓存 Benchmark |
| 授权 1 小时真实素材 | 分段/恢复代码测试通过，但没有小时级实测 | PERF-002 | 提供素材，记录耗时、内存、磁盘、模型调用和恢复 |
| 双人独立真实标注 | Schema 和标注规范已完成，尚无两名 reviewer 的真实 Gold Set | EVAL-001、EVAL-002、EVAL-003、DISC-003 | 双人独立标注、分歧解决、盲评与原始记录 |
| 真实 VLM Provider 与授权 | 已实现 Codex CLI 适配器并完成 OpenAI `gpt-6.2-sol` 派生视口帧真实小样本；观察到真实 stop/request_more，直接 provider abstain 未自然出现；EVAL-002 仍缺真实 Gold，COST-001 仍缺价格证据 | ACTIVE-001、EVAL-002、COST-001 的实测成本 | 保留任务级授权与调用回执；如需直接 abstain 须自然观察；A–E 需真实 Gold，货币成本需真实价格/账单 |
| Premiere / Resolve 宿主 | `/Applications` 未检测到应用；只有 OTIO/XML 文件级回读。CapCut 9.9.0 仅在 24 帧、约 1 秒的最小工程上完成打开/保存/重开/导出 7/7；复杂原生工程未覆盖 | NLE-001、ROUND-002 的宿主部分 | 在指定版本/OS 上执行真实打开、编辑、保存和回读；复杂工程按格式与特性分别验收 |
| 全局 Codex 注册 | 已在授权全局目录安装 Skill 并注册 Vidovo MCP；Discovery、Shot Plan、只读冲突回读各 3 次真实 Codex 自然语言 trial 全部通过（9/9） | AGENT-001 | 已验证；NLE 宿主仍单独由 NLE-001 管理 |
| GPU 与原厂 Studio 对照 | CPU 有实测；GPU/Studio 标记 UNCHECKED | GPU-001 | 在受支持硬件上完成画质、吞吐、显存和功耗对照 |
| 分发许可证 | FFmpeg GPL 二进制技术问题已由受控 LGPL-only 构建解决；FFmpeg/INSV Studio 的实际发行模式与正式法务/所有者决定尚未完成 | REL-001、REL-002 | 审查受控构建证据，完成实际发布包源码提供、后端分发与隐私审计 |
| 真实用户和商业验证 | 未开展用户测试，无付费或复用结论 | USER-001、USER-002、REL-002 | 封闭测试后预注册指标并扩大测试 |

## 不得作出的结论

- 不把短任务耗时换算成小时级处理成本。
- 不把测试 Provider 返回的语义判断当成真实 VLM 结果。
- 不把 OTIO/XML 文件回读当成 NLE 宿主 G4。
- 不把项目内 Skill 复制当成全局 Codex 注册。
- 不把源码安装和测试通过当成商业发布许可。
- 不把候选或模型推断当成人工确认的高光事件。

## 2026-12-13 实机与互操作补记

- CapCut 9.9.0：24 帧、约 1 秒的最小工程完成注册、打开、保存、重启重开、回读与 1080p 导出（7/7）。这是最小链路验证，不外推到复杂工程全面兼容。
- 128 次跨软件转换均使用 `--allow-approximate --allow-bake`，0 次进程崩溃。零崩溃证明执行稳定性，不证明无损转换；16 个可分析样本中，每个目标软件完整交付 4–5 个、部分交付 11 个，另有 1 个目标被加密工程阻断。
- DaVinci Resolve 20.3.1 真实工程解析出 11 条轨道、73 个片段、13 个媒体资产；6 份真实 AAF 样本完成解析；Insta360 X5 与 DJI Osmo 360 真实素材完成重投影交付。
- 仍未解除：Premiere / Resolve 宿主级编辑、保存和回读；真实 10 分钟/1 小时素材性能；双人独立 Gold Set；GPU 与原厂 Studio 对照；分发许可与真实用户商业验证。

## Task 1–11 本地执行补记（2026-12-06）

AGENT-001A、DISC-003A、DISC-003B 仅本地研发 Done。当前可合并证据索引为 `docs/evidence/professional-discovery/README.md`；此前干净非 editable 修复前基线为 UEP 98 + Agent 89 = 187 项通过，包资源/doctor 修复与隐私事实已汇总到 `docs/evidence/professional-discovery/validation-summary.json`；兼容性修复阶段的回归为 UEP 124 + Agent 127 = 251 项通过，见 `docs/evidence/professional-discovery/final-compatibility-validation.json`；此前的修复前与中间阶段计数保留为历史基线，最终 v1.5.1 全量与安装回执见 `docs/release-v1.5.2.md`。真实 23.4 秒 DJI 运行的归一化相对路径、哈希和实测值见 `docs/evidence/professional-discovery/short-dji-run.json`；原始日志和回执仍保留在 `artifacts/performance/short-dji-runtime-2/`，仅作本地支持证据。这些结果不解除下表任何外部 Gate。

| 外部 Gate / 阻塞 | 当前状态与解除条件 | 回执路径 |
|---|---|---|
| EVAL-001 | **Blocked**；需两名实际独立 reviewer、授权真实素材、原始标注、分歧解决、覆盖确认和验证后的 real-Gold manifest。 | `uep/benchmark/eval_001_real_gold_receipt.json` |
| ACTIVE-001 / EVAL-002 / COST-001 | **Partial / Blocked**；真实 OpenAI `gpt-6.2-sol` 派生帧 smoke 已通过，实测 5 次成功调用的 Token/延迟，真实 stop/request_more 已观察；直接 provider abstain 未自然出现。EVAL-002 仍被真实 Gold Set 阻塞，COST-001 仍被实际价格/账单及端到端单位成本输入阻塞。 | `uep/benchmark/active_001_real_provider_receipt.json`；`uep/benchmark/eval_002_perception_receipt.json`；`uep/benchmark/cost_001_real_cost_receipt.json`；`docs/evidence/professional-discovery/codex-cli-real-provider.json` |
| EVAL-003 | **Blocked**；需先通过 EVAL-001/002，再冻结真实 A–E 输出、人工最佳视角并执行随机化真人盲评；无 MOS/成对结果。 | `docs/evidence/professional-discovery/external-gates.md`；`uep/benchmark/eval_003_shot_planning_receipt.json` |
| PERF-001 | **Blocked**；23.4 秒短片已实测，但 10 分钟授权输入、冷/热缓存运行和输出一致性仍缺失，不外推。 | `docs/evidence/professional-discovery/short-dji-run.json`；`uep/benchmark/perf_001_real_10min_receipt.json`；本地原始回执 `artifacts/performance/short-dji-runtime-2/short-performance-receipt.json` |
| PERF-002 | **Blocked**；需授权 1 小时素材的完成、取消、恢复、磁盘、内存、模型调用和成本实测。 | `uep/benchmark/perf_002_real_1hour_receipt.json` |
| GPU-001 | **P1 / Blocked**；需受支持 GPU 和原厂 Studio 的画质、吞吐、显存、功耗对照；不得宣称对应 GPU 已验证。 | `uep/benchmark/gpu_001_backend_receipt.json` |
| NLE-001（含 ROUND-002 宿主范围） | **Partial / Blocked**；CapCut 9.9.0 最小工程实机链路已通过（24 帧、约 1 秒，7/7），复杂原生工程未覆盖；Premiere / Resolve 仍未在真实宿主完成打开、编辑、保存和受限回读。文件级 XML/OTIO 不算宿主通过。 | `docs/showcase-real-footage.md`；`docs/interop-real-sample-report.md`；`docs/evidence/professional-discovery/external-gates.md`；本地原始回执 `artifacts/discovery/nle_001_host_matrix_receipt.json` |
| AGENT-001 | **Done（9/9）**；全局 Skill 与 Vidovo MCP 已注册，Discovery、Shot Plan、只读冲突回读各 3 次真实自然语言 trial 的首轮全成功。此前 0/3 的失败实验与直接 stdio workaround 保留在历史回执中，未覆盖。文件级回读不代表 NLE 宿主通过。 | `docs/evidence/professional-discovery/agent-001-discovery-trusted-trials.json`；`agent-001-shot-plan-fixed-trials.json`；`agent-001-readback-trials.json` |
| REL-001 | **Blocked / REVIEW_REQUIRED**；本地安装回归已通过，FFmpeg GPL 二进制的来源/对应源码技术问题已由受控 FFmpeg 9.0.3 LGPL-only 构建解决，真实 OpenOSV RAW Discovery 已使用 h264_videotoolbox 交付，并通过 228 项完整回归。PERF-002、实际发布包源码提供、FFmpeg/INSV 分发模式和正式 owner/legal 决定仍未完成。 | `docs/evidence/professional-discovery/ffmpeg-lgpl-build.md`；`docs/evidence/professional-discovery/openosv-controlled-ffmpeg-run.json`；`docs/evidence/professional-discovery/validation-summary.json`；`docs/evidence/professional-discovery/external-gates.md`；本地原始回执 `artifacts/discovery/rel_001_release_receipt.json` |
| DISC-003 / USER-001 | **Blocked**；实际参与者为 0，三组任务 NOT_RUN。需五名目标创作者、授权素材、手动 baseline、全部指定首次尝试/重试原始记录及结果核验。 | `docs/evidence/professional-discovery/user-research-protocol.md`；`docs/evidence/professional-discovery/external-gates.md`；本地原始回执 `artifacts/discovery/user-001/summary-receipt.json` |
| USER-002 | **Blocked / NOT_MADE**；无指标结果或 Go/商业验证。需 USER-001、必需工程 Gate、商业约束和干系人签字，在扩大测试前冻结九项数值门槛，且禁止事后改线。 | `docs/evidence/professional-discovery/README.md`；`docs/vidovo-v20-preregistered-validation.md`；仅本地支持证据（ignored）：`artifacts/discovery/user-002/gate-decision.json` |
| DATA-001 | **NOT_RELEASED**；实际用户授权 NOT_OBTAINED。须另获明确授权并先定义范围、撤回、删除、保留期限及偏好/客观质量分离；未选候选不自动作负样本。 | `docs/evidence/professional-discovery/README.md`；`docs/vidovo-v20-preregistered-validation.md`；仅本地支持证据（ignored）：`artifacts/discovery/user-002/gate-decision.json` |
| REL-002 | **Blocked**；USER-002 未通过，真实安装升级和回滚均 NOT_RUN，也无正式发布批准。 | `docs/evidence/professional-discovery/README.md`；`docs/evidence/professional-discovery/external-gates.md`；`docs/vidovo-v20-preregistered-validation.md`；仅本地支持证据（ignored）：`artifacts/discovery/rel_001_release_receipt.json`、`artifacts/discovery/user-002/gate-decision.json` |

## v1.6.0–v1.7.0 补记（2026-12-09）

v1.6.0–v1.7.0 增加定点修复、进程中断恢复、本地镜头偏好画像和 `ovo.task-result/1` 投影。它们只改善本地运维和家族集成，不改变上表任何外部 Gate：

- `repair-shots` 不是 Editorial QA，也不修复感知或镜头规划质量。
- 进程恢复不是渲染断点续传，不声明质量或用户接受。
- `learn-camera` 是本地具名偏好记录，不是 DATA-001 授权、训练数据或商业验证。
- `task-result` 的 `partial_result` 是业务验收未记录，不是验收通过。
- 真实 Gold Set、VLM A–E、10 分钟/1 小时素材、NLE 宿主、GPU、法务和真实用户仍按上表保持 Blocked/Partial/UNCHECKED。

## V3 实测补记（2026-12-18）

- GoPro MAX `GS010350.360` 已完成真实容器探针：4096×1344 HEVC、30000/1001 fps、86.45 秒，识别为 `CUBEMAP / CONFIRMED / UNSTITCHED`，源 SHA-256 为 `85973fcb722643df7d7ec897f3ab1c86ed0d46b6bdb8320d7e8d38a675c9fd31`。证据：`docs/evidence/v3/gopro-real-probe.json`。这只解除“没有真实 GoPro 容器探针”的缺口；EAC 拼接、渲染质量与 Gold 验收仍未完成。
- 非标准有理帧率 `19999000/667299` 的 179 帧整数纳秒时长曾阻断 OTIO 组装；生产时间线、参考渲染和视觉校验已统一使用 `TimeBase.ns_to_frame_rounded`，严格数学转换仍保留 `ns_to_frame_exact`。回归：`uep/tests/test_temporal.py`。
- 本机仍未发现 Premiere / Resolve；CapCut 复杂工程、双人 Gold、真人 MOS、1 小时素材、Windows/NVIDIA GPU 对照、真实用户与分发许可状态不因上述探针或代码回归改变。
