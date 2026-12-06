# OVO Lab · Vidovo 当前进展与优化审计

日期：2026-12-06  
审计对象：当前工作区代码、测试、真实素材任务与交付回执。  
命名：用户侧产品统一为 **OVO Lab · Vidovo**；UEP 仍是独立底层工具链，`360agent` 等名称暂时仅为兼容技术标识。

## 1. 结论

Vidovo 已经证明了以下工程链路：

**DJI OSV + Insta360 INSV → 球面视频 → 确定性动态重投影 → 独立 MP4 → UEP / Premiere XML / Resolve OTIO → 有限回读与单镜头重取景。**

但当前结果不能证明“AI 已理解全景内容”。现有 Discovery 仍以视觉变化、传感器运动和颜色轨迹为主；VLM 未配置，主体关联质量未通过人工 Benchmark。下一阶段不应直接堆叠更多模型调用，而应先修正空间检测几何、建立可信数据集，再实现 Spatial Graph 与主动感知。

## 2. 已验证资产

| 能力 | 当前证据 | 审计结论 |
|---|---|---|
| 双品牌 RAW | `uep/benchmark/raw_vertical_slice_receipt.json` | DJI/OpenOSV 与 X5/INSV Studio 路径已跑通，原始文件哈希保持不变 |
| 时间与空间数学 | `uep/tests/test_temporal.py`、`test_spatial.py` | 整数时间、Clock Alignment、Frame Graph、WXYZ 四元数可作为基线 |
| 动态渲染 | `artifacts/v04/reel-receipt.json` | 两品牌独立镜头及合集已生成，音画同步通过 |
| 异步 Runtime / MCP | `artifacts/runtime/mcp_e2e_receipt.json` | 真实任务提交、查询、产物、审查与取消链路通过 |
| 安装与发布诊断 | 新环境完整安装及 `360agent doctor` | 源码安装可用，不等于独立发行包已发布 |
| UEP / NLE 文件交付 | `artifacts/v11/runtime/job_bb029bb3cc284f3e` | 真实镜头已生成 UEP、Premiere XML、Resolve OTIO 与 Proof Bundle |
| 有限工程回读 | `artifacts/v11/roundtrip-receipt.json` | 重排、裁剪、冲突识别与单镜头重取景通过；DJI 镜头未受影响 |
| 自动化回归 | 开发及全新安装环境 | UEP 60 项、Agent 25 项均通过；测试数量不代表语义质量 |

## 3. 关键问题与优化方向

### P0：新空间能力开始前必须修正

#### BASE/TIME/COORD：先冻结基线、时间和坐标约定

V1.1 尚缺独立基线冻结工单；`uep/specs/spatial/conventions.json` 的 `y=down` 还与当前投影及新合同的 `+Y=up` 冲突。新增 BASE-001、TIME-001、COORD-001，先冻结回归基线、TimeMap 与 CoordinateFrameGraph，再定稿 Graph Schema。

#### GEO-001A/B：数学投影与多视角颜色检测分开验收

`uep/src/uep/tracking.py:83-142` 遍历多个观察方向，但实际检测输入始终是同一个 `view = rgb`，没有调用 `render_perspective`。随后却把 ERP 像素当作透视射线解释。这会重复检测并污染方向与轨迹。

**调整：**GEO-001A 用 ≤1e-6 rad 验证纯数学正反变换；GEO-001B 用分辨率对应的 1–2 等效像素初始目标验证真实检测，再检查跨接缝、去重和极区。当前颜色轨迹继续保持未确认状态，不得转化为语义事实。

#### PIPE-001：当前执行器不是可泛化的 Discovery 决策链

`360-agent/src/agent360/job_executor.py:187-208` 存在三个限制：

- 按品牌硬编码红色或蓝色目标。
- 所有候选统一使用 Follow 相机。
- 自动把全部视觉候选设为 `SELECTED`，没有真正使用联合候选进行人工或 Agent 选择。

**调整：**将 Candidate Pool、Shot Candidate、Selected Highlights 分成独立对象；默认 Discovery 只推荐，选中后才进行高质量渲染。

### P1：影响真实素材质量、成本与复用

#### GRAPH-001：缺少统一 Spatial Graph

当前 `subject_tracking.json`、候选池、相机和 OTIO 分开保存，没有 Object / Region / Motion / Event / Relation 的统一版本化模型。无法保证多模块引用同一空间事实。

**调整：**Spatial Graph 属于 Vidovo Extension，不进入 UEP Core 业务语义。UEP 仅提供命名空间扩展；Graph 增加 ObjectTrack 生命周期、merge/split、证据状态、Provenance、Revision 和局部缓存失效。

#### ACTIVE-001：没有主动感知闭环

`uep/src/uep/vlm.py` 已实现预算与云授权路由，但没有真实 Provider、按需 Viewport 请求、补充多帧或不确定性迭代。

**调整：**实现 `ViewportRequest → 局部透视证据 → VLM Judgment → stop/request_more/abstain`，限制最大迭代与 Token/调用预算；云端授权需明确上传范围、保留策略和撤销方式。

#### SIG-003：IMU 需要独立标准化与特征工单

现有 `uep/src/uep/motion.py` 能生成 MotionCandidate，但不能替代双品牌 IMU 的采样率、单位、传感器坐标、时间漂移、异常处理和证据链验收。V1.3 新增 SIG-003，SIG-002 只做联合候选，不把运动信号直接写成 Event。

#### PLAN-001：Shot Plan 仍是渲染区间，不是摄影意图

`uep/src/uep/editing.py:21-36` 缺少 Target Subject、Narrative Intent、Framing Constraints、Quality Constraints 等字段；执行器也没有 Static / Follow / Reveal 的方案比较。

**调整：**引入 Shot Intent 与 Shot Plan v2，首版只承诺 Static / Follow / Reveal；LLM 只输出语义意图，Spatial Engine 生成四元数和 FOV 轨迹，Lead / Sweep 不进入当前合同。

#### EVAL-001：Benchmark 无法评价新方案

`uep/src/uep/evaluation.py` 目前只有 Temporal IoU、Event Recall 与 Selected Precision。没有主体/动作准确率、角度误差、身份关联、构图 MOS、调用成本及 A–E 对照。

**调整：**先建立标注规范和双人复核数据，再冻结阈值；V1.3 只做空间感知 A–E，V1.4 用独立 EVAL-003 评估 Shot Planning，避免版本依赖倒置。Synthetic Fixtures 与 Real-world Gold Set 分开，不预设“召回 90%”或“IMU 节省 80% 调用”。

#### PERF-001：短垂直切片不能外推长素材性能

`uep/src/uep/raw_workflow.py:89-167` 默认每品牌仅生成 50 帧；真实 V1.1 任务耗时约 556 秒，但有效交付内容很短。`EquirectangularSphericalStream.read_frame` 每次调用都会重新打开媒体容器，`raw_workflow` 的 INSV 路径还逐帧调用拼接程序。

**调整：**先记录冷/热缓存下的原始性能并定位瓶颈，再决定持久解码器、顺序扫描或帧缓存是否保留；建立 10 分钟、1 小时素材 Benchmark，依据实测决定分段、代理和 GPU 后端。

#### HANDLE-001：E1 默认没有前后 Handle

`build_shot_plan` 与 `RenderRecipe` 默认 Handle 为零，而新方案要求可配置 Handle、默认前后 2 秒并受源边界约束。

**调整：**Shot Plan 明确 Handle 策略，渲染、时间线、回读和重取景共享同一时间映射。

### P2：发布与专业工作流仍需补齐

- 候选审查只修改状态，不自动重渲染；需要定点 Shot Plan 修订，而非全任务重跑。
- Discovery 不能只考核 Shot Plan 数量；DISC-003 增加找到目标镜头时间、候选到选定效率、信任度和是否仍需回到原素材寻找。
- 真实视频 UEP Proof Bundle 的 `visual_parity` 仍为 `UNCHECKED`，应把渲染质量结果关联到工程镜头。
- NLE 回读只支持已有 Shot ID 的删除、移动、裁剪；任意新增素材与复杂三方合并不在当前能力内。
- Premiere / Resolve / Final Cut 宿主内 G4、真实 Codex 自然语言、全局 Skill 注册均未验证。
- V1.0 的真实用户工作流、镜头保留率、节省时间、复用与付费意愿尚未验证。
- FFmpeg 与 INSV Studio 的分发许可仍需正式决策。

## 4. 建议保留的架构资产

- OTIO 继续作为唯一时间线内核，不重新发明通用时间线。
- Frame Graph、Clock Alignment、WXYZ 四元数及 RDF 坐标约定继续作为确定性基础。
- UEP 与 Vidovo 保持单向依赖，UEP 不依赖 LLM/VLM。
- MP4 默认交付，UEP/NLE 工程按需生成。
- Candidate Pool 与 Selected Highlights 分离，所有语义结果保留证据与状态。
- ShotPlan、RenderRecipe、Asset、Representation、Clip Instance 身份分离。
- 翻译回执、Proof Bundle、原始素材哈希和宿主 `UNCHECKED` 边界继续保留。

## 5. 新的研发约束

1. BASE/TIME/COORD 与 GEO-001A/B、基准数据未通过前，不宣称主体跟踪、空间理解或高光召回能力。
2. 不把 ERP 直接作为默认 VLM 主输入；局部透视图与多帧证据按需生成。
3. 不让 LLM 逐帧生成 yaw/pitch/FOV；它只生成摄影意图。
4. 不默认渲染全部 Candidate Pool；先低清预览与选择，再高质量渲染。
5. 不用短期耗时推断小时级经济性；所有优化必须记录真实 Benchmark。
6. 不用文件级 OTIO/XML 回读代替真实 NLE 宿主 G4。

## 6. V1.2–V1.5 实施结果（2026-12-06）

V1.2–V1.5 的可开发实现已完成，软件版本更新为 1.5.0。开发环境与全新安装环境均为 UEP 98 项、Agent 55 项测试通过。真实双品牌 Discovery 已交付 Graph、候选池和 Viewport；真实工程的两条视频均达到 visual_parity=PASS，宿主仍为 UNCHECKED。

工单状态为 25 项 Done、12 项外部验收 Blocked，V2.0 的 5 项用户/商业工单未启动。完整证据见 `uep/benchmark/vidovo_v12_v15_delivery_receipt.json` 与 `docs/vidovo-external-blockers.md`。
