# 先冻结素材、标注与基线条件，再做跨版本客观对比

这份规范定义 Vidovo 全景剪辑 Benchmark 的测试集构成、Pilot 与 V1 规模、单样本数据结构、多参考原则、四套对照基线与八步测试闭环。

## 1. 三类交叉测试集

1. **A. 七大场景测试集**：运动与极限运动（P0）、旅行与风景（P0）、家庭与亲子（P1）、第一视角冒险（P1）、宠物与动物（P2）、社交与多人活动（P2）、表演与赛事（P2）。
2. **B. 十二类技术挑战集**：`fast_motion`（快速运动）、`subject_occlusion`（主体遮挡）、`sudden_out_of_frame`（突然出框）、`multi_subject_motion`（多主体运动）、`near_stitch_seam`（近拼接缝）、`near_spherical_pole`（近极区）、`low_light`（低光）、`complex_background`（复杂背景）、`imu_anomaly`（IMU 异常）、`missing_audio`（音频缺失）、`low_source_resolution`（画质不足）、`long_idle_footage`（长时间无高光）。
3. **C. 七类用户需求测试集**：同一素材交叉测试不同指令——找出所有精彩片段、剪成最精彩的 30 秒、制作旅行记录、制作运动集锦、只保留人物互动、保持第一视角体验、制作有故事性的社交短片。

## 2. 两阶段规模与数据划分隔离

- **阶段一 Pilot Benchmark**：**56 条**（7 场景 × 每场景 8 条），单条 3–10 分钟，标注 ≥150 个事件，覆盖常规与困难样本，建立人工基线与好/坏镜头样片库。
- **阶段二 V1 Benchmark**：**140 条**（7 场景 × 每场景 20 条），扩展多品牌/多分辨率/长素材与横竖画幅，建立长期冻结测试集。

划分硬约束：按原始拍摄会话（`session_id`）和素材 SHA-256 严格隔离 `TRAIN / VALIDATION / TEST`，同一会话或素材禁止跨划分出现；同一素材允许在同一划分内测试不同用户指令。每条金标须具备至少 2 位独立标注员、裁定记录（`adjudication_ref`）和素材授权证明（`source_authorization_ref`）。

## 3. 单样本数据结构与多参考原则

| 数据项 | 内容说明 |
| --- | --- |
| 原始素材与传感器 | 全景视频、音轨、可用 IMU/GPS（留存本地，不入 Git） |
| 场景与主体标注 | 场景类型、环境描述、人物/物体唯一 ID |
| 事件与高光标注 | 事件类型、多个可接受区间、五阶段与 S/A/B/C 等级 |
| 参考镜头与运镜 | 可接受视角集合、景别、构图与参考姿态轨迹 |
| 剪辑参考与失败样本 | 镜头顺序/时长参考，以及典型失败缺陷和根因 |

**多参考原则**：同一高光允许存在多个合理拍法（如滑雪跳跃的侧面与后方视角）。评测支持多组 `acceptable_ranges_ns` 和 `acceptable_viewpoints`，结合专业评审分、A/B 盲评偏好与技术硬约束判定，不要求模型逐帧复刻某一条人工轨迹。

## 4. 四套对照基线

| 基线 | 角色 | 必须保留的证据 |
| --- | --- | --- |
| 人工专业剪辑 (`HUMAN_PRO`) | 质量上限参考 | 剪辑任务、工具、成片与独立人工复核 |
| Insta360 Studio (`INSTA360_STUDIO`) | 成熟全景产品参照 | 软件版本、输出设置与成片 |
| DJI 原生剪辑工具 (`DJI`) | 硬件生态参照 | 设备与软件版本、输出设置与成片 |
| Vidovo (`VIDOVO`) | 待测系统 | 版本号、候选池、入选事件、Shot Plan、质量回执与成片 |

比较时必须确保四套基线使用相同原始素材、相同输出画幅与目标时长。

## 5. 八步标准化测试闭环与 CLI 用法

1. **冻结测试条件**：锁定素材 SHA-256、指令、画幅、时长、版本，生成 `conditions_sha256`。
2. **执行自动剪辑**：运行 `vidovo edit` 保存候选池、Scene/Event Graph、Shot Plan、Sequence Plan、Shot Critic 与 MP4。
3. **导出运行记录**：自动桥接候选、入选区间、采样率、构图与运动客观指标。
4. **独立人工逐镜头 Review**：按 7 维 1–5 分打分并标注缺陷分类与 S0–S3 严重度。
5. **三角色盲评 MOS 与 A/B 对照**：隐藏版本身份录入 `EXPERT / TARGET_USER / INDEPENDENT` 评分。
6. **问题归因**：按七类根因定位问题所属模块。
7. **跨版本对比**：用 `--previous-report` 在相同冻结条件下计算指标增减。
8. **回归复测**：修复后重跑冻结集，确认提升项与退化项。

```bash
vidovo benchmark-init-pilot pilot-manifest.json
vidovo editorial-schema benchmark > benchmark.schema.json
vidovo benchmark-run JOB_ID --version-label v1.9.3 > vidovo-run.json
vidovo benchmark-review pilot-manifest.json --markdown review-report.md > report.json
vidovo benchmark-review next-manifest.json --previous-report report.json --markdown diff-report.md > diff.json
vidovo benchmark-review pilot-manifest.json --require-pass
```

## 边界说明

当前仓库已交付 56 条 Pilot 脚手架生成、自动指标导出、门禁计算与 Markdown 标准报告生成工具。56 条与 140 条真实授权全景素材、好/坏镜头样片库、三套对照成片和独立人工盲评仍属外部数据采集工作，未补齐前正式验收保持未测状态。
