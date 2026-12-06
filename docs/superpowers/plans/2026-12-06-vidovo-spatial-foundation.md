# Vidovo Spatial Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 OVO Lab · Vidovo 交付可复用的 Timebase、CoordinateFrameGraph、Vidovo Spatial Graph、Adaptive Viewport、Real-world Gold Set 与 Performance Baseline。

**Architecture:** UEP Core 只处理时间、媒体、坐标、轨迹、渲染与命名空间扩展。Vidovo Extension 独立拥有 Spatial Graph、Candidate Pool 和 Shot Intent；Graph 通过 `org.ovolab.vidovo` 扩展写入 UEP Package，UEP 不导入 Vidovo 业务模型。

**Tech Stack:** Python 3.12、Pydantic 2、NumPy、PyAV、OpenTimelineIO、pytest、现有 FFmpeg/INSV/OpenOSV 后端。

## Global Constraints

- 主架构冻结为 Understand → Plan → Render；MP4 默认交付，UEP/NLE 按需生成。
- UEP Core 不得 import `agent360` 的 Object、Event、Candidate、Shot Intent 或 Preference。
- 右手系，前方 +Z、右方 +X、上方 +Y；单位四元数 WXYZ；FOV 字段为 `hfov_rad`。
- TimeMap 与 CoordinateFrameGraph 分离；没有可靠深度时不得伪造 World XYZ。
- 数学投影误差与真实图像检测误差分开验收；`1e-6 rad` 只用于 GEO-001A。
- Graph 证据状态使用 OBSERVED / INFERRED / UNKNOWN / CONFLICTED / HUMAN_VERIFIED。
- Candidate Pool、Selected Highlights、Shot Plan、RenderRecipe 分离；首版运镜只承诺 Static / Follow / Reveal。
- 所有新代码先写失败测试并确认原因，再写最小实现；既有基线冻结任务使用真实回归证据。
- 两个测试目录分别运行；当前工作区不是 Git 仓库，不执行 commit，不修改工作区外文件。
- V1.2 不接入真实 VLM，不实现高级 Shot Planning，不扩大 NLE 合并范围。

---

### Task 1: BASE-001 冻结 V1.1 基线

**Files:**
- Create: `uep/benchmark/v11_baseline_freeze.json`
- Create: `docs/vidovo-v11-known-issues.md`
- Test: 现有 `uep/tests/` 与 `360-agent/tests/`

**Interfaces:**
- Consumes: 当前 V1.1.0 源码、`samples/camera_raw`、现有 RAW 后端。
- Produces: 后续所有工单共同引用的 `baseline_id`、依赖版本和回归证据。

- [ ] **Step 1: 运行基线测试**

Run: `.venv312/bin/python -m pytest uep/tests`  
Expected: 全部 PASS，记录准确数量与警告。

Run: `.venv312/bin/python -m pytest 360-agent/tests`  
Expected: 全部 PASS，记录准确数量。

- [ ] **Step 2: 运行新的双品牌基线任务**

Run: `AGENT360_RUNTIME_DIR=artifacts/v12/baseline .venv312/bin/360agent edit samples/camera_raw --uep --no-reel`  
Expected: `DELIVERED`，两品牌 MP4、UEP、Premiere XML、Resolve OTIO 和 Proof Bundle 均存在。

- [ ] **Step 3: 验证原始素材和工程结构**

运行 `uep validate`，断言 Schema/Structure 为 PASS、Host 为 UNCHECKED；比较任务前后 RAW SHA-256，确认原片未修改。

- [ ] **Step 4: 记录依赖和已知问题**

回执记录 Python、UEP、Agent、MCP、Pydantic、FFmpeg、OpenOSV、INSV Studio 版本及任务 ID。已知问题至少包含 GEO 检测、品牌颜色硬编码、长素材未验证、宿主未验证和分发许可。

- [ ] **Step 5: 冻结基线**

只有测试和真实任务均通过才写 `status=FROZEN`；否则 BASE-001 保持 Blocked，后续任务不得把旧故障误报为新架构回归。

---

### Task 2: TIME-001 建立显式 TimeMap

**Files:**
- Modify: `uep/src/uep/temporal.py`
- Create: `uep/specs/temporal/time-map.schema.json`
- Modify: `uep/specs/temporal/clock-alignment.schema.json`
- Test: `uep/tests/test_temporal.py`

**Interfaces:**
- Consumes: 现有 `ClockAlignment.fit_affine` 与原始 PTS/IMU anchors。
- Produces: `TimeMap`、`fit_verified_affine(source_clock, anchors, max_residual_p95_ns)`。

- [ ] **Step 1: 写非线性漂移不得误报 VERIFIED 的失败测试**

```python
def test_nonlinear_clock_error_is_not_verified_as_affine():
    from uep.temporal import fit_verified_affine

    alignment = fit_verified_affine(
        "imu_raw_ns",
        [ClockAnchor(sensor_tick=index, media_time_ns=index + index * index) for index in range(5)],
        max_residual_p95_ns=2,
    )

    assert alignment.status == "FAILED"
    assert alignment.residual_p95_ns > 2
```

- [ ] **Step 2: 确认接口缺失**

Run: `.venv312/bin/python -m pytest uep/tests/test_temporal.py::test_nonlinear_clock_error_is_not_verified_as_affine -v`  
Expected: FAIL with `ImportError`。

- [ ] **Step 3: 实现残差门槛和 TimeMap 容器**

```python
class TimeMap(BaseModel):
    schema_: Literal["uep.time-map/1"] = Field(default="uep.time-map/1", alias="schema")
    video: ClockAlignment
    audio: Optional[ClockAlignment] = None
    imu: Optional[ClockAlignment] = None
    status: Literal["UNCHECKED", "ESTIMATED", "VERIFIED", "FAILED"] = "UNCHECKED"


def fit_verified_affine(source_clock, anchors, max_residual_p95_ns):
    alignment = ClockAlignment.fit_affine(source_clock, anchors)
    if alignment.residual_p95_ns <= max_residual_p95_ns:
        return alignment.model_copy(update={"status": "VERIFIED", "confidence": 1.0})
    return alignment.model_copy(update={"status": "FAILED", "confidence": 0.0})
```

保留原始 anchors 和残差；不得把 FAILED 对齐用于后续 Graph 的稳定参考系映射。

- [ ] **Step 4: 运行现有与新增时间测试**

Run: `.venv312/bin/python -m pytest uep/tests/test_temporal.py -v`  
Expected: 既有 affine 漂移测试与新增非线性拒绝测试均 PASS。

- [ ] **Step 5: 验证双品牌真实时间映射**

分别生成视频/音频/IMU TimeMap，记录采样率、原始时基、偏移、漂移、P95 残差和缺失状态；真实数据不足时保持 ESTIMATED 或 UNCHECKED。

---

### Task 3: COORD-001 统一 CoordinateFrameGraph

**Files:**
- Modify: `uep/specs/spatial/conventions.json`
- Create: `uep/specs/spatial/coordinate-frame-graph.schema.json`
- Modify: `uep/src/uep/spatial.py`
- Test: `uep/tests/test_spatial.py`

**Interfaces:**
- Consumes: 现有 `FrameGraph` 与投影坐标。
- Produces: `CoordinateFrameGraph` 和固定角色 `sensor/body/camera_optical/horizon/reference/erp/viewport`。

- [ ] **Step 1: 写 +Y 与帧角色失败测试**

```python
def test_coordinate_spec_uses_y_up_and_named_frames():
    from uep.spatial import CoordinateFrameGraph

    graph = CoordinateFrameGraph()
    graph.add_frame("camera_optical", "camera_optical")
    graph.add_frame("horizon", "horizon")

    assert graph.role_of("camera_optical") == "camera_optical"
    assert graph.role_of("horizon") == "horizon"
    assert CoordinateFrameGraph.optical_up_axis() == [0, 1, 0]
```

- [ ] **Step 2: 确认接口不存在且旧规范冲突**

Run: `.venv312/bin/python -m pytest uep/tests/test_spatial.py::test_coordinate_spec_uses_y_up_and_named_frames -v`  
Expected: FAIL with `ImportError`；同时记录 `conventions.json` 的 `y=down` 与代码 `+Y=up` 冲突。

- [ ] **Step 3: 实现命名角色并修正规范**

```python
class CoordinateFrameGraph(FrameGraph):
    ROLES = {"sensor", "body", "camera_optical", "horizon", "reference", "erp", "viewport"}

    def __init__(self):
        super().__init__()
        self._roles = {}

    def add_frame(self, frame_id, role):
        if role not in self.ROLES:
            raise ValueError(f"unknown coordinate frame role: {role}")
        self._roles[frame_id] = role

    def role_of(self, frame_id):
        return self._roles[frame_id]

    @staticmethod
    def optical_up_axis():
        return [0, 1, 0]
```

将 `conventions.json` 的 `optical_axes.y` 改为 `up`；增加测试确保文档、投影和 `rotate_vector` 使用同一方向。

- [ ] **Step 4: 运行空间和投影回归**

Run: `.venv312/bin/python -m pytest uep/tests/test_spatial.py uep/tests/test_reproject.py -v`  
Expected: PASS；不得通过翻转实际视频来掩盖规范修改。

- [ ] **Step 5: 冻结坐标约定**

保存 Coordinate System Spec 版本与哈希；GRAPH-001 只能引用此版本，不得另建一套 frame 名称。

---

### Task 4: GEO-001A 验证数学投影真值

**Files:**
- Modify: `uep/src/uep/reproject.py`
- Test: `uep/tests/test_reproject.py`

**Interfaces:**
- Produces: `direction_to_equirectangular(direction) -> (u, v)`；复用 `equirectangular_direction(u, v)`。

- [ ] **Step 1: 写多方向正反变换失败测试**

```python
@pytest.mark.parametrize("direction", [
    [0, 0, 1], [1, 0, 0], [0, 0, -1], [-1, 0, 0],
    [0, 1, 0], [0, -1, 0], [1, 1, 1],
])
def test_direction_equirectangular_roundtrip(direction):
    from uep.reproject import direction_to_equirectangular

    expected = np.asarray(direction, dtype=float)
    expected /= np.linalg.norm(expected)
    u, v = direction_to_equirectangular(expected)
    actual = equirectangular_direction(u, v)

    angle = np.arccos(np.clip(np.dot(expected, actual), -1, 1))
    assert angle <= 1e-6
```

- [ ] **Step 2: 确认反变换接口缺失**

Run: `.venv312/bin/python -m pytest uep/tests/test_reproject.py::test_direction_equirectangular_roundtrip -v`  
Expected: FAIL with `ImportError`。

- [ ] **Step 3: 实现反变换并处理极区**

```python
def direction_to_equirectangular(direction):
    vector = np.asarray(direction, dtype=np.float64)
    if vector.shape != (3,) or not np.isfinite(vector).all() or np.linalg.norm(vector) < 1e-12:
        raise ValueError("direction must be a finite non-zero XYZ vector")
    vector /= np.linalg.norm(vector)
    x, y, z = vector
    u = np.arctan2(x, z) / (2 * math.pi) + 0.5
    v = np.arcsin(np.clip(y, -1, 1)) / math.pi + 0.5
    return float(u), float(v)
```

- [ ] **Step 4: 运行数学与投影全部测试**

Run: `.venv312/bin/python -m pytest uep/tests/test_reproject.py uep/tests/test_spatial.py -v`  
Expected: 所有方向误差 ≤1e-6 rad，极区无 NaN。

- [ ] **Step 5: 写独立数学回执**

保存每个测试方向、误差、极区/接缝结果；只有本任务 PASS 才允许 GEO-001B 开始。

---

### Task 5: GEO-001B 修正检测映射与多视角关联

**Files:**
- Modify: `uep/src/uep/tracking.py:74-147`
- Test: `uep/tests/test_tracking.py`

**Interfaces:**
- Consumes: GEO-001A、`render_perspective`、`perspective_rays`。
- Produces: `direction_xyz`、分辨率对应的检测误差、重叠视角去重。

- [ ] **Step 1: 写分辨率对应的侧后方检测失败测试**

```python
def test_side_subject_is_projected_once_with_resolution_aware_error():
    frame = np.zeros((32, 64, 3), dtype=np.uint8)
    frame[10:14, 48:52, :] = 255

    detections = detect_spherical_subjects(frame, WHITE_TARGET, 0)

    assert len(detections) == 1
    actual = np.asarray(detections[0]["direction_xyz"])
    expected = np.asarray([1.0, 0, 0])
    angle = np.arccos(np.clip(np.dot(actual, expected), -1, 1))
    assert angle <= 2 * (2 * np.pi / frame.shape[1])
```

- [ ] **Step 2: 确认当前实现因重复 ERP 和字段缺失失败**

Run: `.venv312/bin/python -m pytest uep/tests/test_tracking.py::test_side_subject_is_projected_once_with_resolution_aware_error -v`  
Expected: FAIL；不是用 `1e-6` 修改测试来迫使通过。

- [ ] **Step 3: 实现真实透视检测和球面去重**

```python
def _angular_distance(left, right):
    return float(np.arccos(np.clip(np.dot(left, right), -1, 1)))


def _deduplicate_detections(detections):
    result = []
    for detection in sorted(detections, key=lambda item: item["signal_strength"], reverse=True):
        if all(_angular_distance(detection["direction_xyz"], item["direction_xyz"]) >= 0.05 for item in result):
            result.append(detection)
    return result
```

`detect_spherical_subjects` 的每个方向必须执行：

```python
view = render_perspective(rgb, 180, 90, math.pi / 2, quaternion)
rays = perspective_rays(view.shape[1], view.shape[0], math.pi / 2)
directions = np.einsum("...i,ji->...j", rays, quaternion_to_matrix(quaternion), optimize=False)
```

保留现有 HSV mask、连通域、`min_area_fraction`、bbox 和真实 `angular_radius_rad` 计算；检测输出 `direction_xyz`，旧 `direction_wxyz` 仅在迁移期保留等值兼容。

- [ ] **Step 4: 运行接缝、极区、对跖和关联测试**

Run: `.venv312/bin/python -m pytest uep/tests/test_tracking.py uep/tests/test_viewpoints.py -v`  
Expected: PASS；同一对象不因重叠视角或 ERP 接缝重复，对跖方向不被去重。

- [ ] **Step 5: 记录真实误差**

报告输入分辨率、等效像素、角度误差和标注不确定性；真实 Gold Set 未校准时只声明初始 1–2 像素目标，不宣称生产精度。

---

### Task 6: EVAL-001 分离 Synthetic Fixtures 与 Real-world Gold Set

**Files:**
- Modify: `uep/src/uep/evaluation.py`
- Create: `uep/specs/evaluation/benchmark-manifest.schema.json`
- Create: `uep/fixtures/benchmark/annotation_guide.md`
- Test: `uep/tests/test_evaluation.py`

**Interfaces:**
- Produces: `SubjectAnnotation`、`ShotAnnotation`、`BenchmarkManifest`；Shot 实评仅在 V1.4 使用。

- [ ] **Step 1: 写标注来源和双人复核失败测试**

```python
def test_benchmark_manifest_separates_fixture_and_real_gold():
    from uep.evaluation import BenchmarkManifest

    manifest = BenchmarkManifest(
        asset_id="dji_sample_001",
        source_kind="REAL_WORLD_GOLD",
        events=[],
        subjects=[{"subject_id": "person_001", "reviewer": "reviewer-a", "observations": []}],
        views=[],
        shots=[{"shot_id": "shot_001", "intent": "Follow", "mos": 4, "reviewer": "reviewer-b"}],
        independent_reviewers=["reviewer-a", "reviewer-b"],
        adjudication_status="RESOLVED",
    )

    assert manifest.source_kind == "REAL_WORLD_GOLD"
    assert manifest.shots[0].intent == "Follow"
```

- [ ] **Step 2: 确认模型缺失**

Run: `.venv312/bin/python -m pytest uep/tests/test_evaluation.py::test_benchmark_manifest_separates_fixture_and_real_gold -v`  
Expected: FAIL with `ImportError`。

- [ ] **Step 3: 实现严格模型**

```python
class SubjectAnnotation(EvaluationModel):
    subject_id: str
    reviewer: str
    observations: List[dict]


class ShotAnnotation(EvaluationModel):
    shot_id: str
    intent: Literal["Static", "Follow", "Reveal"]
    mos: int = Field(ge=1, le=5)
    reviewer: str


class BenchmarkManifest(EvaluationModel):
    schema_: Literal["uep.benchmark-manifest/1"] = Field(default="uep.benchmark-manifest/1", alias="schema")
    asset_id: str
    source_kind: Literal["SYNTHETIC_FIXTURE", "REAL_WORLD_GOLD"]
    events: List[EventAnnotation]
    subjects: List[SubjectAnnotation]
    views: List[dict]
    shots: List[ShotAnnotation]
    independent_reviewers: List[str] = Field(min_length=2)
    adjudication_status: Literal["UNREVIEWED", "RESOLVED"]
```

标注指南覆盖 Asset、Object、Track、Event、View、Shot、遮挡、畸变、主体完整率、分歧解决与“未选择不等于负样本”。

- [ ] **Step 4: 运行评价与 Schema 测试**

Run: `.venv312/bin/python -m pytest uep/tests/test_evaluation.py uep/tests/test_schemas.py -v`  
Expected: PASS；Lead/Sweep 不进入当前标注合同。

- [ ] **Step 5: 建立真实 Gold Set**

对授权 DJI/INSV 样本执行双人标注并解决分歧；真实标注未完成时 EVAL-001 和 V1.2 Gate 保持 In Progress，不用 Synthetic Fixture 替代。

---

### Task 7: GRAPH-001 定义 Vidovo Spatial Graph 与对象生命周期

**Files:**
- Create: `360-agent/src/agent360/spatial/__init__.py`
- Create: `360-agent/src/agent360/spatial/graph.py`
- Create: `360-agent/specs/spatial/spatial-graph.schema.json`
- Test: `360-agent/tests/test_spatial_graph.py`

**Interfaces:**
- Produces: `Provenance`、`Observation`、`ObjectTrack`、`ObjectNode`、`EventNode`、`SpatialRelation`、`SpatialGraph`。
- Consumes: TIME-001 与 COORD-001 的版本号，不导入 UEP 业务以外的模型。

- [ ] **Step 1: 写对象轨迹与推断状态失败测试**

```python
import pytest


@pytest.fixture
def graph():
    from agent360.spatial.graph import Observation, ObjectNode, ObjectTrack, SpatialGraph

    observation = Observation(
        observation_id="obs_001",
        media_time_ns=0,
        direction_xyz=[0, 0, 1],
        observation_type="DETECTION",
        status="INFERRED",
        confidence=0.7,
        provenance={"source": "vlm", "model_version": "model_x", "analysis_recipe_version": "v1"},
    )
    graph = SpatialGraph(
        graph_id="graph_001",
        graph_revision=1,
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
        objects=[ObjectNode(object_id="person_001", tracks=[ObjectTrack(track_id="track_001", observations=[observation])])],
    )

    return graph


def test_graph_keeps_object_track_identity_and_inferred_provenance(graph):
    assert graph.objects[0].tracks[0].observations[0].status == "INFERRED"
    assert graph.objects[0].object_id == "person_001"
```

- [ ] **Step 2: 确认 Vidovo Graph 模块缺失**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_spatial_graph.py -v`  
Expected: FAIL with `ModuleNotFoundError`。

- [ ] **Step 3: 实现 Graph 核心模型**

```python
class Provenance(BaseModel):
    source: str
    model_version: Optional[str] = None
    analysis_recipe_version: str


class Observation(BaseModel):
    observation_id: str
    media_time_ns: int = Field(ge=0)
    direction_xyz: Tuple[float, float, float]
    angular_radius_rad: float = Field(default=0, ge=0)
    observation_type: Literal["DETECTION", "PREDICTION"]
    status: Literal["OBSERVED", "INFERRED", "UNKNOWN", "CONFLICTED", "HUMAN_VERIFIED"]
    confidence: Optional[float] = Field(default=None, ge=0, le=1)
    evidence_refs: List[str] = Field(default_factory=list)
    provenance: Provenance


class ObjectTrack(BaseModel):
    track_id: str
    observations: List[Observation]
    association_confidence: Optional[float] = Field(default=None, ge=0, le=1)


class ObjectNode(BaseModel):
    object_id: str
    object_type: str = "UNKNOWN"
    tracks: List[ObjectTrack] = Field(default_factory=list)
    status: Literal["OBSERVED", "INFERRED", "UNKNOWN", "CONFLICTED", "HUMAN_VERIFIED"] = "UNKNOWN"


class SpatialGraph(BaseModel):
    schema_: Literal["org.ovolab.vidovo.spatial-graph/1"] = Field(default="org.ovolab.vidovo.spatial-graph/1", alias="schema")
    graph_id: str
    graph_revision: int = Field(ge=1)
    source_asset_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    time_map_version: str
    calibration_version: str
    analysis_recipe_version: str
    created_at: str
    parent_revision: Optional[int] = None
    objects: List[ObjectNode] = Field(default_factory=list)
    events: List[dict] = Field(default_factory=list)
    relations: List[dict] = Field(default_factory=list)
    status: Literal["OBSERVED", "INFERRED", "UNKNOWN", "CONFLICTED", "HUMAN_VERIFIED"] = "UNKNOWN"
```

`asset_id` 可由 graph_id 命名空间或额外字段显式保存；Object ID 只在该 Source Asset/分析会话内有效，不进行现实人物身份识别。

- [ ] **Step 4: 运行 Graph 与 UEP 依赖边界测试**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_spatial_graph.py -v`  
Expected: PASS；并用 Grep 验证 `uep/src` 没有 `agent360.spatial` import。

- [ ] **Step 5: 校验 Schema 和身份规则**

新增重复 ID、空轨迹、非法方向、低置信度关联和 UNKNOWN 测试；未确认身份不得自动合并。

---

### Task 8: GRAPH-003 增加 Revision、Merge/Split 与缓存失效

**Files:**
- Modify: `360-agent/src/agent360/spatial/graph.py`
- Test: `360-agent/tests/test_spatial_graph.py`

**Interfaces:**
- Produces: `revise_graph(graph, changes)`、`merge_objects(graph, source_ids, target_id)`、`split_object(graph, object_id, track_ids, new_object_id)`、`analysis_cache_key(graph)`。

- [ ] **Step 1: 写修订链与缓存键失败测试**

```python
def test_revision_preserves_parent_and_analysis_changes_invalidate_cache():
    from agent360.spatial.graph import analysis_cache_key, revise_graph

    revised = revise_graph(graph, {"analysis_recipe_version": "analysis_v2"})

    assert revised.graph_revision == graph.graph_revision + 1
    assert revised.parent_revision == graph.graph_revision
    assert analysis_cache_key(revised) != analysis_cache_key(graph)
```

- [ ] **Step 2: 确认修订接口缺失**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_spatial_graph.py::test_revision_preserves_parent_and_analysis_changes_invalidate_cache -v`  
Expected: FAIL with `ImportError`。

- [ ] **Step 3: 实现 Revision 和稳定缓存键**

```python
def revise_graph(graph, changes):
    return graph.model_copy(update={
        **changes,
        "graph_revision": graph.graph_revision + 1,
        "parent_revision": graph.graph_revision,
    })


def analysis_cache_key(graph):
    payload = {
        "source_asset_hash": graph.source_asset_hash,
        "time_map_version": graph.time_map_version,
        "calibration_version": graph.calibration_version,
        "analysis_recipe_version": graph.analysis_recipe_version,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()
```

Merge 将指定对象的 tracks 合并并生成新 Revision；Split 将指定 track_ids 移到 new_object_id。两者都保留原 Revision、证据和 Provenance，不修改历史文件。

- [ ] **Step 4: 运行 Merge/Split 与失效测试**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_spatial_graph.py -v`  
Expected: PASS；素材、TimeMap、Calibration、Analysis Recipe 任一变化均改变缓存键。

- [ ] **Step 5: 验证未变化部分可复用**

对仅新增用户 Shot Intent 的操作，断言 `analysis_cache_key` 不变且无需重新感知；对 Graph 人工修正则产生新 Revision。

---

### Task 9: GRAPH-002 通过 UEP Extension 持久化和复用

**Files:**
- Modify: `uep/src/uep/project.py`
- Create: `360-agent/src/agent360/spatial/persistence.py`
- Test: `uep/tests/test_project.py`
- Test: `360-agent/tests/test_spatial_graph.py`

**Interfaces:**
- Consumes: Vidovo `SpatialGraph.model_dump(mode="json", by_alias=True)`。
- Produces: UEP `save_extension(namespace, document_id, payload)` / `read_extension(namespace, document_id)`；Vidovo `load_or_build_graph(project, graph, builder)`。

- [ ] **Step 1: 写 UEP 不理解业务语义的扩展失败测试**

```python
def test_uep_stores_opaque_vidovo_extension(tmp_path):
    project = UEPProject.create(tmp_path / "extension.uep", "Extension")
    payload = {"schema": "org.ovolab.vidovo.spatial-graph/1", "graph_id": "graph_001"}

    project.save_extension("org.ovolab.vidovo", "spatial_graph", payload)

    assert project.read_extension("org.ovolab.vidovo", "spatial_graph") == payload
```

- [ ] **Step 2: 确认通用 Extension API 缺失**

Run: `.venv312/bin/python -m pytest uep/tests/test_project.py::test_uep_stores_opaque_vidovo_extension -v`  
Expected: FAIL with `AttributeError`。

- [ ] **Step 3: 实现安全的命名空间扩展读写**

```python
def _extension_path(self, namespace, document_id):
    for value in (namespace, document_id):
        if not value or any(character not in "abcdefghijklmnopqrstuvwxyz0123456789_.-" for character in value):
            raise ValueError("extension namespace and document id must use lowercase safe characters")
    return self.path / "extensions" / namespace / f"{document_id}.json"


def save_extension(self, namespace, document_id, payload):
    path = self._extension_path(namespace, document_id)
    _write_json(path, payload)


def read_extension(self, namespace, document_id):
    return json.loads(self._extension_path(namespace, document_id).read_text(encoding="utf-8"))
```

UEP 只检查 JSON 可序列化性，不导入或实例化 SpatialGraph；Vidovo 在 `persistence.py` 自行完成 Schema 校验。

- [ ] **Step 4: 运行 Package 与复用测试**

Run: `.venv312/bin/python -m pytest uep/tests/test_project.py 360-agent/tests/test_spatial_graph.py -v`  
Expected: PASS；第二次 `load_or_build_graph` 不调用 builder。

- [ ] **Step 5: 验证 Revision 不被覆盖丢失**

每个 Revision 使用独立文档 `spatial_graph_r{graph_revision}`；另写 `spatial_graph_latest`，内容仅包含 `graph_id`、`graph_revision` 和当前 `document_id`。读取历史时访问对应 Revision 文档，读取最新时先解析 latest 指针，禁止用 Revision 2 覆盖 Revision 1。

---

### Task 10: VIEW-001 实现按需 Viewport Evidence

**Files:**
- Create: `360-agent/src/agent360/spatial/viewport.py`
- Test: `360-agent/tests/test_viewport.py`

**Interfaces:**
- Consumes: UEP `SphericalStream`、`render_perspective`、`quaternion_from_direction`。
- Produces: `ViewportRequest`、`ViewportEvidence`、`render_viewport_evidence(stream, request, output_directory)`。

- [ ] **Step 1: 写只生成请求视角和时间的失败测试**

```python
def test_viewport_is_generated_only_for_requested_direction_and_times(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    request = ViewportRequest(
        request_id="viewport_001",
        asset_id="asset_001",
        direction_xyz=[1, 0, 0],
        hfov_rad=math.pi / 2,
        media_times_ns=[0, 400_000_000],
        width=64,
        height=64,
    )
    with EquirectangularSphericalStream(source) as stream:
        evidence = render_viewport_evidence(stream, request, tmp_path / "evidence")

    assert len(evidence.files) == 2
    assert all(Path(path).is_file() for path in evidence.files)
```

- [ ] **Step 2: 确认 Vidovo Viewport 接口缺失**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_viewport.py -v`  
Expected: FAIL with `ImportError`。

- [ ] **Step 3: 实现确定性证据生成**

```python
def render_viewport_evidence(stream, request, output_directory):
    output_directory.mkdir(parents=True, exist_ok=True)
    quaternion = quaternion_from_direction(request.direction_xyz)
    files = []
    for index, media_time_ns in enumerate(request.media_times_ns):
        frame = stream.read_frame(media_time_ns)
        view = render_perspective(frame.rgb, request.width, request.height, request.hfov_rad, quaternion)
        path = output_directory / f"{request.request_id}_{index:02d}.jpg"
        Image.fromarray(view).save(path)
        files.append(str(path))
    return ViewportEvidence(
        request_id=request.request_id,
        asset_id=request.asset_id,
        files=files,
        media_times_ns=request.media_times_ns,
        quaternion_wxyz=quaternion.tolist(),
        hfov_rad=request.hfov_rad,
        status="OBSERVED",
    )
```

`ViewportRequest` 对 direction、时间和尺寸做严格校验；Evidence 保存请求哈希、坐标版本和文件哈希。

- [ ] **Step 4: 运行 Viewport 与 UEP 投影回归**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_viewport.py uep/tests/test_reproject.py -v`  
Expected: PASS；不生成默认固定六面。

- [ ] **Step 5: 验证证据复用**

相同请求重复生成相同哈希；不同方向、FOV、Graph Revision 或 Coordinate Version 不错用旧证据。

---

### Task 11: DISC-001 交付独立 Discovery Mode

**Files:**
- Modify: `360-agent/src/agent360/jobs.py`
- Modify: `360-agent/src/agent360/mcp_server.py`
- Modify: `360-agent/src/agent360/job_executor.py`
- Modify: `360-agent/skills/360-editing/SKILL.md`
- Test: `360-agent/tests/test_jobs.py`
- Test: `360-agent/tests/test_output_contract.py`
- Test: `360-agent/tests/test_mcp_server.py`

**Interfaces:**
- Produces: `JobManifest.mode: Literal["discovery", "edit"] = "edit"`。
- Produces: MCP `submit_discovery_job(source_directory, task, preferences=None, budget=None)`。
- Produces: `build_discovery_pool(visual_candidates, sensor_candidates, graph)`。

- [ ] **Step 1: 写默认不全选失败测试**

```python
def test_discovery_candidates_are_not_selected_by_default():
    from agent360.job_executor import build_discovery_pool
    from agent360.spatial.graph import SpatialGraph

    graph = SpatialGraph(
        graph_id="graph_001",
        graph_revision=1,
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
    )
    report = build_discovery_pool(
        [{"candidate_id": "visual_001", "source_range_ns": [0, 200_000_000], "event": {"type": "visual_change"}}],
        [],
        graph,
    )

    assert report["selected_highlights"] == []
    assert report["candidates"][0]["status"] == "UNKNOWN"
    assert report["candidates"][0]["source_signals"] == ["visual_change"]
    assert report["candidates"][0]["spatial_graph_id"] == graph.graph_id
```

- [ ] **Step 2: 确认构建器缺失**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_output_contract.py::test_discovery_candidates_are_not_selected_by_default -v`  
Expected: FAIL with `ImportError`。

- [ ] **Step 3: 实现来源保留和 Discovery 分支**

```python
def build_discovery_pool(visual_candidates, sensor_candidates, graph):
    candidates = []
    for source in [*visual_candidates, *sensor_candidates]:
        signal = source["event"]["type"]
        candidates.append({
            **source,
            "event": {"type": "UNKNOWN", "description": "Unverified candidate signal"},
            "source_signals": [signal],
            "spatial_graph_id": graph.graph_id,
            "graph_revision": graph.graph_revision,
            "status": "UNKNOWN",
        })
    return {
        "schema": "org.ovolab.vidovo.discovery-pool/1",
        "spatial_graph_id": graph.graph_id,
        "graph_revision": graph.graph_revision,
        "candidates": candidates,
        "selected_highlights": [],
        "selection_status": "NOT_STARTED",
    }
```

两种模式删除品牌 RED/BLUE 判断，统一消费 Graph。Discovery 保存 Graph、Viewport 低清证据和 Candidate Pool 后交付，不自动 SELECTED、不进入高渲；显式 edit 自动执行也不得把技术候选标为 HUMAN_VERIFIED。

- [ ] **Step 4: 运行 Job、MCP 与输出回归**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_jobs.py 360-agent/tests/test_mcp_server.py 360-agent/tests/test_output_contract.py -v`  
Expected: PASS；MCP 能获取 candidate_pool、spatial_graph 和 viewport evidence。

- [ ] **Step 5: 更新 Skill 合同**

明确先 Discovery、后选择、再渲染；找不到充分证据时允许 UNKNOWN/abstain，不把传感器或颜色信号写成动作事实。

---

### Task 12: PERF-001 先测量再优化

**Files:**
- Create: `uep/benchmark/perf_001_baseline.json`
- Create: `uep/benchmark/perf_001_optimized.json`
- Modify: `uep/src/uep/media.py:134-154`
- Modify: `uep/src/uep/discovery.py:52-113`
- Test: `uep/tests/test_media_streams.py`

**Interfaces:**
- Produces: `EquirectangularSphericalStream.clear_frame_cache()`；冷/热缓存分项指标。

- [ ] **Step 1: 先记录未优化基线**

使用同一真实 10 分钟授权素材，分别记录冷/热缓存下解码、拼接、投影、内存和总耗时；没有 10 分钟素材时只记录短片并把 10 分钟 Gate 标为 Blocked。

- [ ] **Step 2: 根据 profile 写重复读取失败测试**

```python
def test_repeated_frame_read_uses_cache_without_reopening(monkeypatch, tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    stream = EquirectangularSphericalStream(source)
    calls = 0
    original_open = av.open

    def counted_open(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original_open(*args, **kwargs)

    monkeypatch.setattr(av, "open", counted_open)
    first = stream.read_frame(400_000_000)
    second = stream.read_frame(400_000_000)

    assert calls == 1
    np.testing.assert_array_equal(first.rgb, second.rgb)
```

Run: `.venv312/bin/python -m pytest uep/tests/test_media_streams.py::test_repeated_frame_read_uses_cache_without_reopening -v`  
Expected: FAIL，`calls == 2`。

- [ ] **Step 3: 实现有界 LRU 缓存**

```python
def clear_frame_cache(self):
    self._frame_cache.clear()


def read_frame(self, media_time_ns):
    self._check_open()
    if media_time_ns in self._frame_cache:
        frame = self._frame_cache.pop(media_time_ns)
        self._frame_cache[media_time_ns] = frame
        return frame
    frame = self._read_frame_uncached(media_time_ns)
    self._frame_cache[media_time_ns] = frame
    if len(self._frame_cache) > 8:
        self._frame_cache.popitem(last=False)
    return frame
```

添加 `from collections import OrderedDict`，构造函数初始化缓存，将原实现改名为 `_read_frame_uncached`。只有 profile 证明重复打开是瓶颈时才保留该优化；顺序 Discovery 使用单个 `iter_frames` 容器。

- [ ] **Step 4: 运行一致性与渲染回归**

Run: `.venv312/bin/python -m pytest uep/tests/test_media_streams.py uep/tests/test_discovery.py uep/tests/test_stream_render.py -v`  
Expected: PASS；缓存帧与解码帧 RGB 一致。

- [ ] **Step 5: 形成优化前后对照**

使用同一素材、同一后端和同一采样计划，分别报告冷/热耗时与资源；没有改善就回退优化，不把缓存命中率当成端到端收益。

---

### Task 13: V1.2 Gate 验收与后续释放

**Files:**
- Create: `uep/benchmark/v12_spatial_foundation_receipt.json`
- Modify: `docs/vidovo-progress-review.md`
- Modify: `docs/vidovo-roadmap-and-backlog.md`

**Interfaces:**
- Consumes: Task 1–12 的全部测试、真实素材、标注和性能证据。
- Produces: V1.2 Gate 结论；只有通过才释放 V1.3。

- [ ] **Step 1: 运行全量回归**

Run: `.venv312/bin/python -m pytest uep/tests`  
Expected: 全部 PASS。

Run: `.venv312/bin/python -m pytest 360-agent/tests`  
Expected: 全部 PASS。

- [ ] **Step 2: 执行真实双品牌 Discovery**

通过官方 MCP Client 调用 `submit_discovery_job`，验证 Graph、Candidate Pool、Viewport Evidence 和 Revision；不得自动全选或生成语义事件。

- [ ] **Step 3: 验证复用和 V1.1 兼容**

同一 Graph Revision 创建 Follow/Reveal 两个 Shot Intent，确认无需重新扫描；打开 V1.1 工程并执行导出、回读和重取景回归。

- [ ] **Step 4: 执行新环境安装验收**

在全新 Python 3.12 环境安装 `./uep[test]` 与 `./360-agent[test]`，重跑测试和 `360agent doctor`，记录实际依赖版本，不复用旧回执。

- [ ] **Step 5: 写 Gate 回执并更新状态**

回执分别列出 BASE、TIME、COORD、GEO-A、GEO-B、Graph、Viewport、Gold Set、Performance 和真实任务结果。任一必需项缺失则 V1.2 保持 In Progress/Blocked，V1.3 不得宣称开始验收。
