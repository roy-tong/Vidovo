# 360 Editing Agent 研发计划 V4.1

**目标：** 让用户把 DJI / Insta360 素材交给自己的 Agent，由本地 Runtime 完成理解、精彩片段发现、虚拟摄影、剪辑和渲染，默认交付独立 MP4 与精彩集锦，按需交付 UEP 和专业剪辑工程。

**架构：** Codex / Claude Code 等宿主 Agent 只负责意图理解、任务编排和结果呈现；360 Editing Skill 提供专业工作流；CLI 与 MCP 共用本地任务服务；Runtime 负责媒体解析、AI 分析、轨迹计算、剪辑和渲染。UEP 继续作为内部确定性数据模型，但 MP4 任务不强制生成完整 `.uep`。

**当前基础：** 已有 OTIO 工程包、时空数学、虚拟相机、CPU 重投影、RenderRecipe、合成 Golden Test、CLI 和 Shot Candidate 契约；UEP 21 项、Agent 4 项测试通过。现有动态 MP4 是“静态合成球面图 + 动态相机”，不代表真实全景视频逐帧解码、INSV/OSV、IMU、AI Discovery 或宿主 NLE 已验收。

## V4.1 评审修订与执行冻结

- 保留八版本路线，只冻结 V0.2 的具体执行范围；V0.3～V1.2 在上一版本 Gate 通过后释放。
- 媒体处理严格分为 Source Ingestion、Native Decode、Stitch & Calibration、Stabilization、Spherical Representation、Virtual Camera、Editorial & Render。
- MED-004/005 先执行独立 DJI/Insta360 Spike，通过后再封装生产 Adapter；MED-006 是 V1.0 前的独立产品决策 Gate。
- 统一接口拆为 `MediaStream`、`SensorStream`、`SphericalStream`；ARC-005/SYS-001 以结构化能力声明驱动平台兼容判断。
- EVA-001 必须包含标注规范、双人复核和标注置信度；100% 指素材时间均进入扫描计划，不代表逐帧覆盖；正式事件召回阈值按标注集和事件类型冻结。
- PERF-001、QA-001、DEV-001 提前到 V0.2；V0.2 Vertical Slice 必须用真实 RAW 输出同一轨迹的 1080p 动态 MP4，只有球面 JSON 或球面视频不算通过。
- Camera Primitive、Motion Intent、Motion Template、Camera Trajectory、RenderRecipe 分层；原始音频保留为 P0，自动配乐为 P1。
- Candidate Pool 默认只生成结构化结果、缩略图和低清预览；Selected Highlights 才默认高质量渲染，全候选渲染需先报告预算。
- V0.2 起提供内部 probe/render/benchmark CLI；V0.5 MCP 最小入口必须包含 `submit_edit_job`、`get_job`、`cancel_job`、`get_artifact`、`review_candidates`。
- UEP-005 拆为 Baseline、修改识别、空间关联、有限三方合并、指定镜头重渲染五个独立验收阶段。
- 每张执行工单必须记录 Objective、Scope、Dependencies、Impact、Importance、Priority、Acceptance Criteria、Evidence、Estimate、Risk、Status。

### V0.2 当前执行包

| 工单 | Objective | Dependencies | Acceptance Criteria | Evidence | Status |
|---|---|---|---|---|---|
| ARC-002/005 | 冻结轻量任务与后端能力契约，不让 Job Manifest 膨胀为 UEP | ARC-001 | MP4-only 任务可序列化；能力缺失返回明确不支持原因 | Schema 与契约测试 | Done |
| MED-007/008 | 建立通用球面 MP4 与三类媒体流接口 | ARC-005 | 真实视频可定位、逐帧读取，保留 PTS/时基，无 IMU 显式降级 | 解码测试与接口回执 | Done（通用 MP4） |
| DEV-001 | 建立内部诊断 CLI 和可复现报告 | MED-007 | inspect/probe/render-frame/render-clip/benchmark 可执行 | CLI 端到端输出 | Done |
| PERF-001/QA-001 | 建立真实视频动态渲染、音频、PTS 和性能基线 | MED-008、CAM-005 最小实现 | 输出可解码动态 MP4，保留音频，报告帧数、同步、耗时与缓存 | `uep/benchmark/v02_runtime_receipt.json` | Done（合成基线；RAW UNCHECKED） |
| MED-001～006 | 两品牌真实 RAW Spike | 真实样本、SDK、授权和测试机 | 按品牌 Gate 独立验收；Mac INSV 单独决策 | `uep/benchmark/raw_vertical_slice_receipt.json` | Done（公开 DJI OSV 与 X5 INSV 样本通过；OpenOSV/INSV Studio 路线） |

### V0.3 当前执行包

| 工单 | Objective | Dependencies | Acceptance Criteria | Evidence | Status |
|---|---|---|---|---|---|
| EVA-001 | 建立标注字段、双评审、时间覆盖率、事件召回与精选准确率 | V0.2 | 指标分开计算，100% 仅表示全时段进入扫描计划 | `uep/evaluation.py` 与测试 | Done（契约与测试） |
| DIS-001/003 | 六方向低成本全时段扫描与 Candidate Pool | V0.2 | 输出 UNVERIFIED visual_change 候选、信号和联系表，不冒充 AI 语义事件 | `artifacts/discovery/*/candidate_pool.json` | Done（2 秒真实样本初始版） |
| DIS-002 | IMU 与视觉时间窗联合召回 | EVA-001、DIS-001 | 输出 sensor_motion 与 visual_change 并集，状态和时钟置信度可回读 | `artifacts/discovery/*/joint_candidates.json` | Done（初始联合召回；非语义动作分类） |
| DIS-004 | 球面目标检测、跨接缝跟踪与预测标记 | DIS-001 | 检测/预测分离，输出方向、可见率和身份切换 | `artifacts/discovery/*/subject_tracking.json` | Done（颜色目标基线；模型化关联待做） |
| DIS-006/007 | VLM 预算、云端授权、候选审查 | DIS-001 | 未配置模型不生成模拟语义；精选不触发全量渲染 | `uep/vlm.py`、`uep/review.py` | Done（契约与 CLI；VLM UNAVAILABLE） |
| CAM-001/003 | Static/Follow 虚拟相机与真实视频渲染 | DIS-004 | 轨迹转为 VirtualCamera，输出 1080p 动态 MP4 与质量回执 | `artifacts/discovery/*/follow-1080p.mp4` | Done（初始 Follow；轨迹质量未评审） |
| DIS-005/008、CAM-002/004 以后 | 真实标注、轨迹优化、VLM、Benchmark 与合集 | EVA-001 | 按事件和摄影质量验收后释放 | 后续评审释放 | Pending |

## 一、需要冻结的产品与架构调整

| 决策 | 调整后的结论 |
|---|---|
| 产品入口 | 360 Editing Agent Skill + 最小 MCP + CLI + 本地 Runtime 同属 P0；高级 MCP 生态后续建设。 |
| 默认交付 | 独立精彩片段 MP4、Highlight Reel MP4、Review Report；无需安装专业剪辑软件。 |
| UEP 定位 | 内部标准数据模型和可选工程交付层；成片模式只保存轻量 Job Manifest、Spatial Graph、Shot Plan、RenderRecipe 和回执。 |
| 精彩片段 | Candidate Pool 与 Selected Highlights 分层；承诺可测量的高召回，不承诺绝对无漏检。 |
| 计算边界 | 宿主 Agent 不逐帧分析、不执行投影或编码；所有媒体计算在本地 Runtime。 |
| 平台策略 | P0 按 OS 声明能力，不做“全平台双 RAW”承诺。混合 RAW 主验收环境为 Windows + 受支持独显；macOS 先验收 DJI RAW 与通用球面 MP4，Mac INSV 直连须单独通过技术门禁。 |
| 运镜 | 自研统一轨迹执行层，复用现有 WXYZ/SLERP/CPU 投影；OpenOSV、FFmpeg、厂商 SDK 都是可替换媒体后端，不等于动态摄影系统。 |
| 画幅 | P0 聚焦 16:9；9:16 独立构图与轨迹进入 P1。 |
| 时长 | 目标时长是剪辑约束；素材不足时报告实际时长和原因，不复制镜头或静默填充。 |
| 验收 | 真实输入、真实解码、真实渲染、真实回执；结构测试不能冒充宿主软件验收，合成测试不能冒充双品牌测试。 |

## 二、优先级与重要度定义

- **P0：** 成片 MVP 与首次发布必须完成。
- **P1：** 成片链路稳定后建设，主要是专业工程与横竖屏增强。
- **P2：** 长期智能、原生深度互操作和生态扩展。
- **S0 阻塞：** 未完成会阻断主链路或版本 Gate。
- **S1 核心：** 构成产品质量、智能或交付价值。
- **S2 增强：** 提升完整性、体验或覆盖范围，可后续补齐。

## 三、版本总览

| 版本 | 目标 | 核心交付 | 退出 Gate |
|---|---|---|---|
| V0.1 | 产品重定向与合成基线 | 轻量任务契约、现有数学/渲染资产复用、NLE 降级 | 新 ADR 与任务模型冻结，25 项既有测试保持通过 |
| V0.2 | 真实媒体 Runtime | DJI OSV、Insta360 INSV、球面 MP4 的统一读取 | 在声明平台上解析真实 RAW，输出球面视频、音频、IMU、标定和 ImportReceipt |
| V0.3 | 全景 Discovery | 全量扫描、球面跟踪、Candidate Pool、评测集 | 标注集候选召回达到冻结阈值，静止机位与背面事件有专项结果 |
| V0.4 | 虚拟摄影与成片 | 机位、五类运镜、真实视频动态渲染、独立镜头和合集 | 不经过 Agent，CLI 从真实素材生成带动态运镜的 MP4 镜头与集锦 |
| V0.5 | Agent 可调用 MVP | 本地任务服务、CLI、最小 MCP、Codex Skill | Codex 一次自然语言任务完成混合素材目录到 MP4 的全过程 |
| V1.0 | 可发布成片版 | 安装包、性能、恢复、兼容性、隐私和真实用户验证 | 支持范围内任务稳定交付，形成公开兼容矩阵和任务成本报告 |
| V1.1 | 专业工程模式 | 可选 UEP、Premiere/Resolve E1/E3、G4、工程回读 | 用户在真实 NLE 中编辑并回读，指定镜头可重新取景 |
| V1.2 | 专业智能与生态 | 竖屏、E2、高级风格、更多设备、摄影数据资产 | 按独立商业与技术 Gate 逐项发布 |

---

## 四、V0.1：产品重定向与合成基线

| 工单 | 内容 | 影响范围 | 重要度 | 优先级 |
|---|---|---|---|---|
| ARC-001 | 冻结新产品定义、平台矩阵、MP4 优先、UEP 可选和两层精彩镜头模型；更新 ADR-015/016/017。 | 两仓库架构文档、能力声明、Benchmark 口径 | S0 | P0 |
| ARC-002 | 定义轻量 `Job Manifest`：任务意图、素材引用、预算、分析产物、ShotPlan、RenderRecipe、输出和状态；不强制创建 `.uep`。 | `360-agent/contracts`、`workflows`、UEP 对象引用 | S0 | P0 |
| ARC-003 | 保留现有时间、四元数、虚拟相机、CPU 投影和合成测试；明确“静态球面图渲染”与“真实球面视频渲染”的接口边界。 | `uep/temporal`、`spatial`、`reproject`、`render`、fixtures | S1 | P0 |
| ARC-004 | 将 Premiere/Resolve/FCPXML 深度研发移出 MVP；现有导出仅保留回归测试，不继续扩展宿主能力。 | `uep/delivery`、`timeline`、G4 测试计划 | S2 | P1 |

**V0.1 Gate：** 新任务契约可表达“只交 MP4”和“同时交工程”两种任务；既有 21+4 项测试不回归；产品文档不再把 NLE 作为前置条件。

## 五、V0.2：真实媒体 Runtime

| 工单 | 内容 | 影响范围 | 重要度 | 优先级 |
|---|---|---|---|---|
| MED-001 | 建立授权真实样本集：X5 INSV 及分段文件、Osmo 360 OSV+LRF、通用 2:1 MP4、原厂球面/平面对照；记录设备、固件、模式和哈希。 | `fixtures`、样本登记、授权记录、Benchmark | S0 | P0 |
| MED-002 | 固定 OpenOSV、osvcut、Media SDK、telemetry-parser 版本；审计代码/权重/SDK 许可，搭建 Windows+独显与 Apple Silicon 测试环境。 | 依赖锁定、构建、发布授权、CI 测试机 | S0 | P0 |
| MED-003 | 实现目录扫描与素材归组：品牌、格式、分段、OSV/LRF 配对、重复文件、缺失伴随文件和不受支持模式。 | Media Parser、Asset Registry、inspect CLI | S0 | P0 |
| MED-004 | 集成 DJI 后端：OSV 解码、LRF 代理、标定、IMU、球面帧与音频输出；与原厂结果做几何和画质对照。 | `adapters/media/dji`、Stitch、ImportReceipt | S0 | P0 |
| MED-005 | 在官方 SDK 实测支持的 Windows/Linux+GPU 环境接入 INSV：分段读取、拼接、标定、IMU 和音频；记录 SDK 版本与限制。 | `adapters/media/insta360`、原生 SDK 进程边界 | S0 | P0 |
| MED-006 | Mac INSV 直连技术 Spike：验证公开解析知识和标定/IMU 可行性；未达到 Reader Gate 时明确不支持 Mac RAW，仅接受 2:1 MP4，不把人工 Studio 导出算作 RAW Gate。 | Mac 适配器、REA、平台 Capability Manifest | S0 | P0（Mac 直连条件项） |
| MED-007 | 实现通用球面 MP4 输入：FFmpeg 解码、2:1 检查、色彩/帧率/PTS 读取、无 IMU 时的显式降级。 | `adapters/media/equirect`、FFmpeg/PyAV | S1 | P0 |
| MED-008 | 建立统一逐帧媒体接口：按 `media_time_ns` 读取球面帧、音频采样和源区间，支持代理与原始表示，不向算法暴露品牌对象。 | Media Runtime、Representation、音频与时间映射 | S0 | P0 |
| MED-009 | 归一化 IMU 与标定：保留原始 tick/时基，拟合 ClockAlignment，记录曝光映射、安装方向、残差和置信度；无数据时保持 UNCHECKED。 | `spatial/clocks`、`sensor_streams`、`calibration` | S0 | P0 |
| MED-010 | 输出 Asset Manifest、ImportReceipt 和平台能力矩阵；解析失败必须指出文件、流、字段和后端原因。 | Receipts、CLI inspect、Proof Bundle | S1 | P0 |

**V0.2 Gate：** 在声明平台上，真实 DJI OSV 和 INSV 均可按统一接口读取；输出连续球面视频而非单张图；视频时长、帧率、PTS、音频和可获得的 IMU/标定有回执；源文件哈希不变。Mac INSV 若未通过，只能声明 Mac 兼容输入，不得宣称 Mac 支持 INSV RAW。

## 六、V0.3：全景 Discovery 与 Candidate Pool

| 工单 | 内容 | 影响范围 | 重要度 | 优先级 |
|---|---|---|---|---|
| EVA-001 | 建立人工标注集和事件分类：动作、风景、互动、反应、POV；覆盖静止相机、背面事件、干扰运动、多主体、接缝和遮挡。 | `eval`、标注工具、Golden Dataset | S0 | P0 |
| DIS-001 | 生成低分辨率球面代理，执行全时段基础扫描；高价值区域自适应提高采样，禁止仅靠 IMU 删除时间段。 | Proxy Runtime、Indexing、预算控制 | S0 | P0 |
| DIS-002 | 提取 IMU、GPS、语音和音频事件特征，输出候选证据而非直接动作结论。 | `perception/imu`、`perception/audio` | S1 | P0 |
| DIS-003 | 实现 Cubemap/重叠透视窗口的全向视觉扫描、检测与语义特征检索。 | `perception/vision`、模型后端、球面投影 | S0 | P0 |
| DIS-004 | 建立球面主体跟踪：统一方向坐标、跨接缝/跨面关联、遮挡、预测与实测区分、身份切换统计。 | `tracking`、Subject Registry、证据帧 | S0 | P0 |
| DIS-005 | 对 IMU、音频和视觉候选取并集，完成时间窗口合并、事件边界扩展和证据串联。 | Discovery Pipeline、Event Registry | S0 | P0 |
| DIS-006 | 接入可替换 VLM 做事件语义、推荐理由和叙事作用判断；云端仅处理获授权的代理帧/片段。 | VLM Provider、隐私授权、模型预算 | S1 | P0 |
| DIS-007 | 生成 Candidate Pool：时间、事件、球面方向、主体、证据、置信度和 UNVERIFIED 状态；与 Selected Highlights 分离。 | Shot Candidate、本地索引、Review Report | S0 | P0 |
| DIS-008 | 建立 Recall@K、时间 IoU、跟踪成功率、身份切换和成本评测；执行 IMU-only、Vision-only、Hybrid 消融。 | Benchmark、模型选择、采样策略 | S1 | P0 |

**V0.3 Gate：** 建议以标注集 Candidate Recall ≥90%、基础时间覆盖率 100% 作为首发建议线，并按事件类别分别报告；阈值在 EVA-001 评审后冻结。静止机位精彩事件和相机背面事件必须进入专项验收。不得把高分 Top-K 结果当作“全部精彩片段”。

## 七、V0.4：虚拟摄影、动态渲染与 MP4 成片

| 工单 | 内容 | 影响范围 | 重要度 | 优先级 |
|---|---|---|---|---|
| CAM-001 | 从候选事件生成多类机位：主体、POV、环境、互动、动作、反应；输出构图、FOV 和推荐理由。 | Viewpoint Planner、Spatial Graph、Shot Candidate | S0 | P0 |
| CAM-002 | 按叙事用途进行候选机位多样化和可接受度评价，避免单一美学分数压平镜头功能。 | Viewpoint Ranking、Director 输入 | S1 | P0 |
| CAM-003 | 实现 Static、Pan、Zoom、Follow、Reveal 五类确定性运镜模板，统一编译成 VirtualCamera 关键帧。 | Motion Planner、VirtualCamera、运动知识库 | S0 | P0 |
| CAM-004 | 实现轨迹优化：主体可见性、构图、角速度/加速度、畸变、地平线、接缝和符号连续性；LLM 不逐帧输出角度。 | Trajectory Optimizer、NumPy/SciPy、Critic | S0 | P0 |
| CAM-005 | 把现有 CPU 重投影接入真实球面视频逐帧解码，按帧执行动态姿态/FOV，处理接缝、极点、色彩和 A/V 输出。 | Media Renderer、Frame Runtime、MP4 编码 | S0 | P0 |
| CAM-006 | 分离 Stitching、Stabilization、Reframing 后端；比较原厂与开源输出，记录防抖参考系，防止重复应用姿态。 | Runtime 后端接口、FrameGraph、画质 Benchmark | S0 | P0 |
| CAM-007 | 将选中候选编译为 ShotPlan 和 RenderRecipe，保留源区间、机位、轨迹、Handle、证据和有效分辨率估计。 | Shot Builder、Recipe Cache、身份绑定 | S1 | P0 |
| CAM-008 | 实现粗剪 Director：主题、事件覆盖、顺序、节奏、镜头去重和目标时长；素材不足时输出原因和实际时长。 | Editing Engine、Timeline Plan、Selected Highlights | S1 | P0 |
| CAM-009 | 实现基础音频链路：源音频保留、片段边界处理、合集连续混音和可选获授权音乐；禁止重复嵌入同一连续音轨。 | Audio Runtime、RenderRecipe、剪辑器 | S0 | P0 |
| CAM-010 | 输出独立 MP4、Highlight Reel 和 HTML Review Report；验证解码、帧数、时长、黑帧、音画同步与运镜连续性。 | Delivery、Review、Validate Output、FFmpeg | S0 | P0 |
| CAM-011 | 扩展增量缓存：输入帧、标定、轨迹、音频、编码器与后端版本进入摘要；只重渲染受影响镜头。 | Render Cache、Job Resume、磁盘管理 | S1 | P0 |

**V0.4 Gate：** 不经过 Codex，CLI 能从真实素材生成多个独立 MP4 和一条合集；视频源必须是真实连续球面帧；输出可完整解码，音画同步误差不超过 1 输出帧；所有镜头具有可回读轨迹。3 分钟目标只有在有效内容足够时才承诺，误差最多 1 输出帧。

## 八、V0.5：Agent 可调用 MVP

| 工单 | 内容 | 影响范围 | 重要度 | 优先级 |
|---|---|---|---|---|
| RUN-001 | 实现本地 Job Service：INSPECT→ANALYZE→DISCOVER→PLAN→RENDER→VALIDATE→DELIVER，持久化任务、阶段产物和状态。 | Runtime、SQLite、Job Manifest、状态机 | S0 | P0 |
| RUN-002 | 建立异步任务协议：Job ID、进度、日志、取消、断点恢复、结果查询和 PARTIAL/BLOCKED/FAILED。 | CLI/MCP 共用 API、后台执行器 | S0 | P0 |
| RUN-003 | 完成端到端 CLI：analyze、discover、viewpoints、motion、edit、render、validate；全部调用 Job Service，不另建业务逻辑。 | `360-agent/cli`、Runtime API | S0 | P0 |
| RUN-004 | 实现最小 MCP Server：inspect/index/discover/viewpoints/motion/build_shots/assemble/render/validate，以及 get_job/cancel_job。 | `360-agent/mcp`、任务协议、MCP SDK | S0 | P0 |
| RUN-005 | 编写 Codex Skill：适用场景、输入补全、工具顺序、预算、审查、失败处理与交付说明；提供可重复安装。 | `360-agent/skills`、安装器、宿主 Agent 集成 | S0 | P0 |
| RUN-006 | 实现 `serve` 生命周期、本地地址/端口、单实例与版本检查；安装一次后可被宿主 Agent 发现。 | Local Server、进程管理、健康检查 | S1 | P0 |
| RUN-007 | 落实 Local-first 权限：原始素材默认不上传，云端逐任务授权；设置分析、模型、磁盘和渲染预算。 | Security、Provider Config、Job Budget | S0 | P0 |
| RUN-008 | 建立失败恢复和执行回执：阶段重试、幂等、部分结果、磁盘不足、模型失败、后端崩溃和取消清理。 | Runtime、Receipts、Review Report | S1 | P0 |
| E2E-001 | 执行混合目录验收：Codex 接收一次自然语言任务，自动调用工具，产出独立动态 MP4、合集和报告。 | 全链路、真实 DJI+INSV 样本、验收证据 | S0 | P0 |

**V0.5 Gate：** 用户无需理解 UEP/OTIO，也无需打开原厂或专业剪辑软件；宿主 Agent 不处理帧数据；任务可查询进度和取消；最终 MP4、候选池、选择理由和验收回执均来自本地 Runtime。混合 RAW 验收只在 MED-005 所声明的平台执行。

## 九、V1.0：可发布成片版

| 工单 | 内容 | 影响范围 | 重要度 | 优先级 |
|---|---|---|---|---|
| REL-001 | 构建 macOS/Windows 安装与升级包，管理 FFmpeg、模型和原生 SDK 的可选组件及许可；brew 命令只有在发布后才能公开。 | Packaging、安装器、更新、许可证 | S0 | P0 |
| REL-002 | 建立真实性能基准：解码、拼接、分析、跟踪、渲染、显存和磁盘；依据数据选择 Metal/CUDA/CPU，不预设加速比。 | Benchmark、GPU 后端、硬件矩阵 | S0 | P0 |
| REL-003 | 验证长视频和大素材库：分段任务、恢复、代理清理、磁盘水位、内存上限和异常退出。 | Runtime、Storage、Job Resume | S0 | P0 |
| REL-004 | 与原厂 Studio 做几何、清晰度、接缝、防抖、色彩和有效分辨率对照，发布质量限制。 | Quality Benchmark、RenderRecipe、兼容声明 | S0 | P0 |
| REL-005 | 完成模型后端替换、离线降级、成本记录和授权审计；验证无云端时哪些任务仍可交付。 | Provider Abstraction、任务经济性、隐私 | S1 | P0 |
| REL-006 | 发布准确的能力矩阵：品牌、型号、固件、OS、GPU、输入、画幅、音频和已知限制。 | Docs、Capability Manifest、安装检查 | S0 | P0 |
| REL-007 | 进行目标用户私测，测量有效自主交付率、镜头保留率、人工节省时间、失败类型和每小时素材成本。 | Product Analytics、Askovo/Verovo、发布评审 | S1 | P0 |
| REL-008 | 完成发布门禁：崩溃恢复、升级回滚、样本回归、安全审查、诊断包和已知问题清单。 | Release Engineering、Support、CI | S0 | P0 |

**V1.0 Gate：** 支持范围内任务可重复交付；性能与质量以真实数据发布；建议至少完成 5 名目标创作者的真实素材私测，再决定公开发布。不得以合成 Benchmark 替代真实用户素材。

## 十、V1.1：专业工程模式

| 工单 | 内容 | 影响范围 | 重要度 | 优先级 |
|---|---|---|---|---|
| UEP-001 | 从 Job Manifest 按需生成完整 UEP Package，保留原始素材、空间语义、ShotPlan、轨迹、Recipe 和证据。 | UEP Compiler、E3、项目保存 | S1 | P1 |
| UEP-002 | 完善 E1 独立镜头与 Handle、专业编码、音频和绑定表，复用现有 OTIO 身份模型。 | Media Delivery、ShotBinding、Relink | S1 | P1 |
| UEP-003 | 产品化 Premiere FCP7 XML 与 Resolve OTIO 导出，补齐 Capability Manifest 和静默损耗报告。 | Project Compiler、TranslationReceipt | S1 | P1 |
| UEP-004 | 在真实 Premiere/Resolve 中执行导入、编辑、保存和渲染 G4；记录应用版本和 HostReceipt。 | 宿主测试机、UXP/Scripting API、G4 | S0 | P1 |
| UEP-005 | 实现多级 Relink、Baseline Snapshot、三方差分与冲突报告；歧义时返回 AMBIGUOUS。 | Relink、NLE 回读、增量修改 | S1 | P1 |
| UEP-006 | 按用户需求增加 Final Cut 与剪映，分别执行真实版本宿主验收，不用 DTD/Schema 代替 G4。 | FCPXML、剪映草稿、宿主适配器 | S2 | P1 |

**V1.1 Gate：** 用户可在 NLE 中调整顺序和入出点，回读 UEP 后重新取景指定镜头，其他人工编辑保持不变；冲突和损耗必须显式报告。

## 十一、V1.2：专业智能与生态扩展

| 工单 | 内容 | 影响范围 | 重要度 | 优先级 |
|---|---|---|---|---|
| INT-001 | 为 9:16 独立搜索构图、FOV 和轨迹，与 16:9 分别规划，不做末端简单裁切。 | Viewpoint/Motion/Director、双画幅交付 | S1 | P1 |
| INT-002 | 推进 E2 原生全景关键帧和 Studio 工程互通，按宿主能力选择 EXACT/APPROXIMATED/BAKED。 | Native Adapters、UXP/OFX/FCPXML/Studio REA | S1 | P2 |
| INT-003 | 增加高级叙事、节奏、个性化摄影和风格控制，并以镜头保留率和人工修改量评估。 | Director、Critic、Preference Profile | S1 | P2 |
| INT-004 | 扩展普通视频、无人机、多机位、VR180 和空间视频，复用 Discovery/Tracking/Director。 | Media Adapters、Spatial Graph、产品兼容矩阵 | S2 | P2 |
| INT-005 | 在明确授权下积累素材×意图×摄影决策×结果数据；未采用候选不自动作为负样本。 | Cinematography Dataset、训练与评估、隐私治理 | S1 | P2 |
| INT-006 | 研究端侧事件标记与摄影建议模型蒸馏，验证延迟、功耗和隐私收益。 | Edge Model、相机/硬件集成、长期研究 | S2 | P2 |

**V1.2 Gate：** 各能力独立评审、独立发布；竖屏需通过独立构图与动态轨迹验收，E2 需通过真实宿主关键帧回读，摄影数据需具备明确授权与可用性证明，端侧模型需以实测延迟和功耗决定立项。

## 十二、关键依赖与并行方式

1. **主关键路径：** MED-001/002 → MED-004/005/008 → DIS-001/003/005 → CAM-001/003/005 → CAM-008/010 → RUN/E2E。
2. **可提前并行：** EVA-001 标注规范、ARC-002 Job Manifest、RUN-001/002 任务协议可在媒体后端研发期间进行，但不得伪造媒体结果。
3. **可复用现有资产：** 时间模型、FrameGraph、四元数、VirtualCamera、RenderRecipe、CPU 投影、缓存思路、TranslationReceipt 和 Shot Candidate。
4. **必须替换或扩展的当前实现：** 静态图片源改为真实视频帧源；同步短命令改为持久化异步 Job；CLI 直接调用函数改为 CLI/MCP 共用 Runtime API。
5. **明确退出 MVP 关键路径：** NLE 深度适配、E2、工程回读、9:16、多 GPU 生产内核和复杂叙事风格。

## 十三、风险与版本停止条件

| 风险/实验结果 | 必须采取的调整 |
|---|---|
| Mac INSV Reader 未达到 MED-006 Gate | Mac 明示仅支持球面 MP4 兼容输入；混合 RAW 在受支持 Windows 环境验收，不发布虚假 Mac 能力。 |
| OpenOSV 画质或稳定性不足 | 隔离 DJI 后端并评估替代拼接器；P0 不得暗中要求用户先手动操作原厂软件。 |
| IMU 对召回贡献低 | 保留为辅助证据，资源转向全向视觉与音频；依据 DIS-008 数据决定。 |
| Candidate Recall 未达冻结阈值 | 不进入“全部精彩片段”宣传，也不以 Top-K 高分代替；先补模型、采样或事件分类。 |
| 动态渲染超出时间/显存预算 | 优先代理、分段和增量渲染，再依据 REL-002 选择 GPU；不提前承诺实时。 |
| AI 机位低于原厂 | 聚焦用户意图检索、候选多样性和专业工作流，保留人工选择入口。 |
| 合集素材不足目标时长 | 输出实际时长、原因和可选补充候选，不重复镜头凑时长。 |
| 宿主 Agent 调用不稳定 | 保持 CLI 完整可交付，MCP 仅做同一 Runtime 的协议封装，不复制业务逻辑。 |
| 单任务成本过高 | 降低代理采样、限制高精度 VLM 区域、使用本地小模型；向用户显示预算与降级结果。 |

## 十四、立即执行顺序

**下一版本只启动 V0.2，不继续扩展 NLE：**

1. MED-001：取得授权 INSV/OSV/LRF、分段文件和原厂对照。
2. MED-002：锁定后端版本、许可证和 Windows+独显/Apple Silicon 测试条件。
3. MED-003/004/005：先完成真实素材识别与两品牌 Reader。
4. MED-008/009：统一逐帧媒体、音频、IMU 和时间接口。
5. MED-010：以真实 ImportReceipt 判断是否通过 V0.2。

**V0.2 未通过前，可以把 Agent 任务协议和标注规范作为并行工作，但不得宣布 Discovery、自动运镜或混合 RAW 端到端链路已经跑通。**
