# Vidovo V2.1 工程候选交付说明

日期：2026-12-14  
工作区：`临时工作区/vidovo-full-dev-20261213`  
基线：Vidovo 1.12.1，HEAD `cad0df0` + 主工作区未提交修复  
状态：工程候选，不是商业发布，也不是编辑验收。

## 1. 这一版新增了什么

### Highlight 规划与审阅

- `vidovo highlight` 六层引擎：事件、价值、视角、运镜、剪辑、Critic。
- `vidovo highlight review`：接受/拒绝、拒绝理由、reviewer、history、`--undo`。
- `vidovo highlight retime`：换目标时长时只重算 cut plan，shot id 与 camera path 不变。
- `vidovo highlight metrics`：Recall/Precision/边界；`--require-real-gold` 生成校准回执。
- `vidovo highlight critic-calibration`：Critic 分数与人工 MOS 的 MAE/Pearson harness。
- `vidovo highlight from-job --review-state`：review 决策重放到新规划。
- `/highlight` 页面：job 状态、候选时间轴、类别/状态筛选、多视角对比、事件起止/视角修正、成片审核、3x3 网格与安全区、预览跳转。
- Web API：`GET/POST /api/jobs/<id>/highlight[/review|/correct]`、`GET/POST /api/jobs/<id>/review-output`。
- `vidovo business ...`：discover/review/correct/viewpoints/direct/edit/render/review-output；MCP 同名工具。
- `vidovo preferences ...`：长期偏好/单任务覆盖/确认回执；外部动作未确认返回 `BLOCKED`。
- `vidovo keyframes validate|edit|undo|redo|recover`：关键帧校验、自动保存、撤销、崩溃恢复。

### Edit / 交付

- `vidovo edit --discovery-only`：停在候选发现，不渲染。
- `vidovo edit --reframe-only`：只导出单片段，跳过 highlight reel。
- `vidovo edit --highlight-document`：用 review 后的文档驱动候选选择。
- `vidovo edit` 生成 `highlight_plan` artifact、`highlight_metrics`、`failure_receipts`、`stage_trace`。
- `vidovo formats` / `--check`：输入格式矩阵与单文件检测。
- `vidovo qc`：交付流/帧数/时长/音频/色彩检查，可要求音频或色彩标签。
- `vidovo estimate`：只从同源本地 stage trace 估算，无基线返回 `UNKNOWN`。
- `vidovo render-cache`：渲染 sidecar 与缺失输出清单。
- `vidovo project receipt` / `--summary`：translation receipt 的 mapping/gate 摘要。
- `vidovo media-plan`：长素材分段调度计划。
- `vidovo media-scan`：流式分段解码与逐段帧统计。
- `vidovo media-proxy`：生成低分辨率代理片段与时间映射回执。
- `agent360.media_decode` / `proxy` / `stage_cache` / `segment_resume`：分段解码、代理、增量缓存、分段恢复原语。
- `vidovo job <id> --stage-trace`：阶段回执读取。

### 治理与合同

- `docs/vidovo-rd-plan-v2-20261213.md`：V2.1 计划与 135 个唯一工单 ID。
- `docs/evidence/v2.1/gov-001-baseline.json`：基线审计。
- `docs/evidence/v2.1/gov-004-canonical-engine.md`：规划引擎归一决策。
- `docs/evidence/v2.1/requirements-traceability.json` + `scripts/validate_traceability.py`：8 需求 / 79 ticket 映射，校验 PASS。
- `docs/evidence/v2.1/status-audit.json`：没有新增工单被虚假标记 `DONE`。
- `docs/evidence/v2.1/ticket-status.json`：147 个逐项状态。

## 2. 怎么运行

```bash
cd 临时工作区/vidovo-full-dev-20261213
PYTHONPATH="$PWD/360-agent/src:$PWD/uep/src" \
  /Users/roytong/Documents/ai/01-商业项目/ovo\ family/Vidovo/.venv/bin/python \
  -m pytest 360-agent/tests -q
```

目标测试集：

```bash
PYTHONPATH="$PWD/360-agent/src:$PWD/uep/src" \
  /Users/roytong/Documents/ai/01-商业项目/ovo\ family/Vidovo/.venv/bin/python \
  -m pytest 360-agent/tests/test_highlight_*.py \
  360-agent/tests/test_formats.py 360-agent/tests/test_qc.py \
  360-agent/tests/test_project_receipt.py 360-agent/tests/test_external_gates.py \
  360-agent/tests/test_failure_receipts.py 360-agent/tests/test_estimate.py \
  360-agent/tests/test_observability.py 360-agent/tests/test_edit_journal.py \
  360-agent/tests/test_web_app.py 360-agent/tests/test_render_cache.py \
  360-agent/tests/test_traceability.py 360-agent/tests/test_critic_calibration.py \
  360-agent/tests/test_media_plan.py 360-agent/tests/test_media_decode.py \
  360-agent/tests/test_proxy.py 360-agent/tests/test_stage_cache.py \
  360-agent/tests/test_segment_resume.py 360-agent/tests/test_keyframe_editor.py \
  360-agent/tests/test_highlight_corrections.py 360-agent/tests/test_business_api.py \
  360-agent/tests/test_c01_integration.py -q
```

外部 Gate harness：

```bash
PYTHONPATH="$PWD/360-agent/src:$PWD/uep/src" \
  /Users/roytong/Documents/ai/01-商业项目/ovo\ family/Vidovo/.venv/bin/python \
  360-agent/scripts/v2_1_external_gates.py --output docs/evidence/v2.1/external-gates.json
```

## 3. 验证状态

- 测试收集：`360-agent/tests` 617 项（611 通过、6 跳过），`uep/tests` 393 项。
- 完整 `uep/tests`：`exit=0`（日志 `/tmp/vidovo-uep-pytest-final.log`）。
- 完整 `360-agent/tests`：`exit=0`；回执 `docs/evidence/v2.1/regression-v2.1-full.json`。
- 旧路线图 26 个 `DONE` 未在本轮重新验收。
- 80 个 `CODE_DONE` 只代表代码与合成/合同测试通过。
- 4 个 `PARTIAL`、37 个 `BLOCKED`；真实 Gold Set、宿主、1 小时素材、GPU、用户任务仍 `UNVERIFIED`。
- 没有新增 `DONE`。

## 4. 外部 Gate

仍为 `BLOCKED/UNVERIFIED`：

- 真实双人 Gold Set。
- 10 分钟 / 1 小时真实素材。
- Premiere / Resolve 宿主打开、编辑、保存、回读。
- GPU 与原厂 Studio 对照。
- 真实用户任务与 L3 盲评。
- 分发许可。

Harness 覆盖 10 个 Gate（素材、宿主、Gold Set、GPU、真实用户、分发许可、移动/AMD），只记录 `BLOCKED_INPUT`，不把输入缺失写成通过。

## 5. 下一步

1. 外部输入到位后，按 G0–G4 逐项关闭 Gate，更新 status audit。
