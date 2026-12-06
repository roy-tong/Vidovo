# OVO Lab · Vidovo 架构决策与 V1.2 冻结边界

日期：2026-12-06  
状态：主架构冻结；Spatial Graph v0.1 仅冻结实验合同，稳定 Schema 仍需真实素材验证。

## ADR-001：主架构与产品边界

以下三项不再反复调整：

1. **Understand → Plan → Render**：空间感知、摄影决策和确定性执行分离。
2. **Spatial Graph / Shot Plan / RenderRecipe 分离**：同一空间事实可被多个镜头意图复用。
3. **MP4 默认交付，UEP/NLE 工程按需生成**：专业软件不是 Vidovo 的使用前置条件。

Discovery 首先服务专业创作者和技术型用户：更快找到正确镜头，而不是单纯生成更多 AI 镜头。普通用户自动成片是后续市场路径，不与专业 Discovery 的价值指标混用。

## ADR-002：UEP Core 与 Vidovo Extension 数据所有权

| 数据模块 | 所有者 | UEP Core 是否理解其业务语义 |
|---|---|---|
| Timeline / OTIO | UEP Core | 是，属于通用时间线 |
| Media Reference / Hash | UEP Core | 是，属于素材身份 |
| Timebase / TimeMap | UEP Core | 是，属于时钟与媒体时间 |
| Calibration / CoordinateFrameGraph | UEP Spatial | 是，属于坐标和几何变换 |
| Camera Trajectory | UEP Spatial | 是，属于虚拟摄影机执行 |
| RenderRecipe / Handle / Codec | UEP Core | 是，属于确定性渲染 |
| Translation Receipt / Proof Bundle | UEP Core | 是，属于工程验收 |
| Spatial Graph | **Vidovo Extension** | **否** |
| Candidate Pool | **Vidovo Extension** | **否** |
| Shot Intent / Shot Plan | **Vidovo Extension** | **否** |
| Selection / Preference | **Vidovo Extension** | **否** |

UEP 只提供命名空间扩展读写机制，不 import Vidovo 的 Object、Event、Candidate、Shot Intent 或 Preference 模型。

建议逻辑布局：

```text
UEP Package
├── manifest.json
├── timelines/main.otio
├── assets/
├── temporal/ 或现有时间对齐元数据
├── spatial/frames.json
├── spatial/virtual_cameras/
├── spatial/render_recipes/
├── receipts/
└── extensions/
    └── org.ovolab.vidovo/
        ├── spatial_graph.json
        ├── candidate_pool.json
        ├── shot_plans.json
        └── evidence_manifest.json
```

目录是逻辑约束，不要求一次性迁移所有 V1.1 文件。扩展 API 可采用：

```python
project.save_extension(namespace, document_id, payload)
project.read_extension(namespace, document_id)
```

UEP 只校验命名空间、文档 ID 和 JSON 可序列化性；Vidovo 自己校验 Spatial Graph Schema。

## ADR-003：TimeMap 与 CoordinateFrameGraph 分离

### TimeMap

明确视频 PTS、音频时钟、IMU 时钟的映射，保留原始时基、采样率、偏移、漂移模型、拟合残差和置信度。不得默认 IMU 漂移是线性的。

### CoordinateFrameGraph

至少区分：

- `sensor`：传感器自身坐标。
- `body`：相机机身坐标。
- `camera_optical`：光学 RDF 坐标。
- `horizon`：地平线稳定坐标。
- `reference`：可选稳定参考系，不要求真实世界 3D 位置。
- `erp`：经纬图经度、纬度和像素映射。
- `viewport`：透视投影的二维图像坐标。

右手系、前方 +Z、右方 +X、上方 +Y、WXYZ 单位四元数继续沿用。没有可靠深度时只保存稳定参考系下的球面方向，不伪造 World XYZ。

TimeMap 回答“什么时候”，CoordinateFrameGraph 回答“在哪个坐标系、如何变换”，不得混用 Frame Graph 名称。

## ADR-004：几何验收拆成数学与检测两层

| 层级 | 验收标准 |
|---|---|
| GEO-001A 数学投影 | 坐标正反变换误差 ≤ `1e-6 rad`；极区、接缝和四元数转换通过 |
| GEO-001B 图像检测映射 | 以 ERP 分辨率定义等效像素误差，初始目标 1–2 像素，再由 Gold Set 校准 |
| 跨接缝连续性 | 同一主体不能仅因 ERP 边界被拆成多个对象 |
| 多视角去重 | 重叠视角中的同一对象正确关联，对跖方向不得误判为同一方向 |
| 极区处理 | 不发生坐标翻转、NaN 或错误方向映射 |

`1e-6 rad` 不再作为真实图像检测要求。检测 Gate 必须同时报告像素误差、等效角度、输入分辨率和标注不确定性。

## ADR-005：Spatial Graph 身份、证据与修订

### 对象生命周期

```text
Object（Source Asset 或分析会话内身份）
└── ObjectTrack（跨视角/遮挡关联）
    └── Observation（单次观测）
```

- Object ID 不是现实人物身份，不追求跨素材永久身份。
- 关联必须有置信度、证据和关联算法版本。
- 支持 merge/split 修订；身份不明时保持 UNKNOWN，不强行合并。

### 证据状态

至少支持：

- `OBSERVED`：直接观测。
- `INFERRED`：模型推断。
- `UNKNOWN`：未知或证据不足。
- `CONFLICTED`：证据冲突。
- `HUMAN_VERIFIED`：人工确认。

重要节点保存 `evidence_refs` 与 `provenance`，包括来源、模型/算法版本、prompt/analysis recipe 版本。VLM 输出默认是 INFERRED，不是客观事实。

### Graph Revision 与缓存

每次修订至少记录：

```text
graph_id
graph_revision
source_asset_hash
time_map_version
calibration_version
analysis_recipe_version
created_at
parent_revision
```

素材、时钟、标定或分析方法变化时，使受影响缓存失效；未变化部分允许复用。不得简单覆盖旧 Revision 后丢失证据链。

## ADR-006：两轮 Benchmark 分离

### V1.3：空间感知 Benchmark

- A：直接 ERP 输入 VLM。
- B：固定多视角输入 VLM。
- C：传感器召回 + 局部透视。
- D：主动感知 + 多帧 VLM。
- E：Spatial Graph 多视角融合与对象关联，**不包含 Shot Planning**。

回答“机器是否更好地理解了全景内容”。

### V1.4：Shot Planning Benchmark

- A：固定中心视角。
- B：人工标注可接受/最佳视角。
- C：基于主体位置的规则取景。
- D：Shot Planning + Spatial Engine。
- E：多个 Shot Plan + 用户选择。

回答“机器是否能将理解转化为更好的镜头”。

实验纪律：同素材、同标注、固定 VLM 版本；同时报告等预算成本与等质量成本；按运动/静态、近距主体、跨接缝、极区分组。Candidate Recall、Selected Precision、Spatial Accuracy、Shot MOS/成对偏好分别报告，不使用单一综合准确率掩盖问题。

## ADR-007：V1.4 合同与确定性质量门槛

首版正式支持 **Static / Follow / Reveal**。Lead / Sweep 不进入当前 Agent Contract 或用户承诺。

四层概念保持分离：

- Primitive：Pan、Tilt、Zoom、Static。
- Motion Intent：Follow、Reveal；后续再扩展。
- Template：Smooth Follow、Dynamic Reveal。
- Trajectory：实际 WXYZ 与 FOV 关键帧。

Handle 默认前后 2 秒，但必须是 Shot Plan / RenderRecipe 可配置参数，并受源边界约束。

RenderRecipe 缓存身份至少覆盖：Source Asset Hash、Graph Revision、Shot Plan Version、Camera Trajectory Hash、Render Engine Version、FPS/Timebase、Color Space、Audio Policy、Source/Render Range。

高级 CRITIC 可以 P1，但确定性 QA 必须 P0：完整解码、帧数、时间码、音画同步、分辨率/FPS、意外黑帧、输出哈希和 Handle。

## ADR-008：NLE 首期回读支持矩阵

| 用户操作 | 首期合同 |
|---|---|
| 修改片段入出点 | 支持并验证时间映射 |
| 移动片段位置 | 支持并保留 Shot ID |
| 删除片段 | 支持，不恢复或覆盖用户删除 |
| 新增片段 | 后置；无法映射时冲突，不静默丢弃 |
| 新增轨道 | 后置并明确回执 |
| 添加转场 | 默认保留或报告损耗，不承诺原生映射 |
| 修改变速 | 默认不支持，报告冲突或属性损耗 |
| 修改全景镜头视角 | 核心能力，重新渲染指定镜头 |
| 修改原始素材绑定 | 核心保护项，不静默重连或覆盖 |

Premiere / Resolve 必须记录具体应用版本、OS 和导入导出路径。OTIO/XML 文件级回读不等于宿主 G4。

## ADR-009：工程 Gate 与商业 Gate 分离

- AGENT-001 若属于 V1.5 强制 Gate，则优先级必须为 **P0**。
- CRITIC-001 可保持 P1；QA-001 是 V1.4 P0。
- V1.5 只证明工程生产化：长素材、视觉回执、安装诊断、Agent 入口、受限 NLE 闭环。
- V2.0 只证明商业产品价值：真实用户、授权分发、复用和付费。

5 人测试只用于发现工作流问题。扩大测试前预注册最低标准，至少包括首次任务完成率、候选保留率、修改率、单位素材节省时间、重复使用率、真实付费转化，以及专业 Discovery 的“找到目标镜头时间”和“是否仍需回到原素材寻找”。

## V1.2 冻结结论

V1.2 只交付五项可复用资产：

1. Coordinate System Spec 与 Timebase Spec。
2. Vidovo Spatial Graph v0.1：身份、Revision、证据和不确定性。
3. Adaptive Viewport Engine。
4. Synthetic Fixtures + Real-world Gold Set 及评测规范。
5. 冷/热缓存分明的 Performance Baseline。

V1.2 不实现真实 VLM、高级 Shot Planning 或复杂 NLE 合并。上述合同修订完成即可冻结研发范围；Schema 稳定版必须在真实素材和宿主验证后另行冻结。
