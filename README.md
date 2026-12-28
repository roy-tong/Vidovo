# OVO Lab · Vidovo

**同一个弯道，你想看骑手，还是看前方的路？拍一次，拥有多个摄影机位。**

**Shoot once. Choose your camera later. Open-source 3D spatial cinematography engine + headless multi-NLE compiler (`CLI + MCP + Skill`).**

[OVO Lab 统一官网](https://roy-tong.github.io/ovo/) · [Vidovo 产品页](https://roy-tong.github.io/ovo/vidovo/) · [X @elliwoodtong](https://x.com/elliwoodtong) · [OVO Discord](https://discord.gg/UqrM8MCXb) · [MIT License](LICENSE)

> **OVO Lab 独立创作者开源支线（Independent Creator Track · 工程候选 `v1.25.7`）：** 独立面向全景相机玩家、运动创作者与专业剪辑师演进（`uep` 作为内置无头时间线与空间投影底层引擎随 `vidovo` 一体提供）；已通 CapCut 9.9.0 真机 7/7 验证与真实 360 原片实测；真实 VLM、双人 Gold Set 与 Premiere/Resolve 真机宿主验收仍在进行，不纳入企业增长委托服务列表。

---

## 1. 为 AI Agent 与开发者打造的开源空间视频内核（不做独立封闭 App）

Vidovo **不与宿主 AI 抢大脑，也不做云端黑箱剪辑软件**。你的 **Claude Code / Codex / OpenClaw / Cursor** 就是导演大脑；Vidovo + UEP 提供它们在 2D FFmpeg 之外真正缺失的两块确定性基础设施：

| 独立包 | 定位 | 不可替代的核心能力 |
| --- | --- | --- |
| **`vidovo`** (`CLI + MCP + Skill`) | **3D 空间摄影物理引擎** | 0°–180° 无 IMU 全球面自动校平、`vidovo peek` 零嵌套 API Key 六向透视联系表、多机位同步对比与 `ShotPatch` 单镜事务修改（改一镜只动一镜）、`16:9 + 9:16` 独立空间重构图、`vidovo triage` 脏素材排雷与 Fail-Closed 像素/响度验收 |
| **`uep`** (`pip install uep` / `uvx uep`) | **无头跨 NLE 工程编译器**（视频界的 Pandoc + Git） | 无需打开重型桌面剪辑软件，离线编译与互转 **CapCut 草稿（真机 7/7）/ Premiere XML / DaVinci Resolve OTIO / Avid AAF**、结构化 `diff`、宿主回读三方合并、DJI `.SRT`/EXIF 物理遥测与内容哈希增量重渲 |

<p align="center">
  <img src="assets/launch/vidovo-multi-angle-workflow.svg" alt="Vidovo Multi-Angle AI Spatial Cinematography Workflow" width="900">
</p>

---

## 2. 10 秒零配置接入（CLI / MCP / Skill，原片不出本地）

### 给 Claude Code / Codex / OpenClaw / Cursor 装上「3D 空间眼睛 + 无头 NLE 编译器」

```bash
# 方式 1：零安装直接启动 14 工具 Agent-Native MCP Server（无需在 Vidovo 内配第二套 LLM Key）
VIDOVO_MCP_PROFILE=agent uvx --from vidovo vidovo mcp

# 方式 2：本地安装 CLI + 双技能包（vidovo 空间摄影 + uep-interop 无头跨 NLE 编译）
pip install vidovo
vidovo install-skills ~/.claude/skills
vidovo doctor
```

### 6 条高频原子命令（CLI 与 MCP 1:1 对称）

```bash
# 1. 前置脏素材排雷（A/B/C/REJECT：黑场、闪屏、失焦、过曝、音频爆音、dHash 重复 NG）
vidovo triage ./raw_clips/

# 2. 零嵌套 LLM 空间视觉探针：自动拉平倾斜 360° 挂载并输出 6 向透视联系表给宿主看
vidovo peek ./ride.mp4 --out ./peek

# 3. 提取无人机 .SRT 飞行日志（高度/速度/GPS/云台角）与 EXIF/黄金时刻物理元数据
vidovo telemetry ./drone_flight.mp4

# 4. 一段空间原片同步输出独立构图的 16:9 横屏 + 9:16 竖屏成片
vidovo dual-aspect ./ride.mp4 --out ./dual-out --aspect-ratios 16:9,9:16

# 5. 单镜声明式精确修改（默认 dry-run；只改目标镜头，未动镜头 SHA-256 严格复用）
vidovo patch JOB_ID shot_002 --yaw 36 --hfov 94 --projection panini
vidovo patch JOB_ID shot_002 --yaw 36 --hfov 94 --projection panini --commit

# 6. 一键运行开源可复现 Dirty-to-Cut & Spatial-Bench（40% 确定性代码评分）
vidovo dirty-bench --out /tmp/vidovo-bench
```

### 零相机 30 秒无头 NLE 工程编译体验（没有 360° 相机也能用 `uep`）

```bash
uep synthetic ./vidovo-demo --targets resolve,premiere   # 生成合成 360° MP4 + Resolve OTIO + Premiere XML
uep project convert ./vidovo-demo --target capcut --output ./capcut-draft --allow-bake --allow-partial
uep project diff ./vidovo-demo ./capcut-draft
```

---

## 3. 同一瞬间比较多个有证据支持的机位，改一镜只动一镜

- **0°–180° 全球面自动校平**：即使已拼接 360° MP4 缺失 IMU、相机斜挂在车把/自拍杆上，也先通过全球面天空/地面偶极估计校平地平线再生成候选机位。
- **画面驱动的诚实命名**：无独立观测证据时不把启发式视角伪标为 `OBSERVED` 道路方向；自动过滤构图雷同的冗余视角。
- **严格单镜事务隔离**：`ShotIntent → 不可变 TakeRevision → 固定 ClipInstance`，支持 `CreativeLock` 锁定与 `base_version_id` 冲突保护；修改第 2 镜时，第 1、3 镜保持原有顺序、镜头 ID 与渲染 SHA-256 不变，重复保存零重渲。
- **Fail-Closed 质量门禁**：严重地平线倾斜（≥ 15°）、黑帧/损坏帧、主体丢失均触发硬否决（`FAIL`，非补偿封顶），不把带硬伤的成片打出高分。

---

## 4. CapCut / Premiere / Resolve 可编辑工程交付与实测证据

Vidovo 默认交付可直接播放的 MP4（附原生 `.srt` 字幕轨、音频降噪/限幅/响度归一化与 Top-3 封面帧），同时通过底层 **`uep`** 离线无头输出可继续精剪的工程包：

| 本地实测项 | 真实输入 | 实测结果与限定条件 | 报告 |
| --- | --- | --- | --- |
| **CapCut 9.9.0 真机闭环（macOS）** | 24 帧最小 UEP 工程 → CapCut 草稿 → 导出 1080p `.mov` | **7/7 PASS**（导入/打开/保存/重开/导出/画面/音频），`SSIM 0.99912`、`PSNR 42.716 dB`、音频相关 `0.99632` | [Showcase](docs/showcase-real-footage.md) |
| **5.7K 360° 深跳 E1 烘焙** | 真实 11.1 分钟（2.57 GB）5.7K 录像，`t=600s` | Premiere XML（`11.02s`）与 CapCut（`11.84s`）均 `DELIVERED`，跨次渲染 `SSIM 1.0000` | [Interop Report](docs/interop-real-sample-report.md) |
| **原始全景相机格式** | Insta360 X5（`.insv`）、DJI Osmo 360（`.OSV`）、GoPro（`.360`） | 单文件与目录统一识别配对，普通编辑与 `--discovery-only` 取消均即时终止后台拼接进程组 | [Showcase](docs/showcase-real-footage.md) |
| **GoPro MAX 真实容器探针** | 4096×1344 HEVC `.360`，29.97 fps，86.45 秒 | `CUBEMAP / CONFIRMED / UNSTITCHED`，可解码与重投影；拼接和成片质量仍单独验收 | [Probe Receipt](docs/evidence/v3/gopro-real-probe.json) |
| **多 NLE 真实工程转换** | 17 份真实工程（含 Resolve 20.3.1 `.drp` 与 6 份 Avid `.aaf`） | **128/128 零崩溃转换**（记录为零崩溃转换，不等于全部宿主真机验收）；加密剪映工程诚实返回 `BLOCKED` | [Interop Report](docs/interop-real-sample-report.md) |

> **诚实边界**：Premiere / DaVinci Resolve 桌面真机宿主闭环（`NLE-001`）、物理 1 小时原片全量基准、以及双人真实创作者盲评 Gold Set（`EVAL-001`）仍为待补外部 Gate，未测项均诚实保持 `UNCHECKED`（详见 [外部 Gate 与阻塞状态](docs/vidovo-external-blockers.md)）。

---

## 5. 架构与深入文档

<p align="center">
  <img src="assets/launch/vidovo-interop-benchmark.svg" alt="Vidovo Real-Footage and NLE Interop Benchmark" width="840">
</p>

- **`uep/`**（PyPI：`uep`，独立文档见 [uep/README.md](uep/README.md)）：确定性空间影像、物理遥测与多 NLE 互操作引擎，**零 AI 依赖**，不导入 `agent360`。
- **`360-agent/`**（PyPI：`vidovo`，CLI：`vidovo` / `360agent`）：空间视觉探针、脏素材排雷、全景与平面双引擎高光发现、单镜事务修补、音频终混/字幕/封面与 MCP Server。
- [架构决策与冻结边界](docs/vidovo-architecture-decisions.md) · [外部 Gate 与阻塞状态](docs/vidovo-external-blockers.md) · [评测标准](docs/evaluation-standard.md) · [真实素材展示](docs/showcase-real-footage.md) · [NLE 互操作实测报告](docs/interop-real-sample-report.md)

---

**有 Insta360 / DJI / GoPro 360° 样片、无人机 `.SRT` 或 CapCut / Premiere / Resolve 边界工程想测试？** 欢迎 [提交 Issue](https://github.com/roy-tong/Vidovo/issues/new) 或点个 **⭐ Star** 持续关注。

> **开源协议说明**：本仓库自研代码（`vidovo` 与 `uep`）遵循 [MIT License](LICENSE)。FFmpeg、INSV Studio CLI、OpenOSV 等外部工具不随本协议再分发，各自遵循其原始许可条款。
