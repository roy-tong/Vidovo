# OVO Lab · Vidovo v1.5.0

Vidovo 是 OVO Lab 的 AI 空间摄影与剪辑产品，UEP 提供 OTIO、空间执行、渲染和工程互操作基础设施。

## 本版本

- TimeMap、CoordinateFrameGraph、球面检测与 Spatial Graph。
- Vidovo Extension 数据所有权、对象生命周期、证据与 Revision。
- IMU/音频候选、主动感知 stop/request_more/abstain 和云授权。
- Static/Follow/Reveal Shot Planning、候选审查和选中后渲染。
- 分段执行、断点恢复、真实视频 Proof、NLE 回读保护与有限三方合并。
- `vidovo`、`360agent`、`uep` CLI 与 MCP/Skill 接口。

## 验证

- 开发环境：UEP 98 项、Agent 55 项测试通过。
- 全新安装环境：UEP 98 项、Agent 55 项测试通过。
- 真实双品牌 Discovery：Graph、Candidate Pool、Viewport 已交付。
- 真实工程两条视频均为 visual_parity=PASS，宿主验证保持 UNCHECKED。

## 发布内容与边界

本仓库只包含自研源码、测试、Schema、文档和回执，不包含原始视频、虚拟环境、构建产物或第三方后端。

真实 VLM、双人 Gold Set、长素材性能、Premiere/Resolve 宿主、GPU 对照、全局 Codex 验收和分发许可仍是外部 Gate，详见 `docs/vidovo-external-blockers.md`。本版本是工程候选，不代表这些外部验收或 V2.0 商业验证已通过。

安装：

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e './uep[test]' -e './360-agent[test]'
.venv/bin/vidovo version
.venv/bin/vidovo doctor
```
