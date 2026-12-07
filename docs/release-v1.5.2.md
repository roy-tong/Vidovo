# OVO Lab · Vidovo v1.5.2

v1.5.2 是工程候选，不是商业发布。它把 v1.5.0 的两套剪辑链路收敛为默认空间 Edit 主链路，并补齐审核重渲染、真实视觉 QA、缓存恢复、运镜约束、评价合同、主动感知执行边界和本地双模式产品壳。

## 本版本

- 继承 v1.5.1 的 PyPI 打包：发行名 `vidovo`，`uep` 与 `vidovo` 同版本；tag 必须指向 `main`，由 `.github/workflows/release.yml` 构建并发布。
- 默认 `edit` 使用完整 RAW、分段分析、checkpoint、Spatial Graph、ShotPlanV2、确定性轨迹和 UEP 统一交付，不再固定 50 帧或默认全选候选。
- Technical QA、Visual Parity、Perceptual QA、Editorial QA 分离；MP4 Visual Parity 来自源视频重投影与实际输出抽帧 MAE。
- 候选审核变更有版本：旧工程与 Reel 保留，新版本只复用未变化 Shot，只重渲新选或修改 Shot。
- 重取景、渲染和审核版本采用临时输出、QA、原子替换与故障回滚，失败不破坏旧交付。
- 运镜速度、地平线、主体完整率、运动留白与多方案排序进入确定性约束；无法证明连续速度上限时保守拒绝。
- Signal / Candidate / Highlight 分离，自动选择保持 `INFERRED`；人工决策才标记 `HUMAN_VERIFIED`。
- 全局 `review_id` 隔离多资产候选；Task/偏好进入结构化意图，未支持的事件请求明确保留为未验证能力。
- 主动感知证据有界，模型调用在 Job 内共享、调用前扣减；云授权依据 Provider 实际位置并写脱敏审计。主动感知包装器已有真实 Codex Provider 与测试，但默认 Edit 仍不会自动触发语义主动感知，不能把包装器实现当作自动理解能力已验收。
- 评价模型支持更好/相同/更差统计、平局、参考结果区间与 L0–L3 产品 Gate；无真实数据保持 `UNCHECKED`。
- 新增 `vidovo serve` 本地双模式产品壳：Automatic Edit 与 Creative Discovery；默认仅 loopback，远程需显式 Host allowlist 与令牌。
- Skill 从安装包资源读取，不再依赖源码仓库 cwd。
- 合并专业 Discovery 分支：查询相关性、显式四级 CandidateReview、nDCG@k、拒因统计、Shot Plan Review HTML、真实 Codex CLI VLM/主动感知 Provider、L0–L3 产品 Gate 与预注册用户研究协议。
- 编码路径改用平台默认 VideoToolbox / libx264，并由 `VIDOVO_VIDEO_CODEC` 显式覆盖；OpenOSV RAW 使用帧序列交给受控 FFmpeg 编码，缓存身份覆盖编码器参数、FFmpeg 版本与二进制哈希。
- 提供 FFmpeg 9.0.3 LGPL-only 的可复现构建脚本与许可证据；技术构建不等于法务或发布批准。
- 全局 Codex 自然语言验收为 9/9（Discovery、Shot Plan、只读冲突回读各 3 次），此前 3 次均未干净通过（0/3）的首轮失败保留；真实 NLE 宿主仍为 `UNCHECKED`。
- 真实 OpenAI 帧级 VLM smoke 与 stop/request_more 已记录，直接 provider abstain、真实 Gold A–E、货币成本仍未完成。

## 验证

验证状态以本次任务实际回执为准：

- 开发工作区：UEP 229 项、Agent 306 项测试通过（最终回归，`0 failed`）。
- 全新环境安装、wheel 资源、真实双品牌完整素材编辑与视觉 Gate 的结果记录在下方“发布回执”，未执行的项不会写成 PASS。
- NLE 宿主、真实 VLM、真实 Gold Set/MOS、10 分钟/1 小时素材、GPU、原厂 Studio、许可证、真实用户和商业验证仍为外部 Gate。

## 兼容与边界

- UEP 与 Vidovo 的单向依赖不变：UEP 不导入 Vidovo 业务模型。
- MP4 仍是默认交付，UEP/NLE/Proof 为按需专业交付。
- 默认 Edit 与 Creative Discovery 共享底层能力，但 Discovery 只推荐和保存选择，不自动渲染。
- 本地产品壳不是云服务；远程模式是受信网络工具，token 仍通过明文 HTTP 传输，需自行配置 TLS 反向代理。
- 真实 VLM 未配置时返回 `UNAVAILABLE`，颜色、视觉变化、传感器和测试 Provider 输出不被包装成语义理解。
- 审核产生新版本时，Job 的 `artifacts` 指向最新版本；旧版本工程、Reel 和回执保留在 Job workspace 的 `versions/vN`，不在 Job API 中重复暴露为当前 artifacts。
- 手工新增或修改 Shot Plan 的预算与排序会走后续 clamp，不保证与默认 Edit 的 intent-aware 初始排序完全一致；这仍是本地已知边界。
- 本轮真实素材端到端为 23–24 秒；10 分钟、1 小时和真实用户素材未验证。

## 发布回执

### 1. 本地测试与全新安装

| 环境 | UEP | Agent | 结果 |
|---|---|---|---|
| 开发工作区（editable，Python 3.12.14） | 229 passed | 306 passed | PASS |
| 全新非 editable wheel 环境（Python 3.12.14） | 229 passed | 306 passed | PASS |

- 开发工作区命令：`PYTHONPATH="$PWD/uep/src" .venv312/bin/python -m pytest uep`；`PYTHONPATH="$PWD/uep/src:$PWD/360-agent/src" .venv312/bin/python -m pytest 360-agent`。
- 非 editable 环境命令：`env -u PYTHONPATH artifacts/v152-install/venv/bin/python -m pytest uep`；同一 Python 运行 `360-agent` 测试。
- 本地 macOS 构建的 wheel 通过 `twine check`：`uep-1.5.2-py3-none-any.whl` SHA-256 `f91c91471139b7a48cb3b2ba072c413e6b60a056ff1c31686cdf1e76a29dcb6d`；`vidovo-1.5.2-py3-none-any.whl` SHA-256 `29d50ab23c144a9eabb9ed02952727b555689d318b413baf720ac6b8c642aea1`。GitHub Release 的 CI 构建资产 SHA-256：`uep` `083c6426a521b8d99e393f0bdc8b6769e21dc53e35a9b408b9cf3e994475eae0`，`vidovo` `785cfb1e786ec12a5ef5a23048ef9117c8cd8e6b8fcd3e563a57fb44005f2bcd`。
- 非 editable 安装后 `360agent version` 返回 `1.5.2`，`doctor` 返回 `READY_FOR_LOCAL_VALIDATION`；`static/index.html`、`resources/360-editing/SKILL.md`、`references/follow-shot.md` 均从安装包读取并可安装。

### 2. 真实完整素材端到端

| 品牌 | Job | 源帧与时长 | 状态 | 交付与 Gate |
|---|---|---|---|---|
| DJI Osmo 360 II | `job_1813c3504e884c03` | 585 帧 / 23.4s | DELIVERED | 3 shots；Reel 2.4s；Visual MAE 1.756 / 2.026 / 2.085；Technical / Visual Parity / Perceptual PASS |
| Insta360 X5 | `job_e004a03176fd4abb` | 611 帧 / 24.44s | DELIVERED | 3 shots；Reel 2.2s；Visual MAE 1.804 / 2.079 / 1.815；Technical / Visual Parity / Perceptual PASS；`sphere_frames` 已清理 |

两次运行均满足 `full_source_coverage=true`、`source_unchanged=true`、`h264_videotoolbox`，并生成 `highlight_reel.mp4`、UEP 工程、Proof Bundle、Premiere XML、Resolve OTIO、`shot_media_map.json` 和 Review HTML。`editorial_qa` 与 `host_verification` 仍为 `UNCHECKED`。Reel 只有 2.4s / 2.2s 可用内容，未补帧或重复镜头凑到 6s 目标。这是 23–24 秒真实素材证据，不能外推为 10 分钟或 1 小时能力。

### 3. 外部 Gate（仍未完成）

- `EVAL-001` / `EVAL-002` / `EVAL-003`：双人独立 Gold Set、真人 MOS、竞品盲测和真实 Planning Benchmark 未完成。
- `ACTIVE-001` / `COST-001`：直接 provider abstain、真实 Gold A–E、货币成本与账单证据未完成；真实 Codex 9/9 仅覆盖集成 trial。
- `PERF-001` / `PERF-002`：10 分钟与 1 小时素材未执行。
- `GPU-001`：GPU 与 Insta360 Studio 原厂对照未执行。
- `NLE-001`：Premiere / Resolve 真实宿主未打开验收；文件级 XML/OTIO 回读不等于宿主通过。
- `REL-001` / `REL-002`：分发模式、法务批准、升级回滚和正式发布许可未完成；LGPL 技术构建不等于法务批准。
- `USER-001` / `USER-002` / `DATA-001`：真实参与者为 0，商业指标未决策，数据集未发布。

### 4. 历史失败与修复

- 真实双品牌合并尝试保留三次失败历史：受控 FFmpeg 相对路径错误、INSV Timing 解析错误、INSV 612 帧探测与实际 611 sample 不一致导致末帧越界；最终改为逐品牌独立任务，并修正帧数解析。
- 2026-12-06 早期 AGENT-001 首轮 3 次均未干净通过（0/3）；后续全局注册后的 9/9 是独立复跑，不改写早期失败。
- 早期 fixed 50 帧、全部候选 SELECTED、MP4 Technical QA 冒充 Visual Parity 等实现均已被当前主链路或分层 Gate 替代。
