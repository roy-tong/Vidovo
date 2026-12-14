# Vidovo 双轨高光引擎：投影检测 + 平面高光方案

**状态：方案设计，待实施。** 现有 `agent360.highlight` 是全景六层引擎；本文定义与它平行、独立的平面高光引擎，并把“素材投影检测”提升为两条流水线之前的共同前置层。

核心原则只有一句：**先判定素材是什么，再决定用哪套理解、选片、取景、运镜和质检逻辑。** 2:1 只是提示，不是全景证明；普通 2:1 电影画幅必须能走平面路径。

---

## 0. 当前问题

现有实现的核心问题不是某一个校验分支，而是缺少“素材级投影事实源”：

1. `uep/src/uep/validation.py` 仍以画幅比例决定是否走球面校验。最近的 2:1 跳过只是启发式缓解，不是投影判定。
2. `agent360/pipeline_router.py` 用画幅比例猜全景/平面；2:1 平面片仍可能被送进空间管线。
3. `agent360/planar_pipeline.py` 目前把切段、选片和渲染放在一个模块里，平面高光还没有独立的理解与评价层。

目标不是给这三处打补丁，而是建立一条不可绕过的前置判定：

```text
Asset Ingest
  → Projection Detection（一次检测，持久化，可人工覆盖）
  → Projection Router
      ├─ PANORAMIC_EQUIRECTANGULAR → 全景六层引擎 → 球面渲染
      ├─ PLANAR                    → 平面六层引擎 → 平面裁切/稳定渲染
      ├─ DUAL_FISHEYE_RAW          → 先 stitching，再重新检测
      ├─ AMBIGUOUS                 → 阻断自动剪辑，要求用户选择
      └─ UNKNOWN                   → 阻断自动剪辑，保留证据
  → UEP Timeline Assembler（两条流水线共用）
  → Delivery / QA
```

---

## 1. 共同前置层：素材投影检测

### 1.1 投影契约

`ProjectionDescriptor` 是素材级属性，不是某个校验器临时猜出来的布尔值。

```json
{
  "schema": "org.ovolab.vidovo.projection/1",
  "asset_id": "asset_...",
  "uri": "file:///...",
  "sha256": "...",
  "width": 3840,
  "height": 1920,
  "frame_rate": {"num": 25, "den": 1},
  "duration_ns": 24440000000,
  "projection": "PANORAMIC_EQUIRECTANGULAR",
  "confidence": 0.98,
  "detector_version": "projection-v1",
  "decision_source": "CONTAINER_METADATA",
  "user_override": false,
  "evidence": [
    {"kind": "spherical_v2", "value": true, "confidence": 0.99, "detail": "sv3d/equirectangular"},
    {"kind": "aspect_ratio", "value": 2.0, "confidence": 0.2, "detail": "hint only"}
  ],
  "limitations": []
}
```

投影类型：

| 类型 | 含义 | 下游 |
| --- | --- | --- |
| `PANORAMIC_EQUIRECTANGULAR` | 已拼接 ERP 全景 | 全景引擎 |
| `PLANAR` | 普通平面视频 | 平面引擎 |
| `DUAL_FISHEYE_RAW` | 双鱼眼/RAW，尚未拼接 | 先 stitching，再重检 |
| `AMBIGUOUS` | 证据冲突，无法自动判定 | 阻断，要求用户指定 |
| `UNKNOWN` | 探测失败或文件不可读 | 阻断，不猜 |

### 1.2 检测分层

检测按证据强度从高到低，不允许画幅比例单独决定：

| 层 | 证据 | 典型强度 |
| --- | --- | --- |
| A 容器/设备元数据 | Spherical Video V1/V2、`sv3d`、XMP `ProjectionType=equirectangular`、GoPro `.360`、Insta360 `.insv`、DJI `.osv` | 极强 |
| B 几何 | 2:1 ±5%、分辨率、帧率 | 弱，仅提示 |
| C 内容 | 左右边界接缝连续性、极区拉伸、直线/消失点一致性、wrap-aware 光流 | 中到强 |
| D 模型 | 可选 VLM/分类器只看关键帧 | 中，必须记录模型与授权 |

判定规则：

```text
if 设备是 dual-fisheye/raw:            DUAL_FISHEYE_RAW
elif spherical 元数据明确:             PANORAMIC_EQUIRECTANGULAR
elif 平面内容分 >= 0.75 且全景分 <= 0.55: PLANAR
elif 全景内容分 >= 0.75 且平面分 <= 0.55: PANORAMIC_EQUIRECTANGULAR
elif 2:1 但内容证据冲突:                AMBIGUOUS
else:                                  UNKNOWN
```

`2:1` 只能贡献 0.1–0.2 的弱证据。一个 2:1 的平面电影镜头，只要接缝不连续、直线/消失点正常，应判定为 `PLANAR`。

### 1.3 内容检测的最小实现

不引入新依赖时，用 NumPy + PyAV 做确定性基线：

1. **接缝连续性**：比较第 0 列与第 W-1 列附近的梯度/颜色差；ERP 左右应连续，平面片通常不连续。
2. **极区拉伸**：顶部/底部条带的水平梯度与纹理密度；ERP 极区有明显拉伸。
3. **直线/消失点一致性**：对下采样帧做梯度方向直方图，统计水平/垂直线集中度；平面片通常更强。
4. **wrap-aware 光流**：把图像按 W/2 循环移位后做相位相关，比较边缘与中心的一致性。
5. **可选 OpenCV**：有 `cv2` 时使用 HoughLinesP/FAST；没有时退回 NumPy 基线。

每一步输出 `score` 和 `confidence`，最终写入 `evidence[]`，不只写一个标签。

### 1.4 持久化与覆盖

- 检测在 ingest 阶段执行一次，写入：
  - UEP `Asset.projection`（向后兼容，默认 `UNKNOWN`）；
  - `assets/projection/<asset_id>.json`；
  - job receipt 的 `input_projection[]`。
- `--projection auto|panoramic|planar` 允许人工覆盖；覆盖必须写 `user_override=true` 和操作者/时间。
- `AMBIGUOUS` 不自动进入任何高光引擎；CLI 返回明确选择项，不把“猜错”变成成片。

### 1.5 校验分流

UEP `validate_project` 只读投影，不再按后缀猜：

| 投影 | 视觉校验 |
| --- | --- |
| `PANORAMIC_EQUIRECTANGULAR` | 现有 `validate_stream_render` |
| `PLANAR` | `validate_planar_render`：按同一时间点裁切/缩放后比对，或标记 `UNCHECKED` |
| `DUAL_FISHEYE_RAW` | `BLOCKED`，直到 stitching 完成 |
| `AMBIGUOUS` / `UNKNOWN` | `UNCHECKED`，不伪造 PASS/FAIL |

没有投影记录的旧工程：`UNKNOWN`，视觉门 `UNCHECKED`；绝不默认全景。

---

## 2. 两条独立流水线

两条流水线只共享三样东西：

1. `ProjectionDescriptor`；
2. `EventCandidate → Highlight → EditPlan` 的外层信封；
3. UEP 时间线、渲染交付和工程导出。

它们不共享“镜头如何取景”的决策：

| 维度 | 全景引擎 | 平面引擎 |
| --- | --- | --- |
| 素材 | ERP / 双鱼眼拼接后 | 普通平面帧 |
| 事件证据 | 球面主体轨迹、接缝/极区、IMU | 镜头切分、主体框/显著性、音频、相机抖动 |
| 取景 | 虚拟相机 Yaw/Pitch/Roll/FOV | 裁切窗口 x/y/w/h |
| 运镜 | 四元数轨迹 + FOV 曲线 | 裁切路径 + 稳定/推拉 |
| 质量 | 采样比、接缝、极区、主体可见性 | 裁切安全、头部/视线留白、抖动、模糊、曝光 |
| 渲染 | 球面重投影 | 裁切/缩放/稳定 |
| 失败路由 | ADJUST_VIEWPOINT / SMOOTH_MOTION / WIDEN_FOV | REFRAME / STABILIZE / RETIME / REPLACE |

代码上建议：

```text
agent360/highlight/                 # 现有全景六层引擎（保持）
agent360/planar_highlight/          # 新增平面六层引擎
  contracts.py
  understanding.py
  evaluation.py
  framing.py
  directing.py
  editing.py
  critic.py
  engine.py
agent360/planar_pipeline.py         # 只负责渲染、组装、交付
agent360/mixed_pipeline.py          # 只负责按投影分派和拼时间线
uep/projection.py                   # 投影契约 + 检测基线 + 校验分流
```

---

## 3. 平面六层架构

```text
Planar Event Understanding
  → Planar Highlight Evaluation
  → Planar Framing Planning
  → Planar Camera Directing
  → Planar Editing
  → Planar Quality Critic
```

| 层 | 职责 | 主要输出 |
| --- | --- | --- |
| 1 Event Understanding | 镜头切分、关键帧、运动/音频/显著性信号、事件阶段 | `PlanarEventCandidate` |
| 2 Highlight Evaluation | 事件价值与镜头质量分开评分 | `PlanarHighlight` |
| 3 Framing Planning | 原画幅、中心裁切、主体安全裁切、竖屏/横屏、推近、环境宽景 | `FramingSpec` |
| 4 Camera Directing | 固定、裁切平移、推近、拉远、稳定；裁切路径与约束 | `CropPath` |
| 5 Editing | 选片、顺序、节奏、时长、原声、转场、多素材 | `PlanarEditPlan` |
| 6 Quality Critic | 主体可见、裁切安全、地平线、抖动、模糊、曝光、音画同步 | `PlanarCritic` |

### 3.1 平面 Event Understanding 基线

不依赖新模型时，用确定性基线先跑通：

1. **镜头切分**：10–15 fps 下采样，计算 HSV 直方图差、边缘变化率、帧差；阈值取 `median + 3×MAD`；闪光帧抑制；最短镜头 0.8s。
2. **关键帧**：每个镜头取 0%、25%、50%、75%、100% 五帧；用于缩略图、构图和人工审阅。
3. **运动信号**：帧差/显著性峰值，形成 `motion_peak` 窗口；不做“跳跃/扣篮”等语义断言，除非有模型证据。
4. **音频信号**：RMS 峰值、人声/欢呼/掌声分类；人声只作为证据，不直接等于高光。
5. **阶段切分**：在事件窗口内按能量曲线切 `prelude / build_up / peak / reaction / resolution`；不足 300ms 的事件折叠为单一 `peak`。
6. **主体证据**：有检测器时输出 `subject_box`/`track_id`；没有时 `subject_evidence=UNKNOWN`，只允许中心/显著性裁切，不允许声称“主体锁定”。

平面事件理解不读取球面轨迹、接缝或极区；它只消费平面帧、音频和可选检测框。

---

## 4. 对象分离

| 对象 | 回答的问题 | 不允许 |
| --- | --- | --- |
| `PlanarEventCandidate` | 发生了什么？在哪个镜头、哪个时间段？ | 因为裁切不好就删事件 |
| `PlanarHighlight` | 在用户目标下值不值得保留？ | 把运动幅度或音量峰值直接当高光 |
| `FramingSpec` | 用哪个裁切窗口和画幅呈现？ | 把事件发现和裁切绑死 |
| `PlanarShotDesign` | 最终镜头方案 | 把“裁切失败”写成“事件不精彩” |

同一个事件允许生成 `native`、`best_fit`、`wide_context` 三套完整方案；事件价值和镜头质量分别记录、分别审核。

---

## 5. 平面分类与场景

### 5.1 七类高光

与全景保持同一套类别名，便于产品层统一，但平面有自己的判定证据：

`action`、`scenery`、`emotion`、`interaction`、`discovery`、`surprise`、`achievement`。

多标签允许，例如“完成动作后庆祝”= `action + achievement`。

### 5.2 平面场景 Profile

| Profile | 典型素材 | 优先类别 | 默认画幅 | 默认节奏 |
| --- | --- | --- | --- | --- |
| `vlog` | 手机口播、旅行记录 | emotion / interaction / scenery | 9:16 / 16:9 | 中 |
| `sports` | 骑行、跑步、滑板 | action / achievement | 9:16 / 16:9 | 快 |
| `travel` | 风景、城市、公路 | scenery / discovery | 16:9 | 中慢 |
| `family` | 家庭、亲子 | emotion / interaction | 9:16 | 中 |
| `food` | 美食、探店 | discovery / scenery | 9:16 | 中 |
| `pet` | 宠物 | surprise / interaction | 9:16 | 中快 |
| `portrait` | 人像、口播、采访 | emotion / interaction | 9:16 | 慢 |
| `event` | 婚礼、聚会、演出 | emotion / interaction / achievement | 16:9 / 9:16 | 中 |

场景 Profile 只是默认策略，不是硬编码摄影定律；必须记录版本，允许真实素材校准。

---

## 6. 平面 Event Value

八个维度，0–5 分，权重合计 100%：

| 维度 | 权重 | 含义 |
| --- | ---: | --- |
| `goal_relevance` | 20% | 是否符合用户目标 |
| `event_importance` | 20% | 事件重要性、结果、证据强度 |
| `action_emotion_intensity` | 15% | 动作、情绪、互动强度 |
| `visual_quality` | 15% | 清晰度、曝光、构图、稳定性 |
| `narrative_completeness` | 10% | 前因、发展、高潮、结果 |
| `rarity_novelty` | 10% | 稀缺性与新颖性 |
| `audio_speech_value` | 5% | 人声、欢呼、环境声的证据价值 |
| `evidence_confidence` | 5% | 检测/追踪/语义证据可信度 |

$$S_{event}=\frac{1}{5}\sum_i s_i w_i \times 100$$

分级：`S ≥ 85`、`A ≥ 75`、`B ≥ 55`、`C < 55`。`strong / normal / general` 分别对应 S/A、B、C。C 级保留候选记录，不自动进成片。

---

## 7. 平面 Shot Quality

| 维度 | 权重 | 检查 |
| --- | ---: | --- |
| `subject_visibility` | 20% | 主体是否持续在画面内 |
| `crop_safety` | 20% | 头/手/脚/关键物体是否被切 |
| `composition` | 15% | 头部留白、视线留白、三分线、边缘安全 |
| `motion_stability` | 15% | 抖动、裁切速度/加速度、过冲 |
| `sharpness_exposure` | 10% | 模糊、过曝、欠曝、噪点 |
| `audio_sync` | 10% | 原声是否与画面同步，是否切在词中间 |
| `temporal_completeness` | 5% | 高潮前后是否完整 |
| `scene_style_match` | 5% | 是否符合场景风格 |

分级：`preferred ≥ 80`、`acceptable 65–79`、`needs_alternative < 65`。

关键约束：

- 高价值事件不因裁切失败被删除；只替换镜头方案。
- 主体框不可用时不声称“主体可见”；`subject_evidence=UNKNOWN`。
- 上采样超过 1.0x 时记录 `WARNING`，不声称原生清晰度。

---

## 8. 平面 Framing Planning

### 8.1 候选方案

| 方案 | 说明 | 适用 |
| --- | --- | --- |
| `native` | 保持源画幅 | 源画幅与目标一致 |
| `center_crop` | 居中裁切到目标画幅 | 无主体框/主体居中 |
| `subject_safe_crop` | 按主体框和运动方向裁切 | 有人物/车辆/宠物 |
| `wide_context` | 保留更多环境 | 风景、旅行、开场 |
| `punch_in` | 推近到中近景 | 情绪、细节、强调 |
| `vertical_from_horizontal` | 横转竖 | 手机竖屏交付 |
| `horizontal_from_vertical` | 竖转横 | 横屏交付，允许模糊背景/安全裁切 |

### 8.2 安全区

```text
safe_left   = 0.05 * W
safe_right  = 0.95 * W
safe_top    = 0.05 * H
safe_bottom = 0.92 * H
```

主体框必须完整落在安全区内；头部留白 5–12%，运动方向留白 10–20%；主体眼睛落在上三分之一附近。没有主体框时只做中心裁切，并标记 `subject_evidence=UNKNOWN`。

### 8.3 采样

裁切窗口不能凭空创造分辨率：

$$R=\min\left(1,\frac{W_{crop}}{W_{out}}\cdot\frac{H_{crop}}{H_{out}}\right)$$

`R < 1.0` 记录上采样风险；`R < 0.75` 建议缩小输出或换更宽裁切。平面裁切不涉及球面重投影，但仍需检查缩放后的锐度。

---

## 9. 平面 Camera Directing

平面没有虚拟相机，但有“镜头内的运动”。用裁切窗口序列表达：

```text
CropKeyframe = {media_time_ns, x, y, w, h}
CropPath     = {path_id, event_id, framing_id, move, keyframes, constraints, status}
```

五种 move：

| move | 定义 | 适用 |
| --- | --- | --- |
| `static` | 固定裁切 | 高潮、表情、口播、稳定优先 |
| `crop_pan` | 裁切窗口跟随主体 | 运动、行走、骑行 |
| `push_in` | 裁切窗口逐渐缩小 | 情绪、细节、强调 |
| `pull_out` | 裁切窗口逐渐放大 | 结尾、环境揭示 |
| `stabilize` | 固定裁切 + 路径平滑 | 手持抖动素材 |

约束默认值：

- 裁切中心速度 ≤ 8% 画面宽/秒；
- 加速度 ≤ 20% 画面宽/秒²；
- 抖动 ≤ 0.5% 画面宽；
- 推近/拉远速度 ≤ 10% 画面宽/秒；
- 高潮稳定区间速度 ≤ 3% 画面宽/秒；
- 裁切窗口不得超出源画面；
- 不得在人物头部/手部/关键物体上切边。

平滑基线：

$$c_t = \alpha c_{t-1} + (1-\alpha)\hat{c}_t,\quad 0.7 \le \alpha \le 0.9$$

再用速度/加速度限幅修正。平滑只作用于裁切路径，不改变源帧时间。

---

## 10. 平面 Editing

### 10.1 时长

| 类别 | 建议时长 |
| --- | ---: |
| 瞬间表情/手势 | 2.5–4.5s |
| 单次动作/技巧 | 3–6s |
| 持续运动 | 4–8s |
| 风景/环境 | 4–8s |
| 家庭/互动 | 4–8s |
| 口播/采访 | 5–12s |
| 多素材混剪 | 2–5s/镜 |

### 10.2 结构

- `social_short`：hook 前置，随后按时间或因果组织；
- `sports_reel`：动作峰值优先，允许精彩镜头前置；
- `travel_log` / `vlog`：按时间线，开场建立环境；
- `family_memory`：按事件因果，保留反应镜头；
- 多素材：按素材顺序 + 素材内时间排序，避免同一事件重复。

### 10.3 原声与切点

- 保留原声是默认策略；静音/配乐是显式选项。
- 人声窗口 ±150ms 内不切；必须切时用 J/L cut 200–400ms。
- 动作切点优先落在动作开始/结束，而不是任意帧。
- 音画同步容差 ≤ 1 帧；超过则 `RETIME` 或 `REPLACE`。

### 10.4 目标时长

- 不重复、不补帧、不降质量线凑时长。
- 素材不足输出更短的片子，记录 `SHORTER_THAN_TARGET`。
- 多素材共享全局预算；单素材不得吃光全部时长。

---

## 11. 平面 Quality Critic

### 11.1 检查项

| 检查 | 失败路由 |
| --- | --- |
| 主体不可见/被切 | `REFRAME` |
| 裁切越界/黑边 | `REFRAME` |
| 抖动/过冲 | `STABILIZE` |
| 模糊/过曝/欠曝 | `REPLACE` |
| 音画不同步/切在词中 | `RETIME` |
| 重复事件/重复镜头 | `REPLACE` |
| 阶段不完整 | `RETIME` |
| 技术失败/无可修复 | `REBUILD` 或 `BLOCKED` |

### 11.2 有界返工

- 单轮最多一次 `REFRAME` + 一次 `REPLACE`；
- 返工必须生成新版本，不覆盖旧工程；
- 没有可用替代时保留 `unresolved_shot_ids`，交付 `PARTIAL`；
- 不把 `PARTIAL` 写成 `DELIVERED`，不把规划分数写成 MOS。

---

## 12. 混剪编排

`mixed_pipeline` 只做三件事：

1. 读取每个素材的 `ProjectionDescriptor`；
2. 按投影调用对应引擎，得到各自的 `selected shots`；
3. 把已渲染镜头交给 UEP Timeline Assembler。

```text
for asset in assets:
    projection = detect_or_read_projection(asset)
    if projection == PANORAMIC:
        shots += PanoramicEngine(asset).plan()
    elif projection == PLANAR:
        shots += PlanarEngine(asset).plan()
    elif projection == DUAL_FISHEYE_RAW:
        blocked.append(asset)
    elif projection in (AMBIGUOUS, UNKNOWN):
        blocked.append(asset)

timeline = assemble(shots, user_order or heuristic_order)
```

混剪排序默认：

- 平面开场；
- 全景中段；
- 平面结尾；
- 用户显式顺序优先。

只重渲被修改的镜头；未变化镜头复用缓存。工程必须记录每个素材的投影，宿主回读时不再猜。

---

## 13. CLI

```bash
# 投影检测
vidovo inspect projection VIDEO
vidovo highlight detect VIDEO --output projection.json

# 全景（现有入口，保留兼容）
vidovo highlight panoramic discover GRAPH.json SIGNALS.json \
  --scene cycling --goal action --edit-goal sports_reel

# 平面
vidovo highlight planar discover VIDEO \
  --scene vlog --goal emotion --goal interaction \
  --edit-goal social_short --target-duration-seconds 30 \
  --aspect-ratio 9:16 --output planar-highlight.json

vidovo highlight planar critique planar-highlight.json --output critiqued.json
vidovo highlight planar rework planar-highlight.json --output reworked.json
vidovo highlight planar report planar-highlight.json --output review.html

# 统一编辑入口
vidovo edit SOURCE --pipeline auto|spatial|planar|mixed \
  --projection auto|panoramic|planar \
  --engine auto|panoramic|planar
```

兼容策略：

- `vidovo highlight discover` 保留为 `panoramic discover` 别名；
- 旧 `HighlightDocument` schema 不变；
- 新平面文档使用独立 schema：`org.ovolab.vidovo.planar-highlight/1`。

---

## 14. 平面契约

```text
PlanarEventCandidate
  event_id, asset_id, shot_id, source_range_ns, phases[]
  categories[], subjects[], signals[], confidence, status, evidence_refs[]

PlanarHighlight
  highlight_id, event_id, categories[], event_value, user_relevance,
  retention, selection, reason

FramingSpec
  framing_id, event_id, scheme, output_aspect, crop_window,
  subject_evidence, subject_safety, composition, sampling, reasons[]

CropKeyframe
  media_time_ns, x, y, w, h

CropPath
  path_id, event_id, framing_id, move, keyframes[],
  max_velocity, max_acceleration, jitter, status, issues[]

PlanarShotDesign
  shot_id, event_id, scheme, framing, crop_path, quality, status, reason

PlanarEditPlan
  plan_id, target_duration_ns, total_duration_ns, cuts[],
  shot_count, diversity_ratio, status, notes[]

PlanarCritic
  status, shot_reports[], duplicate_events[], unresolved_shot_ids[],
  rework_receipts[], notes[]

PlanarHighlightDocument
  schema, document_id, asset_id, projection, source,
  shot_boundaries[], events[], highlights[], shots[], edit_plan, critic,
  status, provenance, limitations[]
```

`crop_window` 使用归一化坐标 `[0,1]`；渲染前再乘源尺寸。这样工程换分辨率后仍可重放。

---

## 15. 评测与 Gold Set

平面与全景分别建 Gold Set，不共享分数基线。

| 层次 | 平面指标 |
| --- | --- |
| 事件发现 | Candidate Recall、Selected Precision、Temporal IoU、Peak Alignment、Completeness |
| 取景 | Subject Visibility、Crop Safety、Headroom/Lookroom、Composition MOS、Aspect Fit |
| 运动 | Jitter、Crop Velocity/Acceleration、Stabilization Quality、Motion Intent |
| 成片 | 高光准确性 30%、取景与构图 25%、节奏 20%、叙事完整性 15%、视觉表现力 10% |

测试集：

- `P-S01` 动作/运动；
- `P-S02` 口播/旅行 vlog；
- `P-S03` 人像/情绪；
- `P-S04` 多素材混剪；
- `P-S05` 横转竖/竖转横；
- `P-S06` 长视频选片。

每个测试集需要真实素材、人工 Event 标注、可接受裁切窗口、优秀/不合格稳定案例、原声切点标注。两人独立标注、第三方仲裁；10 分钟/1 小时素材是硬门槛。

---

## 16. 边界

- `ProjectionDescriptor` 是证据，不是审美判断。
- `PlanarHighlightDocument` 是规划文档，不是 NLE 工程或编辑验收。
- 没有主体检测器时，不得声称“主体锁定”；只能标 `UNKNOWN` 并用中心/显著性裁切。
- 平面裁切不创造视差；推近不是 Dolly。
- 渲染出的 MP4、Critic 分数和 Gold Set 分数不替代 MOS、用户偏好或商业 PMF。
- 真实 VLM、双人 Gold Set、10 分钟/1 小时、Premiere/Resolve 宿主、GPU 对照和真实用户测试仍是外部 Gate。

---

## 17. 实施顺序与验收

### Phase 0：投影检测与校验分流（P0）

- `uep/projection.py`：契约、检测、证据；
- `Asset.projection` 与 `projection.json`；
- `validate_project` 按投影分流；
- `pipeline_router` 删除画幅猜测；
- 测试：2:1 平面、16:9 平面、ERP 全景、双鱼眼 RAW、2:1 但证据冲突、旧工程无投影。

**验收**：2:1 平面 fixture 不得进入全景校验；`AMBIGUOUS/UNKNOWN` 不得自动交付；所有判定带证据。

### Phase 1：平面 Event Understanding + Evaluation

- 镜头切分、关键帧、音频/运动信号；
- `PlanarEventCandidate`、`PlanarHighlight`；
- 事件价值八维评分。

**验收**：合成标注集上 Candidate Recall / Temporal IoU 达标；没有证据时不得声称语义主体。

### Phase 2：Framing + Directing

- 裁切候选、安全区、主体框（可用时）；
- `CropPath`、五种 move、平滑与限幅；
- 平面渲染器：裁切/缩放/稳定。

**验收**：裁切安全 100% fixture；无黑边/越界；抖动与速度在限值内；横竖两版可交付。

### Phase 3：Editing + Critic

- 选片、顺序、时长、原声切点、多素材预算；
- Critic 与单轮返工；
- `PARTIAL` 与 `unresolved_shot_ids`。

**验收**：音画同步 ≤ 1 帧；人声窗口不切；失败镜头能替换或明确标 `PARTIAL`。

### Phase 4：混剪与工程

- 按投影分派两条引擎；
- UEP 时间线组装；
- 只重渲变化镜头；
- NLE 导出与回读。

**验收**：两条平面 + 一条全景交付横竖两版；改一条全景镜头时其他镜头不重渲；工程记录每个素材投影。

### Phase 5：真实素材与外部 Gate

- 真实手机/运动相机素材；
- 两人 Gold Set；
- Premiere/Resolve 宿主；
- 10 分钟/1 小时性能；
- 真实创作者任务。

---

## 18. 工单映射

| 阶段 | 工单 | 模块 |
| --- | --- | --- |
| P0 | PRJ-001–PRJ-006 | `uep/projection.py`、`validation.py`、`pipeline_router.py` |
| P1 | PL-101–PL-106 | `planar_highlight/understanding.py`、`evaluation.py` |
| P2 | PL-201–PL-208 | `planar_highlight/framing.py`、`directing.py`、`planar_render.py` |
| P3 | PL-301–PL-308 | `planar_highlight/editing.py`、`critic.py` |
| P4 | MX-401–MX-406 | `mixed_pipeline.py`、UEP timeline assembler |
| P5 | EVAL-001/002、NLE-001、PERF-001/002 | Gold Set、宿主、长素材 |

---

## 19. 参考研究

1. Su & Grauman, 2017, *Making 360° Video Watchable in 2D: Learning Videography for Click Free Viewing*, CVPR.
2. Yu, 2018, *A Deep Ranking Model for Spatio-Temporal Highlight Detection From a 360° Video*, AAAI.
3. Pavel et al., 2017, *Shot Orientation Controls for Interactive Cinematography with 360 Video*, UIST.
4. Speicher et al., 2019, *Exploring Visual Guidance in 360-degree Videos*, ACM TVX.
5. NYU Cinema Research Institute, *Staging and Composition in 360 degrees*.
6. Google, *Spherical Video V2 specification*.
7. GoPro, *GPMF / .360 metadata*.
8. Insta360, *INSV dual-fisheye format*.
9. DJI, *Osmo 360 .OSV format*.
10. ITU-R BT.709 / BT.2020, *color and aspect conventions*.
