# OVO Lab · Vidovo

**Deterministic 360° spatial video & NLE timeline compiler (`UEP`: OTIO + Spatial Metadata Spec + NLE Compiler) — Open-Source Engineering Candidate.**

> **30-Second Local Tryout — No 360° Camera Needed (Zero Upload):**
> ```bash
> pip install vidovo
> vidovo doctor                                          # checks FFmpeg/VideoToolbox & codecs locally
> uep synthetic ./vidovo-demo --targets resolve,premiere # renders synthetic 360° MP4 + Resolve OTIO + Premiere XML
> uep project convert ./vidovo-demo --target capcut --output ./capcut-draft --allow-bake --allow-partial
> ```
> Or from a source checkout, run `python3 examples/quickstart_30s.py --out /tmp/vidovo-demo` to build all 4 outputs (MP4, Resolve `.otio`, Premiere `.xml`, CapCut `draft_content.json`) in one step.
> **Status:** Open-source flagship candidate (`vidovo` + `uep` v1.14.0). Live **macOS CapCut 9.9.0** 7-step host round-trip (`SSIM 0.99912 / PSNR 42.72 dB`), **11.1-min 5.7K** deep-seek E1 bake (`11.0s`, `SSIM 1.0000`), and **17 real NLE projects (128/128 zero-crash conversions)** are verified locally ([Real-Footage Showcase](docs/showcase-real-footage.md) · [Full Interop Report](docs/interop-real-sample-report.md)). Real Premiere/Resolve live desktop host validation (`NLE-001`), 1-hour footage benchmarks, and dual-reviewer human Gold Set (`EVAL-001`) remain open external gates — see [External Blockers](docs/vidovo-external-blockers.md).
> **Have a 360° DJI/Insta360 clip or an OTIO / FCPXML / Resolve `.drp` / Avid `.aaf` round-trip edge case?** **[Open an issue](https://github.com/roy-tong/Vidovo/issues/new)** and we will run a free inspect/compile check against `uep` + `vidovo`, or **⭐ Star** to follow progress.

<p align="center">
  <img src="assets/launch/vidovo-interop-benchmark.svg" alt="Vidovo v1.14.0 Real-Footage and NLE Interop Benchmark" width="840">
</p>

### Verified Real-Footage & NLE Interop Highlights (v1.14.0)

| Verification Run | Real Input | Observed Result | Report |
| --- | --- | --- | --- |
| **Live CapCut 9.9.0 Host (macOS)** | Generated UEP → CapCut draft → 1080p `.mov` | **7/7 PASS** (`import/open/save/reopen/export/visual/audio`), `SSIM 0.99912`, `PSNR 42.716 dB`, audio `corr 0.99632` | [Showcase](docs/showcase-real-footage.md) |
| **5.7K 360° Deep-Seek Bake** | Real 11.1-min (`2.57 GB`) 5.7K recording, seek `t=600s` | Premiere XML (`11.02s`) & CapCut (`11.84s`) `DELIVERED`, cross-run `SSIM 1.0000`, `PSNR 100.0` | [Interop Report](docs/interop-real-sample-report.md) |
| **Raw 360° Camera Corpus** | Insta360 X5 (`580 MB .insv`), DJI Osmo 360 (`375 MB .OSV`), Osmo 360 II 10-bit | Full decode + stitch + planar E1 bake `DELIVERED` (`struct/sem/media = PASS`) | [Showcase](docs/showcase-real-footage.md) |
| **Multi-NLE Real Projects** | 17 real projects incl. Resolve 20.3.1 `.drp` (11 tracks / 73 clips) & 6 Avid `.aaf` | **128/128** conversions with zero crashes; encrypted Jianying 9.0/11.9.3 honestly `BLOCKED` | [Interop Report](docs/interop-real-sample-report.md) |

---

Vidovo 是 OVO Lab 的 AI 空间摄影与剪辑产品，基于 UEP（OTIO + Spatial Metadata Spec + NLE Compiler）提供全景素材发现、动态取景、MP4 渲染和可编辑工程交付。当前软件版本为 **1.14.0 工程候选**；`.uep` 包内 `uep_version=0.1.0` 是实验 Schema 版本。


[OVO Lab 统一官网](https://roy-tong.github.io/ovo/) · [X @elliwoodtong](https://x.com/elliwoodtong) · [OVO Discord](https://discord.gg/UqrM8MCXb)

产品统一使用 **OVO Lab · Vidovo**；`360agent`、`agent360`、`360-editing` 和 `360-agent/` 暂作为兼容技术标识保留，不改变两个代码仓库的单向依赖关系。

- [架构决策与 V1.2 冻结边界](docs/vidovo-architecture-decisions.md)
- [当前进展与优化审计](docs/vidovo-progress-review.md)
- [新架构路线与版本工单](docs/vidovo-roadmap-and-backlog.md)
- [v1.5.1 架构收敛计划](docs/superpowers/plans/2026-12-06-vidovo-v151-convergence.md)
- [专业 Discovery 研究与证据](docs/vidovo-professional-discovery-evidence.md)
- [外部 Gate 与阻塞状态](docs/vidovo-external-blockers.md)
- [IPD 研究与产品战略体系](docs/ipd/README.md)
- [90 天 IPD 执行计划](docs/ipd/08-90-day-plan.md)

## 安装

PyPI 发行名：`vidovo`（含 `vidovo` / `360agent` 命令），依赖同版本的 `uep`。

```bash
pip install vidovo==1.14.0
vidovo version
```

也可以从源码安装。要求 Python 3.10 或更高版本。当前 RAW 后端验证环境为 macOS Apple Silicon。源码安装时第三方 DJI/Insta360 后端可保留在项目 `third_party`；wheel/非 editable 安装不在项目根目录，必须用 `OSVTOOL_CLI` 与 `INSV_STUDIO_CLI` 指向实际可执行文件。`vidovo doctor` 会报告解析结果，而不是静态声称后端可用。

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e './uep[test]' -e './360-agent[test]'
```

这些命令是本地源码安装方式，不表示 Homebrew 或独立发行包已经发布。

## 本地检查

```bash
.venv/bin/360agent version
.venv/bin/360agent doctor
.venv/bin/360agent inspect ./samples/camera_raw
```

`doctor` 检查运行目录、依赖、实际 FFmpeg 路径、隐私和分发风险，不会把未执行的原厂软件验收标记为通过。

## IPD 研究与产品决策

`docs/ipd/` 是 Vidovo 的 IPD 研究与产品战略体系，`docs/ipd/repository.json` 是机器可读的研究基线。当前基线为 **G0–G5 全部 `BLOCKED`**：真实用户参与者为 0，G0 缺 5 名用户的 E2 问题证据；工程证据不能替代用户、市场或商业证据。

```bash
# 证据计数、Gate 状态与下一个阻塞点
.venv/bin/vidovo ipd status --repo docs/ipd/repository.json

# 引用、证据等级与决策一致性
.venv/bin/vidovo ipd validate --repo docs/ipd/repository.json

# 机会 → 需求 → 能力 → 工单 → 证据的追溯
.venv/bin/vidovo ipd trace --repo docs/ipd/repository.json

# 单个 Gate；证据不足时退出码为 1
.venv/bin/vidovo ipd gate G0 --repo docs/ipd/repository.json
```

从 [执行摘要](docs/ipd/00-executive-brief.md)、[用户研究](docs/ipd/02-user-needs.md) 和 [90 天计划](docs/ipd/08-90-day-plan.md) 开始。研究的第一个动作是 25 人 VOC 招募与前 5 人访谈，不是新增功能开发。

## 本地产品壳

```bash
# 仅本机访问
.venv/bin/vidovo serve --host 127.0.0.1 --port 8765

# 远程/局域网访问：必须显式 allowlist，并从环境变量读取令牌
export VIDOVO_AUTH_TOKEN='replace-with-a-long-random-token'
.venv/bin/vidovo serve \
  --host 0.0.0.0 --port 8765 \
  --allow-remote \
  --public-host studio.local \
  --auth-token-env VIDOVO_AUTH_TOKEN
```

远程模式必须提供 `--auth-token` 或 `--auth-token-env`；通配绑定 `0.0.0.0/::` 还必须提供至少一个可重复的 `--public-host`，且 Host 只允许 allowlist 中的名称（本机访问同样需要把实际 Host 加入）。所有远程 API 使用 Bearer token 或 `X-Vidovo-Token`。命令行 `--auth-token` 会进入 shell history 和进程参数，优先使用环境变量；远程模式当前是明文 HTTP，只应在受信网络使用，跨网络部署需自行加 TLS 反向代理。页面 remote 模式仅在当前标签页的 `sessionStorage` 保存令牌，远程视频/下载通过浏览器内存缓冲，默认单文件上限 256 MB。

## 剪辑与工程交付

```bash
# 独立镜头与合集
.venv/bin/360agent edit ./samples/camera_raw

# 竖屏独立镜头，不生成合集
.venv/bin/360agent edit ./samples/camera_raw --aspect-ratio 9:16 --no-reel

# 同时生成 UEP、Premiere FCP7 XML、Resolve OTIO 和 Proof Bundle
.venv/bin/360agent edit ./samples/camera_raw --uep
```

已有单目 2:1 等距柱状 MP4/MOV 可直接传给 `vidovo edit`。为场景和事件提供已标注区间、评分、可见性证据和朝向时，任务可使用事件分级和按画幅取景。

```bash
.venv/bin/vidovo editorial-schema input > editorial-input.schema.json
.venv/bin/vidovo edit ./sphere.mp4 --editorial-input ./events.json --task "旅行景观揭示" --aspect-ratio 9:16
.venv/bin/vidovo edit ./sphere.mp4 --auto-editorial --mode discovery --task "制作运动集锦" --multi-shot
.venv/bin/vidovo benchmark-init-pilot ./pilot-56-scaffold.json
.venv/bin/vidovo benchmark-review ./frozen-run.json --markdown ./review-report.md

# 全景高光六层引擎：事件 → 价值 → 视角 → 运镜 → 剪辑 → 审核
.venv/bin/vidovo highlight demo --output ./highlight-demo.json
.venv/bin/vidovo highlight discover ./graph.json ./signals.json \
  --scene ski --goal action --goal achievement --edit-goal sports_reel \
  --target-duration-seconds 30 --source-width 5760 --source-height 2880
```

[摄影规范](docs/cinematography-standard.md) · [高光分类](docs/highlight-taxonomy.md) · [全景高光引擎](docs/panoramic-highlight-engine.md) · [镜头规划](docs/shot-planning-spec.md) · [评测标准](docs/evaluation-standard.md) · [数据集与对照](docs/benchmark-dataset-spec.md)

默认 Edit 处理完整素材，按 Segment 分析并支持 checkpoint 恢复；自动选择保持 `INFERRED`，人工审核后才标记 `HUMAN_VERIFIED`。Edit job 的候选审查会创建新工程版本，只复用未变化的 Shot，并只重渲新选或修改的 Shot；Creative Discovery 按 ADR 只保存候选，不自动触发渲染。

专业 Discovery 的 CandidateReview 使用四级查询相关性、显式拒绝原因和 nDCG@k；Shot Plan 可生成独立 Review HTML。Edit / Stream / RAW 缓存同时记录编码器参数和 FFmpeg executable/version/SHA-256，编码默认在 macOS 使用 VideoToolbox、其他平台使用 libx264。Codex CLI VLM 是显式云 Provider，默认不上传，调用前需要帧级授权、Job 预算和脱敏审计。

### v1.6–v1.7 修复、恢复与偏好

```bash
# 修复 checkpoint 中失败的 Shot；也可显式指定已选 Shot ID
.venv/bin/vidovo repair-shots JOB_ID
.venv/bin/vidovo repair-shots JOB_ID SHOT_ID

# 进程中断后的只读检查与显式恢复
.venv/bin/vidovo job JOB_ID --recovery
.venv/bin/vidovo job JOB_ID --recover --action auto

# 从至少两个已交付、已审核的 Edit job 学习镜头动作，并保存为本地画像
.venv/bin/vidovo learn-camera JOB_A JOB_B --owner NAME --save my-profile
.venv/bin/vidovo edit ./samples/camera_raw --camera-profile my-profile

# 查看、读取、删除本地画像
.venv/bin/vidovo camera-profiles
.venv/bin/vidovo camera-profile my-profile
.venv/bin/vidovo camera-profile my-profile --delete

# 家族任务结果投影（只读）
.venv/bin/vidovo job JOB_ID --task-result
```

`repair-shots` 只重建目标 Shot，未变化且 hash 有效的 Shot 复用；修复不完整时保留上一版交付。`learn-camera` 只统计人工选中且 `HUMAN_VERIFIED` 的镜头动作；当前任务的显式镜头指令优先于画像。画像保存在 `VIDOVO_HOME` 或 `~/.vidovo`，本地私有、可删除，不上传、不训练。`task-result` 的 `partial_result` 表示“产物已生成但业务验收未记录”，不是产物不完整。契约见 `docs/vidovo-task-result-contract.md`，画像治理见 `docs/vidovo-camera-profile-governance.md`，已知边界见 `docs/vidovo-v17-known-issues.md`。

任务产物默认写入 `.agent-runtime`，可通过 `AGENT360_RUNTIME_DIR` 修改。Technical QA、真实视觉 Parity、客观 Perceptual QA 与 Editorial QA 分开记录；Editorial QA 在缺少人工评价时保持 `UNCHECKED`。

## 工程回读与重新取景

```bash
.venv/bin/uep readback /path/to/project.uep \
  --target premiere --input /path/to/modified.xml
.venv/bin/uep readback /path/to/project.uep \
  --target premiere --input /path/to/modified.xml --apply
.venv/bin/uep reframe /path/to/project.uep SHOT_ID \
  --camera /path/to/camera.json
```

先检查回读报告，再使用 `--apply`。支持基于现有 Shot ID 的删除、移动和裁剪；无法映射的新增剪辑会报告冲突。重新取景会创建新的相机和 RenderRecipe 身份，不修改其他镜头。

## 工程互操作（Interop）

`uep project` / `vidovo project` 提供六层剪辑工程互操作：Forensics、Codec、Native Adapter、UEP Canonical Model、Translation 和 Validation。默认严格损失策略；`APPROXIMATED`、`BAKED`、`DROPPED` 必须显式允许。加密或受保护工程返回 `BLOCKED`，不提供解密或绕过访问控制。

```bash
# 识别工程容器、编码、压缩、保护状态与版本
.venv/bin/uep project inspect ./samples/projects/basic_cut.prproj

# 解析为统一 UEP Canonical Project
.venv/bin/uep project analyze ./samples/projects/basic_cut.prproj --output ./canonical.json

# 能力矩阵与目标软件支持
.venv/bin/uep project adapters
.venv/bin/uep project capabilities premiere
.venv/bin/uep project matrix

# 跨软件转换（示例：Premiere 工程 → FCP7 XML 包）
.venv/bin/uep project convert ./samples/projects/basic_cut.prproj \
  --target premiere --format fcp7_xml --output ./artifacts/interop-package \
  --allow-approximate

# 验证结构、语义、素材和宿主回执
.venv/bin/uep project validate ./samples/projects/basic_cut.prproj \
  ./artifacts/interop-package/project.xml --application fcp7-xml

# 工程差异与回读
.venv/bin/uep project diff ./source_project ./translated_project
.venv/bin/uep project readback ./source_project --target premiere --input ./modified.xml
```

生成工程不等于宿主核验，也不等于编辑验收。`translation-receipt` 中 `host_validation`、`visual_parity` 和 `audio_parity` 在缺少真实证据时保持 `UNCHECKED`。架构与外部 Gate 见 [工程互操作引擎](docs/project-interop-engine.md)，全部源/目标组合见 [转换矩阵](docs/interop-conversion-matrix.md)，完成度审计见 [Readiness Review](docs/interop-readiness-review.md)；契约见 `uep/specs/interchange/`，合成样本见 `uep/fixtures/interchange/`。

## Codex Skill 与 MCP

```bash
.venv/bin/360agent install-skill codex --destination ./artifacts/codex-skills
.venv/bin/360agent mcp
```

项目内安装不等于全局 Codex 注册或真实 Codex 自然语言验收。

## 回归测试

两个仓库需分别运行，避免同名测试模块冲突：

```bash
.venv/bin/python -m pytest uep/tests
.venv/bin/python -m pytest 360-agent/tests
```

## 发布边界

- Premiere、Resolve 和 Final Cut 的宿主内验收仍为 `UNCHECKED`，除非存在对应真实软件回执。
- 不支持任意 NLE 工程的无损三方合并。
- VLM 未配置时返回 `UNAVAILABLE`，视觉变化、传感器运动和颜色轨迹不是语义事件标签。Codex CLI 是显式云 Provider，必须有帧级授权、预算和审计路径。
- 受控 FFmpeg 9.0.3 LGPL-only 构建脚本与许可证据在 `tools/ffmpeg/`、`docs/evidence/professional-discovery/`；构建成功不等于正式发布批准。
- FFmpeg 与 INSV Studio 的实际分发模式、对应源码提供和法务决定必须单独审计；本地可运行不代表获得商业分发授权。
- 真实 NLE 宿主、10 分钟/1 小时素材、GPU 对照、双人 Gold/MOS、真实用户与商业付费仍未验证。
