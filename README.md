# OVO Lab · Vidovo

Vidovo 是 OVO Lab 的 AI 空间摄影与剪辑产品，基于 UEP（OTIO + Spatial Metadata Spec + NLE Compiler）提供全景素材发现、动态取景、MP4 渲染和可编辑工程交付。当前软件版本为 **1.5.1 工程候选**；`.uep` 包内 `uep_version=0.1.0` 是实验 Schema 版本。

[OVO Lab 统一官网](https://roy-tong.github.io/ovo/) · [X @elliwoodtong](https://x.com/elliwoodtong) · [OVO Discord](https://discord.gg/UqrM8MCXb)

产品统一使用 **OVO Lab · Vidovo**；`360agent`、`agent360`、`360-editing` 和 `360-agent/` 暂作为兼容技术标识保留，不改变两个代码仓库的单向依赖关系。

- [架构决策与 V1.2 冻结边界](docs/vidovo-architecture-decisions.md)
- [当前进展与优化审计](docs/vidovo-progress-review.md)
- [新架构路线与版本工单](docs/vidovo-roadmap-and-backlog.md)
- [下一阶段实施计划](docs/superpowers/plans/2026-12-06-vidovo-spatial-foundation.md)

## 安装

PyPI 发行名：`vidovo`（含 `vidovo` / `360agent` 命令），依赖同版本的 `uep`。

```bash
pip install vidovo==1.5.1
vidovo --version
```

也可以从源码安装。

要求 Python 3.10 或更高版本。当前 RAW 后端验证环境为 macOS Apple Silicon，第三方 DJI/Insta360 后端需保留在项目的 `third_party` 目录中。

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

## 剪辑与工程交付

```bash
# 独立镜头与合集
.venv/bin/360agent edit ./samples/camera_raw

# 竖屏独立镜头，不生成合集
.venv/bin/360agent edit ./samples/camera_raw --aspect-ratio 9:16 --no-reel

# 同时生成 UEP、Premiere FCP7 XML、Resolve OTIO 和 Proof Bundle
.venv/bin/360agent edit ./samples/camera_raw --uep
```

任务产物默认写入 `.agent-runtime`，可通过 `AGENT360_RUNTIME_DIR` 修改。候选审查只保存选择状态，不会自动重新渲染。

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
- VLM 未配置时返回 `UNAVAILABLE`，视觉变化、传感器运动和颜色轨迹不是语义事件标签。
- FFmpeg 与 INSV Studio 的分发许可证必须单独审计；本地可运行不代表获得商业分发授权。
