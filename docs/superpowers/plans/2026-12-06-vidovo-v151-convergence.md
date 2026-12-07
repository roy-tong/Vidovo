# Vidovo v1.5.1 Architecture Convergence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让默认 `vidovo edit` 在完整素材上完成 Understand → Plan → Render → Review → Delivery，并用真实视觉一致性、可恢复执行和不破坏旧成果的质量门槛支撑后续 AI 与产品化。

**Architecture:** 保留 UEP Core 与 Vidovo Extension 边界。默认 Edit 和 Creative Discovery 共用 SpatialGraph、ShotPlanV2、RenderRecipe、Representation、ShotBinding 与 Proof Bundle；Signal、Candidate Event、Highlight 分开建模，自动决策保持 INFERRED，人工决策才进入 HUMAN_VERIFIED。

**Tech Stack:** Python 3.12、Pydantic 2、NumPy、PyAV、OpenTimelineIO、pytest、现有 FFmpeg/OpenOSV/INSV Studio 后端；产品壳只使用现有依赖与 Python 标准库。

## Global Constraints

- 主架构冻结为 Understand → Plan → Render；MP4 默认交付，UEP/NLE 按需生成。
- UEP Core 不得 import `agent360` 业务模型；Vidovo 业务数据通过 `org.ovolab.vidovo` Extension 保存。
- 默认 Edit 不得再调用 Legacy `build_shot_plan` / `render_shot`，不得固定 `frame_count=50`，不得把所有 Candidate 自动 SELECTED。
- Signal 不得直接写成语义 Highlight；自动选择必须记录意图、分数、证据与 INFERRED 状态，证据不足允许 PARTIAL/abstain。
- 所有新 Shot 必须保存 VirtualCamera、RenderRecipe、Representation、ShotBinding，重建 OTIO，并生成 Proof Bundle。
- `visual_parity=PASS` 必须来自源视频重投影与实际输出抽帧 MAE；Technical QA 不得冒充 Perceptual QA 或 Editorial QA。
- 重取景先渲染临时文件，Technical QA 与 Visual Parity 通过后原子替换；失败不得修改原 MP4、绑定或 Recipe 指针。
- 缓存身份覆盖素材哈希、帧范围、输出规格、后端及后端版本；分段 checkpoint 覆盖分析配方与源哈希。
- 自动与专业模式共享底层能力，不共享交互和指标；真实 VLM、Gold Set/MOS、宿主、GPU、长素材、许可证和真实用户结果不得伪报 PASS。
- 新代码先写失败测试并确认失败原因，再写最小实现；每任务运行覆盖测试，最后运行 UEP 与 Agent 全量测试。
- 当前工作未获得独立 git commit/push 授权；保留分支内工作树改动，不提交、不推送。

---

### Task 1: QA-001 真实视觉门槛、完整缓存身份与原子重取景

**Files:**
- Modify: `uep/src/uep/stream_render.py`
- Modify: `uep/src/uep/validation.py`
- Modify: `uep/src/uep/roundtrip.py`
- Modify: `uep/src/uep/raw_workflow.py`
- Test: `uep/tests/test_stream_render.py`
- Test: `uep/tests/test_project_delivery.py`
- Test: `uep/tests/test_roundtrip.py`
- Test: `uep/tests/test_raw_workflow.py`

**Interfaces:**
- Produces: `validate_stream_render(...) -> dict`，固定返回 `status`、`gate="visual_parity"`、MAE 与阈值。
- Produces: `validate_project(...)["gates"]`，包含 `technical_qa`、`visual_parity`、`perceptual_qa`、`editorial_qa`、`host_verification`。
- Produces: 原子 `reframe_project_shot(project, shot_id, camera)`。

- [ ] **Step 1: 写视觉失败必须成为 Gate 的失败测试**

```python
def test_stream_visual_gate_fails_when_mae_exceeds_threshold(tmp_path, monkeypatch):
    # 使用现有合成视频完成真实渲染，再将 validate_stream_render 的 MAE 比较阈值夹到 0。
    # 不断言 Technical QA 能替代 Visual Parity。
    assert metrics["gate"] == "visual_parity"
    assert metrics["status"] == ("PASS" if metrics["mean_absolute_error"] <= metrics["threshold"] else "FAIL")
```

另写 MP4 源项目测试：monkeypatch `uep.validation.validate_stream_render` 返回 `status=FAIL`，断言 `validate_project()["gates"]["visual_parity"] == "FAIL"`，并确认调用了视频重投影校验而非仅 `validate_mp4_output`。

- [ ] **Step 2: 运行测试确认旧行为失败**

Run: `PYTHONPATH=uep/src .venv312/bin/python -m pytest uep/tests/test_stream_render.py uep/tests/test_project_delivery.py -v`  
Expected: 新增断言 FAIL；旧 MP4 分支没有视频 MAE Gate。

- [ ] **Step 3: 实现四层 QA 与强制视觉状态**

`validate_stream_render` 保留现有完整解码、首中尾 MAE，并增加：

```python
status = "PASS" if mean_error <= threshold and av_delta_is_acceptable else "FAIL"
return {"gate": "visual_parity", "status": status, **existing_metrics}
```

`validate_project` 对每个 Shot 先执行 `validate_mp4_output` 作为 Technical QA，再用已保存 camera/recipe/source stream 执行 `validate_stream_render`；两者分别累计。`perceptual_qa` 与 `editorial_qa` 在没有真实评价输入时为 `UNCHECKED`，不得影响视觉 MAE 的命名。任一 Shot Technical/Visual FAIL 时对应 Gate FAIL。

- [ ] **Step 4: 写重渲染失败不损坏原成果的测试**

```python
def test_failed_reframe_preserves_original_movie_and_bindings(tmp_path, monkeypatch):
    project = _project_with_two_shots(tmp_path)
    shot = project.shots()[0]
    output = Path(_path_from_uri(project.representations()[shot.representation_id].uri))
    before = output.read_bytes()
    binding_before = shot.model_dump()
    monkeypatch.setattr("uep.roundtrip.render_stream_shot", lambda *args: (_ for _ in ()).throw(RuntimeError("injected")))
    with pytest.raises(RuntimeError, match="injected"):
        reframe_project_shot(project, shot.shot_id, _different_camera())
    assert output.read_bytes() == before
    assert next(value for value in project.shots() if value.shot_id == shot.shot_id).model_dump() == binding_before
```

- [ ] **Step 5: 实现临时渲染、QA、原子替换与操作回执**

临时文件必须与原文件同目录，文件名包含新 Recipe 哈希；渲染后运行 Technical QA 与 `validate_stream_render`，任一非 PASS 则删除临时文件并抛错。通过后用 `os.replace` 替换 MP4，再更新 sidecar、Representation 与 ShotBinding；保存旧/新 camera、recipe、output hash 到 `operations/reframe_<shot_id>_<revision>.json`。

- [ ] **Step 6: 补齐 RAW 缓存身份并回归**

`_source_sidecar_matches` 同时比较 `source_sha256`、`frame_count`（全量为 `null`）、`frame_rate`、`output_width`、`output_height`、`backend`、`backend_version`。缺失字段的旧 sidecar 自动失效，不沿用。

Run: `PYTHONPATH=uep/src .venv312/bin/python -m pytest uep/tests/test_stream_render.py uep/tests/test_project_delivery.py uep/tests/test_roundtrip.py uep/tests/test_raw_workflow.py -v`  
Expected: 全部 PASS；故障注入后原 MP4 字节与绑定保持不变。

---

### Task 2: ANA-001 全量 RAW 与分段感知、全局融合和恢复

**Files:**
- Modify: `uep/src/uep/raw_workflow.py`
- Modify: `uep/src/uep/discovery.py`
- Modify: `uep/src/uep/tracking.py`
- Create: `360-agent/src/agent360/analysis.py`
- Modify: `360-agent/src/agent360/job_executor.py`
- Test: `uep/tests/test_raw_workflow.py`
- Test: `360-agent/tests/test_segmentation.py`
- Test: `360-agent/tests/test_analysis.py`

**Interfaces:**
- Produces: `process_raw_asset(asset, output_directory, frame_count: int | None = 50, render_diagnostic: bool = True)`；`None` 表示完整素材。
- Produces: `analyze_spherical_asset(source, asset_id, source_sha256, workspace, segment_duration_ns=30_000_000_000, cancelled=None) -> dict`，返回 pool、tracking、coverage 与 checkpoint。
- Consumes: 现有 `plan_segments` 与 `run_segmented_job`。

- [ ] **Step 1: 写默认 Edit 全量且分段的失败测试**

```python
def test_edit_prepares_complete_raw_without_diagnostic_duplicate(monkeypatch, tmp_path):
    observed = {}
    def fake_process(asset, output, frame_count=50, render_diagnostic=True):
        observed.update(frame_count=frame_count, render_diagnostic=render_diagnostic)
        raise RuntimeError("stop-after-contract")
    monkeypatch.setattr("agent360.job_executor.process_raw_asset", fake_process)
    # 用最小发现资产和 JobManifest 调用 execute_edit_job。
    assert observed == {"frame_count": None, "render_diagnostic": False}
```

分段测试使用 2.5 秒合成视频、1 秒分段，首次运行完成 3 段；第二次将 worker 包裹计数并断言 checkpoint 命中为 3、实际分析为 0。全局候选 ID 必须重新编号且时间段保持原始 source time。

- [ ] **Step 2: 运行测试确认 50 帧和未接入分段导致失败**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_analysis.py 360-agent/tests/test_segmentation.py -v`  
Expected: FAIL，旧调用为 `frame_count=50` 且没有 `analyze_spherical_asset`。

- [ ] **Step 3: 实现 RAW 全量范围**

DJI/OpenOSV 在 `frame_count is None` 时传 `frame_range=None`（后端 `--all`）。INSV 从 `probe["report_text"]` 的 `Timing ... (24.480s), 612 frames` 解析总帧数，解析失败必须抛错而不是退回 50；逐帧 stitch 后编码完整序列。`render_diagnostic=False` 时跳过额外 1080p 诊断视频，receipt 的 `dynamic_output=None`，Sphere 与传感器仍完整生成。

- [ ] **Step 4: 分离分段观测与全局判定**

UEP Discovery 增加可复用观测/构造函数：

```python
def scan_spherical_observations(stream, asset_id, sample_interval_ns=200_000_000, start_ns=0, end_ns=None) -> dict
def build_candidate_pool(asset_id, source_duration_ns, sample_interval_ns, observations) -> dict
```

Tracking 增加范围检测与全局关联：

```python
def detect_spherical_subject_range(stream, target, sample_interval_ns=200_000_000, start_ns=0, end_ns=None) -> list[dict]
def track_spherical_detections(detections, target_name, sample_interval_ns) -> dict
```

原 `scan_spherical_stream` 与 `track_spherical_subjects` 保持兼容并委托上述函数。每段只保存原始视觉观测和检测；所有段完成后统一计算阈值、候选区间与跨段主体关联，避免每段独立阈值和身份无法合并。

- [ ] **Step 5: 接入 checkpoint、取消与覆盖率回执**

`analyze_spherical_asset` 的 worker 打开独立 stream、只分析 `[segment.start_ns, segment.end_ns)`，结果写 checkpoint；融合后生成 contact sheet、pool 和 tracking。回执必须包含 `source_duration_ns`、`planned_temporal_coverage=1.0`、`analyzed_ranges_ns`、`completed_segments`、`status`。`run_segmented_job` 每完成一个 future 即检查取消；worker 内部每个采样点也检查取消并抛 `CancelledError`。

- [ ] **Step 6: 运行覆盖、关联与恢复测试**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest uep/tests/test_discovery.py uep/tests/test_tracking.py 360-agent/tests/test_analysis.py 360-agent/tests/test_segmentation.py -v`  
Expected: 全部 PASS；2.5 秒素材覆盖率 1.0，候选全局编号，重复运行不重新分析。

---

### Task 3: INT-001 结构化剪辑意图与 Candidate/Highlight 决策

**Files:**
- Create: `360-agent/src/agent360/intent.py`
- Create: `360-agent/src/agent360/selection.py`
- Modify: `360-agent/src/agent360/job_executor.py`
- Test: `360-agent/tests/test_intent.py`
- Test: `360-agent/tests/test_selection.py`

**Interfaces:**
- Produces: `EditingIntent`、`parse_editing_intent(task, preferences, output) -> EditingIntent`。
- Produces: `select_highlights(pool, intent, graph) -> dict`，只选择有限候选并保存理由，不伪造语义事件。

- [ ] **Step 1: 写自然语言与偏好进入决策的失败测试**

```python
def test_ski_cinematic_intent_is_structured_and_bounded():
    intent = parse_editing_intent(
        "帮我剪一个滑雪视频，突出跳跃、转弯和与朋友互动的瞬间，风格偏电影感",
        {"camera_action": "Follow", "max_shots": "2"},
        OutputTarget(target_duration_seconds=30),
    )
    assert intent.scene == "ski"
    assert intent.style == "cinematic"
    assert set(intent.requested_events) == {"jump", "turn", "interaction"}
    assert intent.max_shots == 2
    assert intent.camera_action == "Follow"
```

另写 5 个不同 signal_strength 候选，断言最多 2 个进入 `selected_highlights`、其余保持 UNKNOWN/UNVERIFIED；每个选择包含 `selection_kind="INFERRED"`、score、reason 和 evidence_refs。请求的事件识别能力未接入时写入 `unverified_event_requests`，不能把 visual_change 改名为 jump。

- [ ] **Step 2: 运行测试确认接口缺失**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_intent.py 360-agent/tests/test_selection.py -v`  
Expected: FAIL with `ModuleNotFoundError`。

- [ ] **Step 3: 实现可审计的意图和排序**

`EditingIntent` 字段固定为 scene、requested_events、unverified_event_requests、style、pace、camera_action、max_shots、aspect_ratio、target_duration_ns。解析支持中英文 ski/snowboard/滑雪、jump/跳跃、turn/转弯、interaction/互动、travel/旅拍、life/生活、cinematic/电影感、Static/Follow/Reveal；偏好显式值优先于自然语言，非法数字抛 ValueError。

排序仅使用已有 `signal_strength`、event source、主体覆盖、时长与意图匹配，不累乘成“审美分”。默认 `max_shots=3`；时间重叠候选按强度去重；选择结果保存算法版本和未满足能力。

- [ ] **Step 4: 删除默认全选并运行回归**

默认 Edit 使用 `select_highlights`，Discovery 仍 `selected_highlights=[]`。自动选中只是 `INFERRED` 推荐，人工 `review_candidates` 后才记录 `HUMAN_VERIFIED`。

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_intent.py 360-agent/tests/test_selection.py 360-agent/tests/test_discovery_mode.py -v`  
Expected: 全部 PASS，5 个候选不会全部 SELECTED。

---

### Task 4: PIPE-001 默认 Edit 收敛到 Spatial Planning 与统一交付

**Files:**
- Create: `360-agent/src/agent360/edit_pipeline.py`
- Modify: `360-agent/src/agent360/job_executor.py`
- Modify: `360-agent/src/agent360/spatial/planning.py`
- Modify: `360-agent/src/agent360/spatial/workflows.py`
- Modify: `uep/src/uep/project_delivery.py`
- Test: `360-agent/tests/test_edit_pipeline.py`
- Test: `360-agent/tests/test_mcp_planning.py`

**Interfaces:**
- Produces: `execute_spatial_edit(job, workspace, cancelled, report) -> dict`，默认 `execute_edit_job` 委托此函数。
- Produces: `render_selected_project_shots(project, output_directory, include_nle=False) -> dict`，shots 包含统一 delivery 所需 camera/recipe/source/binding 字段。
- Consumes: Task 2 analysis、Task 3 selection、现有 ShotPlanV2/RenderRecipe。

- [ ] **Step 1: 写默认链路不再使用 Legacy 的失败测试**

```python
def test_default_edit_uses_spatial_renderer_not_legacy(monkeypatch, tmp_path):
    monkeypatch.setattr("agent360.job_executor.render_shot", fail_if_called)
    monkeypatch.setattr("agent360.job_executor.build_shot_plan", fail_if_called)
    # 对合成球面素材执行统一 pipeline。
    result = execute_spatial_edit(job, workspace, lambda: False, lambda *args: None)
    assert result["status"] == "DELIVERED"
    assert (workspace / "project.uep" / "bindings" / "shot_media_map.json").is_file()
```

无主体时只允许 `scene_anchor` 视角锚点，provenance 为 `candidate_anchor`、状态 UNKNOWN，不能伪造 person。候选范围内的 ShotPlan 使用该候选 source_range，而不是整条主体轨迹。

- [ ] **Step 2: 运行测试确认旧链路不符合合同**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_edit_pipeline.py -v`  
Expected: FAIL，默认仍调用 Legacy 且空间渲染结果缺少交付字段。

- [ ] **Step 3: 统一 Shot 数据与 UEP 登记**

`render_selected_project_shots` 每个 Shot 返回 `shot_id`、`clip_instance_id`、`spherical_source`、`camera`、`recipe`、`output`、`sha256`、`quality`。在传入 project 中保存 camera/recipe/representation/binding 并 `build_timeline(project)`；保存更新后的 shot plans 与 delivery receipt。MP4 默认生成，NLE 仅 `include_nle=True` 时导出。

`create_project_from_shots` 扩展为可接收已有 project 或将统一登记抽成公共函数，避免默认 Edit 先空项目再复制一套冲突绑定。同一 Shot/Recipe 重渲染必须幂等，不重复资产。

- [ ] **Step 4: 默认 Edit 完成 Graph → Intent → Plan → Render → Delivery**

每资产保存 Graph Revision、Candidate Pool、Shot Plans、analysis coverage。每个推荐候选生成 Static/Follow/Reveal，按 intent 选一种 INFERRED 方案；自动模式无需逐个 MCP 调用。所有资产 shots 汇总后生成 reel 和统一 project，include_uep 控制工程是否作为用户 Artifact，include_nle 与 include_uep 同步。

- [ ] **Step 5: 运行空间 MCP 与默认 Edit 回归**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_edit_pipeline.py 360-agent/tests/test_mcp_planning.py 360-agent/tests/test_output_contract.py -v`  
Expected: 全部 PASS；真实 MP4、OTIO、VirtualCamera、RenderRecipe、Representation、ShotBinding、Proof Bundle 均存在。

---

### Task 5: REV-001 审核驱动定点重渲染与新版本交付

**Files:**
- Create: `360-agent/src/agent360/review_pipeline.py`
- Modify: `360-agent/src/agent360/runtime.py`
- Modify: `360-agent/src/agent360/spatial/workflows.py`
- Test: `360-agent/tests/test_review_pipeline.py`
- Test: `360-agent/tests/test_runtime.py`
- Test: `360-agent/tests/test_mcp_server.py`

**Interfaces:**
- Produces: `apply_candidate_review(job, workspace, decisions) -> dict`，返回新 selected IDs、渲染 shots、project version 与 artifacts。
- Consumes: 已交付 job 的 candidate pool、shot plan set、UEP project 与 output contract。

- [ ] **Step 1: 写审核改变成片的失败测试**

```python
def test_review_renders_newly_selected_candidate_and_removes_rejected_from_reel(tmp_path):
    # 两个候选初次只推荐 A；人工拒绝 A、选择 B。
    result = apply_candidate_review(job, workspace, {"candidate_a": "REJECTED", "candidate_b": "SELECTED"})
    assert result["selected_candidate_ids"] == ["candidate_b"]
    assert [shot["candidate_id"] for shot in result["shots"]] == ["candidate_b"]
    assert result["project_version"] == 2
    assert result["reel_sha256"] != original_reel_sha256
```

未选候选不得重渲；渲染调用计数只包含 B。旧 project v1 目录和旧操作回执保留，新 project 使用 `project_v2.uep`；全部 QA 通过后才替换 highlight reel。

- [ ] **Step 2: 运行测试确认旧 review 只改 JSON**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_review_pipeline.py -v`  
Expected: FAIL，当前没有重渲染或新版本。

- [ ] **Step 3: 实现审核闭环**

审核更新 candidate pool 与 ShotPlan selected 状态，选中计划标记 HUMAN_VERIFIED；只渲染新选/修改 Shot，复用未变化且 hash 有效的 Shot。构建新 project version、OTIO、Proof Bundle、reel 和 review report，更新 job artifacts/receipt_refs/stage_refs。任何失败保持 job 原交付可用并返回/抛出明确错误，不删除旧版本。

- [ ] **Step 4: 接入 JobService 与 MCP**

`JobService.review_candidates` 在 edit job 调用 `apply_candidate_review`；discovery job 仅更新候选选择并明确返回 `render_status="NOT_REQUESTED"`。artifact 在执行结束可获取，review 后同步刷新。

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_review_pipeline.py 360-agent/tests/test_runtime.py 360-agent/tests/test_mcp_server.py -v`  
Expected: 全部 PASS，MCP review 返回实际渲染与交付结果。

---

### Task 6: CAM-001 运镜约束、完整率与可解释方案排序

**Files:**
- Modify: `360-agent/src/agent360/spatial/planning.py`
- Modify: `360-agent/src/agent360/spatial/critic.py`
- Modify: `360-agent/src/agent360/spatial/workflows.py`
- Test: `360-agent/tests/test_shot_planning.py`
- Test: `360-agent/tests/test_critic.py`

**Interfaces:**
- Produces: `evaluate_subject_completeness(camera, plan, graph) -> dict`。
- Produces: `rank_viewpoint_candidates(candidates, graph, intent=None) -> list[ShotCandidatePlan]`，包含分项评分和理由。
- Consumes: ShotIntent 的 framing/quality constraints。

- [ ] **Step 1: 写约束进入轨迹的失败测试**

使用 0.2 秒内从 +Z 跳到 +X 的轨迹，`max_angular_speed_rad_s=0.5`；编译后 critic 不得 FAIL。大 `angular_radius_rad` 与 `min_subject_completeness=0.9` 时 FOV 必须扩大或方案标记不可满足，不能无视。`motion_direction_space="preserve"` 时视线中心沿运动方向预留角空间；`horizon="stable"` 时 roll 为零。

- [ ] **Step 2: 运行测试确认约束未生效**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_shot_planning.py 360-agent/tests/test_critic.py -v`  
Expected: FAIL，当前只保存 constraints。

- [ ] **Step 3: 实现确定性求解与评价**

对轨迹按时间插值，必要时分段增加关键帧并限制四元数 slerp 角速度；不得简单删除主体观测导致跟丢。根据主体角半径和垂直 FOV 计算可见比例，调整 FOV 以满足下限并记录 `constraint_status`。运动方向由相邻观测方向估计， preserving lead room 使用固定最大偏移，不推测未观测位置。

排序返回 motion_quality、subject_completeness、intent_match、constraint_status 和 recommendation_reason；并列允许同分，不宣称人工审美。将 motion critic 和完整率结果写入 Shot Plan/Render QA。

- [ ] **Step 4: 回归三种运镜与既有修改流程**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_shot_planning.py 360-agent/tests/test_critic.py 360-agent/tests/test_discovery_review.py -v`  
Expected: 全部 PASS；Static/Follow/Reveal 合同不变，修改只提升 plan_revision。

---

### Task 7: PER-001 主动感知预算、实际云位置授权与模型调用约束

**Files:**
- Modify: `360-agent/src/agent360/spatial/active.py`
- Modify: `uep/src/uep/vlm.py`
- Modify: `360-agent/src/agent360/job_executor.py`
- Modify: `360-agent/src/agent360/cost.py`
- Test: `360-agent/tests/test_active_perception.py`
- Test: `360-agent/tests/test_budget.py`
- Test: `uep/tests/test_vlm.py`

**Interfaces:**
- Produces: evidence 总量永不超过 `max_evidence_items` 的 `run_active_perception`。
- Produces: 以 provider 实际 `execution_location` 决策授权的 router；`max_model_calls` 在执行前原子扣减。

- [ ] **Step 1: 写超量证据和伪装云 Provider 的失败测试**

```python
def test_additional_evidence_is_truncated_to_task_budget():
    # 初始 2 条、上限 3 条、builder 返回 4 条。
    assert len(result.evidence_refs) <= 3
    assert result.action in {"request_more", "stop", "abstain"}


def test_cloud_provider_requires_grant_even_if_task_flag_is_false():
    # task.requires_cloud=False，provider.execution_location="cloud"。
    with pytest.raises(PermissionError):
        route(task, provider, cloud_grant=None)
```

- [ ] **Step 2: 运行确认旧预算与授权失败**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_active_perception.py uep/tests/test_vlm.py 360-agent/tests/test_budget.py -v`  
Expected: FAIL，旧实现直接 extend 且只看 task flag。

- [ ] **Step 3: 实现预算和审计**

新增证据去重后只取剩余容量；达到上限时下一轮明确 abstain，不调用无限 evidence。Provider 协议暴露 `execution_location: local/cloud`，路由同时检查 task 与 provider；云端审计记录实际 provider、位置、证据 hash、授权范围和成本。`ResourceBudget.max_model_calls=0` 禁止任何模型调用，计数跨主动感知迭代累计，超预算在调用前失败。

- [ ] **Step 4: 回归无 Provider 与模拟 Provider**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_active_perception.py 360-agent/tests/test_budget.py uep/tests/test_vlm.py -v`  
Expected: 全部 PASS；默认未配置真实 VLM 仍明确 UNAVAILABLE，不伪造识别结果。

---

### Task 8: EVAL-001 四层评价、平局与可接受结果区间

**Files:**
- Modify: `uep/src/uep/evaluation.py`
- Modify: `360-agent/src/agent360/discovery_metrics.py`
- Create: `uep/specs/evaluation/product-gates.schema.json`
- Test: `uep/tests/test_evaluation.py`
- Test: `uep/tests/test_planning_benchmark.py`
- Test: `360-agent/tests/test_discovery_metrics.py`

**Interfaces:**
- Produces: L0–L3 评价模型、`PairwisePreference` 的 BETTER/SAME/WORSE、参考结果区间和外部证据状态。

- [ ] **Step 1: 写平局与参考区间失败测试**

```python
def test_pairwise_comparison_records_tie_and_denominator():
    report = summarize_pairwise([
        {"left": "agent", "right": "competitor", "preference": "SAME", "reviewer": "r1"},
        {"left": "agent", "right": "competitor", "preference": "BETTER", "reviewer": "r2"},
    ])
    assert report["comparisons"] == 2
    assert report["ties"] == 1
    assert report["wins"] == 1


def test_reference_set_is_not_a_single_gold_video():
    reference = ReferenceOutcome(acceptable_ranges=[{"start_ns": 0, "end_ns": 1_000_000_000}], excellent_shot_ids=["expert_a"], unacceptable_errors=["subject_cut"], adjudication_status="RESOLVED")
    assert reference.adjudication_status in {"UNREVIEWED", "RESOLVED"}
```

- [ ] **Step 2: 实现严格模型和统计**

L0 包含任务完成、成片保留、修改、处理时间、复用和分享；L1 包含高光/逻辑/效果 MOS 与盲测；L2 包含感知、候选、规划、渲染、工程；L3 包含意图、偏好、多轮改善、校准和拒答。所有真实汇总要求 reviewer/provenance，空数据状态 UNCHECKED 而不是 0 分。ReferenceOutcome 支持多个可接受区间、优秀样本和明确不可接受错误。

- [ ] **Step 3: 运行评价回归**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest uep/tests/test_evaluation.py uep/tests/test_planning_benchmark.py 360-agent/tests/test_discovery_metrics.py -v`  
Expected: 全部 PASS；平局进入分母，Synthetic 不得标 REAL_WORLD_GOLD。

---

### Task 9: PRODUCT-001 本地双模式产品壳与独立 Skill 安装

**Files:**
- Create: `360-agent/src/agent360/web_app.py`
- Create: `360-agent/src/agent360/static/index.html`
- Modify: `360-agent/src/agent360/cli.py`
- Modify: `360-agent/src/agent360/skill_installer.py`
- Modify: `360-agent/pyproject.toml`
- Test: `360-agent/tests/test_web_app.py`
- Test: `360-agent/tests/test_skill_installer.py`

**Interfaces:**
- Produces: `vidovo serve --host 127.0.0.1 --port 8765`，本地 Automatic Edit / Creative Discovery 双模式。
- Produces: 从 installed package `importlib.resources` 读取 Skill，而非假定源码 cwd。
- Consumes: 现有 JobService、Artifact、review 与 render API。

- [ ] **Step 1: 先执行现代 Web 指南 Skill，再写产品壳失败测试**

页面只提供导入目录、自然语言任务、普通/进阶模式、风格与画幅、任务进度、候选/方案选择、成片预览和工程下载；不暴露 Graph 编辑给普通模式。API 使用 stdlib HTTP 服务与 JSON，默认仅 loopback，非 loopback 必须显式确认参数。测试使用临时端口和 `urllib.request` 实际提交/查询/审核，不只测试 HTML 字符串。

Skill 安装测试先把 package 复制到没有仓库 `skills/` 目录的临时位置，断言安装仍读取 packaged resource 且目标文件完整。

- [ ] **Step 2: 运行确认入口与资源打包失败**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_web_app.py 360-agent/tests/test_skill_installer.py -v`  
Expected: FAIL，当前无 serve 且安装依赖源码路径。

- [ ] **Step 3: 实现本地产品壳与资源打包**

服务端复用同一 JobService，不复制剪辑逻辑；静态页面无 CDN、无外部上传。普通模式只显示任务和成片，进阶模式显示 Candidate/ShotPlan 审核。`pyproject.toml` 声明 package data，安装后的 Skill 与静态资源均可读。

- [ ] **Step 4: 运行端到端 API 与安装测试**

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent/tests/test_web_app.py 360-agent/tests/test_skill_installer.py 360-agent/tests/test_cli.py -v`  
Expected: 全部 PASS；默认仅本地，审核实际改变交付。

---

### Task 10: REL-001 真实素材、全新安装与外部 Gate 回执

**Files:**
- Modify: `360-agent/src/agent360/__init__.py`
- Modify: `360-agent/pyproject.toml`
- Modify: `uep/src/uep/__init__.py`
- Modify: `uep/pyproject.toml`
- Create: `docs/release-v1.5.2.md`
- Modify: `docs/vidovo-external-blockers.md`
- Modify: `docs/vidovo-roadmap-and-backlog.md`

**Interfaces:**
- Produces: v1.5.1 工程候选回执，区分本地实测与外部验收。

- [ ] **Step 1: 全量回归**

Run: `PYTHONPATH=uep/src .venv312/bin/python -m pytest uep`  
Expected: 全部 PASS。

Run: `PYTHONPATH=uep/src:360-agent/src .venv312/bin/python -m pytest 360-agent`  
Expected: 全部 PASS，无新增未解释失败。

- [ ] **Step 2: 真实双品牌默认 Edit**

Run: `AGENT360_RUNTIME_DIR=artifacts/v151/runtime .venv312/bin/vidovo edit samples/camera_raw --uep --no-reel`  
Expected: 不再处理 50 帧；回执 coverage=1.0，真实视觉 Gate 来自 MAE；MP4/UEP/OTIO/XML/Proof 完整。若原厂后端、时间或许可证阻塞，记录具体错误，不降级成 50 帧伪验收。

- [ ] **Step 3: 审核、重取景故障与真实视频端到端**

对真实 job 改变一个候选/方案，确认只重渲目标并生成 v2；注入失败确认旧 MP4 hash 不变。用合成连续视频走默认空间链路并检查首中尾视觉 MAE、音频和 reel。

- [ ] **Step 4: 全新环境安装**

在 ignored artifacts 下新建 Python 3.12 venv，安装 `./uep[test]` 与 `./360-agent[test]`，重跑两套 pytest、`vidovo version`、`vidovo doctor`、独立 Skill 安装和本地产品壳冒烟；记录版本与准确测试数。

- [ ] **Step 5: 写回执并保持外部门禁**

真实 VLM 效果/成本、双人 Gold Set/MOS、10 分钟/1 小时、Premiere/Resolve 宿主、GPU/原厂对照、端手机部署、特效/模板完整消费产品、分发许可和真实用户商业验证均按实际证据标 UNCHECKED/BLOCKED。版本号更新只代表工程候选，不代表 G5 或商业发布通过。
