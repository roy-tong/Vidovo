# OVO Lab · Vidovo

**拍一次，拥有多个摄影机位。AI 帮你找到精彩瞬间，你决定镜头怎么看。**

**Shoot once, get multiple camera angles. AI finds the moments worth keeping; you decide how the camera sees them.**

[OVO Lab 统一官网](https://roy-tong.github.io/ovo/) · [X @elliwoodtong](https://x.com/elliwoodtong) · [OVO Discord](https://discord.gg/UqrM8MCXb) · [MIT License](LICENSE)

---

## 1. 一段全景素材，自动生成多个可切换机位

<p align="center">
  <img src="assets/launch/vidovo-multi-angle-workflow.svg" alt="Vidovo Multi-Angle AI Spatial Cinematography Workflow" width="900">
</p>

Vidovo 把全景与平面视频剪辑拆成三层，其中 **AI 摄影与多机位选择** 是核心差异化能力：

| 层级 | 用户价值 | 战略位置 |
| --- | --- | --- |
| **AI 找片** | 从大量素材中找到值得保留的高光瞬间与弯道/动作事件 | 用户入口 |
| **AI 摄影** | 自动构图、主体跟拍、多机位同步对比选择、平滑运镜与地平线保护 | **核心差异化** |
| **UEP 工程交付** | 局部修改只重渲变化镜头，导出 MP4 及 CapCut / Premiere / Resolve 可编辑工程 | 技术壁垒 |

## 2. 同一瞬间比较多个有证据支持的机位，只重渲修改的镜头

每个高光事件默认生成主体跟拍与同方向宽景；原始观测支持时，再增加道路 POV、环境方向或动态揭示，不为凑足数量虚构观察方向：

- **主体跟拍（Rider / Subject Follow）**：优先保留主体与关键动作，稳定跟随并避免无意义旋转。
- **第一人称道路（First-Person Road POV）**：面向已观测的前方道路与弯道走势，地平线水平锁定。
- **第三人称环境（Third-Person Environment）**：更宽视野交代人物与环境尺度。
- **动态拉远揭示（Dynamic Pull-Back Reveal）**：从主体出发平滑拉远，揭示已有观测证据的空间方向。

同一镜头意图可以保留多个 Take 版本；时间线 Clip 固定使用指定版本。你可以 dry-run 比较修改、锁定满意镜头、撤销或恢复分支，未锁定且未受影响的镜头保持原渲染哈希。

打开本地审片页 `http://127.0.0.1:8765/highlight` 后，可以：
1. 点击 **生成多机位同步预览**，在浏览器里同步播放与拖动进度条对比多个机位；
2. 点击任意机位卡片切换该瞬间的首选机位（支持“单看所选机位 / 返回多机位对照”）；
3. 点击 **保存并仅重渲修改镜头**，未修改镜头按内容哈希直接复用（SHA-256 不变），只重渲修改过的镜头并更新成片与 NLE 工程。

## 3. 一条命令完成本地体验（无需上传云端）

### 零相机 30 秒体验（生成合成 360° MP4 + Resolve OTIO + Premiere XML + CapCut 草稿）

```bash
pip install vidovo
vidovo doctor                                          # 本地检查 FFmpeg / VideoToolbox 与相机后端
uep synthetic ./vidovo-demo --targets resolve,premiere # 生成合成 360° MP4 + Resolve OTIO + Premiere XML
uep project convert ./vidovo-demo --target capcut --output ./capcut-draft --allow-bake --allow-partial
```

源码目录下可直接一步跑完：

```bash
python3 examples/quickstart_30s.py --out /tmp/vidovo-demo
```

### 用真实全景素材体验（支持单文件 `.insv` / `.OSV` / `.360` / `.mp4` / `.mov` 与目录）

```bash
# 骑行示例：跟随骑手并保留弯道（自动识别 cycling + turn 事件与主体偏好）
vidovo edit ./ride.insv --task "跟随骑手，保留最精彩的弯道" --aspect-ratio 9:16 --target-duration-seconds 12 --auto-editorial --uep

# 或只看前方道路（需要素材中存在道路方向观测；无观测时显式报告证据缺口）
vidovo edit ./ride.mp4 --projection panoramic --task "只看前方道路，保留弯道" --aspect-ratio 9:16 --uep

# 启动本地多机位同步审片与局部重渲界面
vidovo serve --host 127.0.0.1 --port 8765
# 浏览器打开 http://127.0.0.1:8765/highlight
```

> **开发源码安装**（Python 3.10+）：
> ```bash
> python3.12 -m venv .venv
> .venv/bin/pip install -e './uep[test]' -e './360-agent[test]'
> .venv/bin/vidovo doctor
> ```
> 第三方 DJI/Insta360 RAW 后端（`OSVTOOL_CLI`、`INSV_STUDIO_CLI`）仅用于本地解码拼接，不包含商业分发授权；`vidovo doctor` 会如实检测本机可用状态。

## 4. CapCut / Premiere / Resolve 可编辑工程交付

Vidovo 默认交付可直接播放的 MP4 成片，同时通过底层 **UEP** 按需输出可继续精剪的工程包（`.uep`、CapCut 草稿、Premiere FCP7 XML、DaVinci Resolve OTIO）：

| 本地实测项 | 真实输入 | 实测结果与限定条件 | 报告 |
| --- | --- | --- | --- |
| **CapCut 9.9.0 真机闭环（macOS）** | 24 帧最小 UEP 工程 → CapCut 草稿 → 导出 1080p `.mov` | **7/7 PASS**（导入/打开/保存/重开/导出/画面/音频），`SSIM 0.99912`、`PSNR 42.716 dB`、音频相关 `0.99632` | [Showcase](docs/showcase-real-footage.md) |
| **5.7K 360° 深跳 E1 烘焙** | 真实 11.1 分钟（2.57 GB）5.7K 录像，`t=600s` | Premiere XML（`11.02s`）与 CapCut（`11.84s`）均 `DELIVERED`，跨次渲染 `SSIM 1.0000` | [Interop Report](docs/interop-real-sample-report.md) |
| **原始全景相机格式** | Insta360 X5（`.insv`）、DJI Osmo 360（`.OSV`）、GoPro（`.360`） | 单文件与目录统一识别配对，支持取消任务时终止后台拼接进程组 | [Showcase](docs/showcase-real-footage.md) |
| **GoPro MAX 真实容器探针** | 4096×1344 HEVC `.360`，29.97 fps，86.45 秒 | `CUBEMAP / CONFIRMED / UNSTITCHED`，可解码与重投影；拼接和成片质量仍单独验收 | [Probe Receipt](docs/evidence/v3/gopro-real-probe.json) |
| **多 NLE 真实工程转换** | 17 份真实工程（含 Resolve 20.3.1 `.drp` 与 6 份 Avid `.aaf`） | **128/128 零崩溃转换**（注：记录为零崩溃转换，不等于全部宿主真机验收）；加密剪映工程诚实返回 `BLOCKED` | [Interop Report](docs/interop-real-sample-report.md) |

> **诚实边界**：当前版本为 **1.24.0 开源工程候选**（`.uep` 包内 `uep_version=0.1.0`）。Premiere / Resolve 桌面真机宿主闭环（`NLE-001`）、物理 1 小时原片全量基准、以及双人真实创作者盲评 Gold Set（`EVAL-001`）仍为待补外部 Gate，未测项均诚实保持 `UNCHECKED`（详见 [外部 Gate 与阻塞状态](docs/vidovo-external-blockers.md)）。

## 5. UEP 架构、基准与开放协议

<p align="center">
  <img src="assets/launch/vidovo-interop-benchmark.svg" alt="Vidovo v1.24.0 Real-Footage and NLE Interop Benchmark" width="840">
</p>

仓库包含两个单向依赖的 Python 包（均采用 **MIT License**，见根目录 [LICENSE](LICENSE)）：

- **`uep/`**（PyPI：`uep`）：确定性空间影像与时间线工程层——OTIO 时间线、L0–L4 投影识别、四元数虚拟相机轨迹、地平线水平修正、流式重投影渲染与多 NLE 互操作。不依赖 `agent360`。
- **`360-agent/`**（PyPI：`vidovo`，CLI：`vidovo` / `360agent`）：AI 理解、摄影意图拆解、全景与平面双引擎高光发现、多机位同步审片、局部增量重渲、本地 Web UI 与 MCP Server。

### 常用命令速查

```bash
# 格式预检与能力矩阵
vidovo formats --json
vidovo formats --check ./clip.insv --json

# 全景高光六层引擎：事件 → 价值 → 视角 → 运镜 → 剪辑 → 审核
vidovo highlight demo --output ./highlight-demo.json
vidovo highlight discover ./graph.json ./signals.json --scene cycling --goal action --edit-goal sports_reel

# 失败镜头局部修复与中断任务恢复
vidovo repair-shots JOB_ID
vidovo job JOB_ID --recovery
vidovo job JOB_ID --recover --action auto

# 从参考成片学习剪辑节奏画像 / 从已审核任务学习运镜偏好
vidovo learn-edit ./reference.mp4 --save my-rhythm
vidovo learn-camera JOB_A JOB_B --owner NAME --save my-camera

# 远程/局域网访问本地 Web UI（必须显式令牌与 allowlist）
export VIDOVO_AUTH_TOKEN='replace-with-a-long-random-token'
vidovo serve --host 0.0.0.0 --port 8765 --allow-remote --public-host studio.local --auth-token-env VIDOVO_AUTH_TOKEN
```

### 深入文档

- [架构决策与 V1.2 冻结边界](docs/vidovo-architecture-decisions.md) · [外部 Gate 与阻塞状态](docs/vidovo-external-blockers.md)
- [摄影规范](docs/cinematography-standard.md) · [高光分类](docs/highlight-taxonomy.md) · [全景高光引擎](docs/panoramic-highlight-engine.md) · [镜头规划](docs/shot-planning-spec.md)
- [评测标准](docs/evaluation-standard.md) · [数据集与对照](docs/benchmark-dataset-spec.md) · [真实素材展示](docs/showcase-real-footage.md) · [NLE 互操作实测报告](docs/interop-real-sample-report.md)
- [IPD 研究与产品战略体系](docs/ipd/README.md) · [90 天 IPD 执行计划](docs/ipd/08-90-day-plan.md)

---

**有 Insta360 / DJI 360° 样片或 OTIO / FCPXML / Resolve `.drp` / Avid `.aaf` 边界工程想测试？** 欢迎 [提交 Issue](https://github.com/roy-tong/Vidovo/issues/new) 或点个 **⭐ Star** 持续关注。

> **开源协议说明**：本仓库自研代码（`vidovo` 与 `uep`）遵循 [MIT License](LICENSE)。FFmpeg、INSV Studio CLI、OpenOSV 等外部工具不随本协议再分发，各自遵循其原始许可条款。
