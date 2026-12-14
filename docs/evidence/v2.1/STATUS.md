# Vidovo V2.1 开发状态

日期：2026-12-14  
工作区：`临时工作区/vidovo-full-dev-20261213`

## 本轮新增可运行能力

| 工单 | 状态 | 可运行能力 | 证据 |
|---|---|---|---|
| `AGENT-701` | CODE_DONE | 真实 JobService 交付后导出 C-01 四合同投影；`test_c01_integration.py` 用生成视频跑完整 planar job | `test_c01_integration.py` |
| `AGENT-702` | CODE_DONE | `vidovo business discover/review/viewpoints/direct/edit/render/review-output`；MCP 同名工具；统一 `business-result/1` | `test_business_api.py` |
| `AGENT-703` | CODE_DONE | 长期偏好/单任务覆盖分离；人工确认回执；外部动作未确认返回 `BLOCKED` | `test_business_api.py` |
| `UX-601` | CODE_DONE | `/highlight` 显示 job status/stage/progress/error，可刷新 | `test_web_app.py` |
| `UX-602` | CODE_DONE | 候选时间轴、类别/状态/文本筛选、接受/拒绝与理由 | `test_web_app.py` |
| `UX-603` | CODE_DONE | 同一事件多机位对比，显示 yaw/pitch/HFOV/可见性/构图/风险，记录机位偏好 | `test_web_app.py` |
| `UX-605` | CODE_DONE | 成片/交付审核面板：artifacts、metrics、质量门、接受/拒绝记录 | `test_web_app.py` |
| `UX-604` | CODE_DONE | 事件起止、视角 yaw/pitch/HFOV、排除事件可修正并重排 cut plan；修正回执 | `test_highlight_corrections.py`、`test_web_app.py` |
| `UX-606` | CODE_DONE | 3x3 网格/90% 安全区；关键帧校验、自动保存、撤销/重做、崩溃恢复、起止一致 | `test_keyframe_editor.py`、`test_web_app.py` |
| `INT-003` | CODE_DONE | review 决定写回选中候选；`highlight_writeback.json` 回执；`--highlight-document` 驱动重跑 | `test_highlight_edit_integration.py` |
| `REN-506` | CODE_DONE | `vidovo qc` 流/帧/时长/音频/色彩/期望时长；editorial/platform 门未验证 | `test_qc.py` |
| `REN-507` | CODE_DONE | `failure_receipts.jsonl` 记录规划/审阅失败，不静默跳过 | `test_failure_receipts.py` |
| `HL-108` | CODE_DONE | `event` 场景 Profile 与别名；真实事件标注仍是外部 Gate | `test_highlight_taxonomy.py` |
| `MEDIA-005` | CODE_DONE | 格式矩阵、单文件投影/后端检查 | `test_formats.py` |
| `MEDIA-001` | CODE_DONE | 流式分段解码与逐段帧统计；`vidovo media-scan`；内存不随总时长增长 | `test_media_decode.py` |
| `MEDIA-002` | CODE_DONE | 代理计划与生成；`vidovo media-proxy`；代理/原片时间段映射与时长容差 | `test_proxy.py` |
| `MEDIA-003` | CODE_DONE | 7 阶段内容寻址缓存；参数分离；失效级联到下游 | `test_stage_cache.py` |
| `MEDIA-004` | CODE_DONE | 分段 checkpoint；完成/失败重试；只复用带输出哈希的段 | `test_segment_resume.py` |
| `UX-607` | CODE_DONE | 事件时间码、朝向、预览 artifact 跳转；sidecar 理由与撤销 | `test_web_app.py`、`test_highlight_cli.py` |
| `UX-609` | CODE_DONE | `--reframe-only` 真实 planar job 只导出片段，不生成 highlight reel | `test_planar_pipeline.py` |
| `UX-608` | CODE_DONE | Discovery-only 支持通用等距柱状 MP4：候选池 + viewport evidence，不生成 reel | `test_planar_pipeline.py` |
| `INT-004` | CODE_DONE | `highlight_metrics.evaluation` 带 Recall/Precision/tIoU/MOS 字段与 `UNVERIFIED` 状态；artifact/输出摘要可见 | `test_highlight_edit_integration.py` |

## 本轮验证

- 测试收集：`360-agent/tests` 617 项（611 通过、6 跳过），`uep/tests` 393 项。
- 完整 `uep/tests`：`exit=0`（`/tmp/vidovo-uep-pytest-final.log`）。
- 完整 `360-agent/tests`：`exit=0`，617 收集 / 611 通过 / 6 跳过；回执 `docs/evidence/v2.1/regression-v2.1-full.json`。
- 改动后的目标测试组（business、web、C-01、highlight、keyframe、corrections、media、proxy、cache、resume、planar）全部通过。
- 上一轮全量通过不覆盖本轮新增文件。

## 状态审计

- 未新增任何 `DONE`。
- `CODE_DONE` 只代表代码与合成/合同测试通过；真实 Gold Set、10 分钟/1 小时素材、宿主、GPU、用户任务仍 `BLOCKED/UNVERIFIED`。
- 当前计数：80 `CODE_DONE`、4 `PARTIAL`、26 `DONE`（旧路线图）、37 `BLOCKED`。
- 逐项状态见 `ticket-status.json`，剩余本地项见 `remaining-local.md`。

## 新增可运行入口

- `vidovo business ...`：业务级 discover/review/viewpoints/direct/edit/render/review-output。
- `vidovo preferences show|set|task|confirm|check`：偏好与确认回执。
- `/highlight`：候选筛选、时间轴、多视角对比、成片审核。
- `GET/POST /api/jobs/<id>/review-output`：交付审核读取与本地用户决定记录。
- `vidovo qc`、`vidovo formats`、`vidovo media-plan`、`vidovo media-scan`、`vidovo media-proxy`、`vidovo keyframes`、`vidovo render-cache`、`vidovo estimate`。
- `docs/evidence/v2.1/` 下的 `gov-*`、`regression-*`、`status-audit.json`。
