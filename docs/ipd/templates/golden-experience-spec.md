# Golden Experience 规格模板

版本：1.0  
用途：把 GE-01/02/03 写成可执行、可评测、可复现的规格

## 1. 基本信息

```yaml
ge_id: GE-01
name: 运动精彩片段发现与智能运镜
owner_role: Design Lead
gate_id: G2
status: DRAFT
version: 1.0
```

## 2. 用户与任务

| 项目 | 内容 |
|---|---|
| 目标用户 | 运动/户外创作者 |
| 场景 | 滑雪、骑行、潜水 |
| 用户表达 | “帮我找到最精彩的动作，生成一条 30 秒竖屏视频。” |
| 真实任务 | 从 3 分钟素材到可发布 30 秒竖屏视频 |
| 当前工作流 | 相机软件 + 手工 keyframe + NLE |
| 当前耗时 | 待访谈记录 |
| 当前失败 | 漏高光、主体出框、运镜生硬 |

## 3. 输入

```yaml
source:
  duration_min: 3
  projection: equirectangular
  resolution: ">= 3840x1920"
  fps: 30
  audio: true
  authorization: required
  max_files: 1
```

## 4. 输出

| 输出 | 规格 | 必需 |
|---|---|---|
| 高光片段 | 时间范围、事件类型、置信度 | 是 |
| 候选视角 | 2–3 个，含方向与理由 | 是 |
| 运镜方案 | Static/Follow/Reveal，含轨迹 | 是 |
| MP4 | 1080×1920 / 30fps / 30s / H.264 | 是 |
| 可编辑工程 | UEP/OTIO/NLE（按需） | 否 |
| 审查记录 | 候选、选择、修改、理由 | 是 |

## 5. 约束

- 单光心 360°，不改变拍摄位置；
- 不虚构不存在的镜头；
- 不默认渲染未选候选；
- 主体关键动作可见率 ≥95%；
- 地平线偏差 ≤3°；
- 音画同步 ≤1 帧；
- 输出可播放；
- 不静默丢失工程信息。

## 6. 体验流程

```text
1. 用户提交素材与任务
2. 系统给出素材理解摘要
3. 系统给出 2–3 个高光候选
4. 用户选择/拒绝/修改
5. 系统给出视角与运镜候选
6. 用户预览、比较、选择
7. 系统高质量渲染
8. 用户审查、定点修改
9. 用户接受/导出/继续编辑
```

每一步记录：

- 时间；
- 操作；
- 系统建议；
- 用户修改；
- 失败/重试。

## 7. 验收标准

| 维度 | 指标 | 目标 | 测量 |
|---|---|---|---|
| 高光 | 召回/精度 | ≥90% / ≥80% | 双人 Gold |
| 镜头 | MOS | ≥4.0 | 三角色盲评 |
| 运镜 | MOS / Hard Fail | ≥4.0 / 0 | 盲评 + 客观 |
| 主体 | 可见率 | ≥95% | 跟踪真值 |
| 叙事 | 成片 MOS | ≥4.0 | 盲评 |
| 体验 | HED | ≤0.35 | AI 提案 vs 接受 |
| 体验 | TTAO | 待基线 | 计时 |
| 交付 | 技术 QA | PASS | 确定性检查 |
| 用户 | 接受 | ≥4/5 | 真实任务 |

## 8. 失败模式

| 失败 | 严重度 | 归因 | 处理 |
|---|---|---|---|
| 必需动作缺失 | S0 | Understand/Discovery | 停止交付，修召回 |
| 主体出框 | S0 | Viewpoint/Motion | 修轨迹/构图 |
| 错误主体 | S0 | Understand | 修身份/跟踪 |
| 运镜眩晕 | S1 | Motion | 修速度/平滑 |
| 重复镜头 | S2 | Director | 去重/排序 |
| 空镜过多 | S2 | Director | 叙事规则 |
| 音画不同步 | S0 | Render | 停止交付 |
| 工程静默丢失 | S0 | Interop | 停止 apply |

## 9. 实验设计

```yaml
experiment_id: EXP-GE01
design: A/B/C/D same-footage
participants: 5
tasks: 1 per participant
baseline: manual + native app + general agent
primary_metric: acceptance rate
secondary: HED, TTAO, shot MOS, film MOS
stop: <2/5 accept after one repair cycle
```

## 10. 证据

| 证据 | 类型 | 路径 |
|---|---|---|
| 原始素材 | 授权 | |
| 系统输出 | MP4/工程 | |
| 用户操作 | 录屏/日志 | |
| 评分 | MOS/Hard Fail | |
| 接受记录 | 问卷/访谈 | |
| 修改记录 | HED | |

## 11. 对外表述

- 未通过 G2：不能写“用户认可”；
- 只有内部测试：不能写“行业领先”；
- 只有短片：不能写“支持长素材”；
- 文件级回读：不能写“支持 Premiere/Resolve”；
- 没有付费：不能写“商业验证”。

## 12. 评审检查

- [ ] 任务真实、完整、可交付；
- [ ] 输入/输出规格冻结；
- [ ] 验收标准预注册；
- [ ] 失败模式与 Hard Fail 明确；
- [ ] A/B/C/D 对照可执行；
- [ ] 证据路径与匿名化明确；
- [ ] 结论边界明确。
