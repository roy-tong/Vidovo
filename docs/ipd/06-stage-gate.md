# 第六阶段：IPD Stage-Gate 与开发验证

日期：2026-12-12  
状态：G0–G5 全部 `BLOCKED`；未召开 Gate 评审  
机器可读定义：`docs/ipd/repository.json`

## 1. Gate 原则

1. Gate 不是审批形式，而是**证据检查点**。
2. 没有证据的 `GO` 决议无效，系统判为 `INVALID`。
3. 上游 Gate 未通过，下游 Gate 不能通过。
4. 证据等级按领域解释，TECHNICAL 不能替代 USER。
5. 门槛必须在实验前冻结，不能看到结果后修改。
6. `BLOCKED` 不是失败，是“当前证据不足”。
7. Gate 可以 `GO`、`HOLD`、`STOP`、`PIVOT`；不是只有“通过/不通过”。

## 2. 六个 Gate

### G0：Opportunity Gate — 是否值得做？

| 项目 | 要求 |
|---|---|
| 核心问题 | 是否存在真实、可接触、有商业潜力的目标场景？ |
| 必需证据 | MARKET E1 桌面研究；USER E2 问题证据，≥5 名独立参与者 |
| 交付物 | 市场机会报告、VOC 数据库、JTBD & Need Matrix、竞品情报报告 |
| 通过条件 | 至少一个场景有真实问题、明确用户、可接触渠道和初步商业假设 |
| 当前状态 | `BLOCKED`；缺 `G0-USER-PROBLEM` |

### G1：Product Definition Gate — 到底做什么？

| 项目 | 要求 |
|---|---|
| 核心问题 | 用户价值、产品边界和验收标准是否明确？ |
| 必需证据 | USER E2，≥15 名独立参与者；MARKET E1；TECHNICAL E1 |
| 交付物 | Product Thesis、JTBD/需求优先级、产品范围、GE 规格、CTQ、PRD v0.1 |
| 通过条件 | 主攻场景与相邻场景明确；范围与非范围明确；CTQ 可测量 |
| 当前状态 | `BLOCKED`；上游 G0 未通过，用户证据不足 |

### G2：Experience Prototype Gate — 用户是否认可？

| 项目 | 要求 |
|---|---|
| 核心问题 | 真实用户能否完成完整任务并接受结果？ |
| 必需证据 | USER E4，≥5 名参与者；QUALITY E2 专家复核；TECHNICAL E2 原型基准 |
| 交付物 | 可运行原型、标杆素材、标杆成片、A/B/C/D 对照、用户测试报告 |
| 通过条件 | ≥5 名用户完成真实任务并接受；专家复核无硬失败；原型可复现 |
| 当前状态 | `BLOCKED`；无原型与用户证据 |

### G3：Engineering Feasibility Gate — 技术是否可行？

| 项目 | 要求 |
|---|---|
| 核心问题 | 关键 CTQ 是否有可行工程路径，成本与风险是否可接受？ |
| 必需证据 | 至少 3 条 TECHNICAL E2；QUALITY E2；BUSINESS E2 成本模型 |
| 交付物 | 技术方案、算法验证、格式矩阵、性能报告、成本测算、风险清单 |
| 通过条件 | 关键指标可复现；长素材/宿主/成本边界明确；停止条件明确 |
| 当前状态 | `BLOCKED`；长素材、Gold、成本、宿主不足 |

### G4：Design Validation Gate — 产品是否达标？

| 项目 | 要求 |
|---|---|
| 核心问题 | Beta 是否达到预定义质量，并具备真实业务价值？ |
| 必需证据 | USER E4，≥10 名参与者；QUALITY E4 盲评 MOS；TECHNICAL E4 宿主/目标环境；BUSINESS E3 试点经济性 |
| 交付物 | 完整 Beta、真实用户测试、Benchmark、可靠性报告、业务试点报告 |
| 通过条件 | 质量达到预注册标准；用户接受率与任务经济性达到目标 |
| 当前状态 | `BLOCKED`；无 Beta、无盲评、无宿主、无试点 |

### G5：Launch Gate — 是否值得规模化？

| 项目 | 要求 |
|---|---|
| 核心问题 | 是否有真实付费、复购或持续使用证据，支持规模化？ |
| 必需证据 | USER E5，≥3 名参与者；BUSINESS E5 付款/合同；QUALITY E4；TECHNICAL E5 生产环境 |
| 交付物 | 正式版本、发布与运营方案、定价、支持体系、数据回收机制 |
| 通过条件 | 不只是“能运行”，而是有真实付费/合同与可持续单位经济性 |
| 当前状态 | `BLOCKED`；无付款、无合同、无发布批准 |

## 3. 证据要求速查

| Gate | USER | MARKET | TECHNICAL | QUALITY | BUSINESS |
|---|---|---|---|---|---|
| G0 | E2 ×5 人 | E1 | — | — | — |
| G1 | E2 ×15 人 | E1 | E1 | — | — |
| G2 | E4 ×5 人 | — | E2 | E2 | — |
| G3 | — | — | E2 ×3 | E2 | E2 |
| G4 | E4 ×10 人 | — | E4 | E4 | E3 |
| G5 | E5 ×3 人 | — | E5 | E4 | E5 |

“×N 人”指去重后的独立参与者，不是证据记录条数。参与者必须使用匿名 ID，不能重复计数。

## 4. 四维评审

每个 Gate 必须同时评审四个维度，不能用一个维度的高分掩盖另一个维度的缺失。

| 维度 | 主要问题 | 责任角色 | 典型证据 |
|---|---|---|---|
| Business | 市场是否值得投入？ | Product Lead / Commercial Lead | 市场模型、付费试点、成本 |
| User | 用户是否认可？ | Research Lead / Design Lead | VOC、任务完成、接受度、信任 |
| Engineering | 技术是否可行？ | Tech Lead | 基准、性能、宿主、风险 |
| Quality | 结果是否达到标准？ | Eval Lead / QA Lead | Gold、MOS、硬失败、回归 |

### 4.1 评审 quorum

- 至少 4 个维度各有 1 名有投票权的 Owner。
- 产品/研究/技术/评测/商业中，任一维度缺席则只能 `HOLD`，不能 `GO`。
- 利益冲突（例如功能负责人评审自己的功能）必须披露。
- 用户研究负责人不能同时是唯一的数据分析者。

## 5. 决议类型

| 决议 | 含义 | 后续动作 | 有效期 |
|---|---|---|---|
| `GO` | 证据满足，进入下一阶段 | 分配资源、更新路线图 | 到下一 Gate；条件未满足则自动 `HOLD` |
| `HOLD` | 证据不足或需补充 | 明确缺口、Owner、截止日 | 30 天；到期重审 |
| `STOP` | 不值得继续 | 停止投入、保留资产、记录原因 | 长期，除非新证据触发重开 |
| `PIVOT` | 方向调整 | 改写 Thesis、范围、Gate 要求 | 立即生效，需新 Gate 计划 |

### 5.1 GO 的条件

- 所有必需证据满足；
- 上游 Gate 已 `PASSED`；
- 四维评审无否决；
- 决议明确记录证据 ID；
- 条件和风险已写入 Decision Record。

### 5.2 一票否决

任一维度可以投 `STOP`/`HOLD`，但必须给出：

- 具体证据或缺口；
- 影响的 Gate 要求；
- 可修复路径；
- 复审时间。

不能以“感觉不行”行使否决。

## 6. 机器可读 Gate

`repository.json` 中每个 Gate 包含：

- `requirements`：领域、最低等级、最低证据数、最低参与者数、证据类型；
- `entry_gate_ids`：上游 Gate；
- `deliverable_refs`：交付物路径；
- `reviewer_roles`：评审角色。

CLI：

```bash
# 全部 Gate
.venv/bin/vidovo ipd gate --repo docs/ipd/repository.json

# 单个 Gate
.venv/bin/vidovo ipd gate G0 --repo docs/ipd/repository.json
```

退出码：

| 状态 | 退出码 |
|---|---|
| `PASSED` | 0 |
| `READY_FOR_REVIEW` / `HELD` | 2 |
| `BLOCKED` / `INVALID` / `STOPPED` / `PIVOTED` | 1 |

`GO` 决议如果没有满足证据，Gate 状态为 `INVALID`，`validate` 会报 `GO_WITHOUT_EVIDENCE`。

## 7. 当前状态

| Gate | 状态 | 主要缺口 |
|---|---|---|
| G0 | `BLOCKED` | 5 名用户 E2 问题证据 |
| G1 | `BLOCKED` | 15 名用户 E2；上游 G0 |
| G2 | `BLOCKED` | 5 名用户 E4；专家复核；原型基准 |
| G3 | `BLOCKED` | 3 条技术 E2；质量 E2；成本 E2 |
| G4 | `BLOCKED` | 10 名用户 E4；盲评；宿主；试点 |
| G5 | `BLOCKED` | 付费/合同；生产环境；发布批准 |

**没有任何 Gate 通过。** 现有工程证据只能支持 TECHNICAL/QUALITY 的部分主张，不能替代用户、市场或商业证据。

## 8. Gate 日历

| 时间 | 事件 | 产出 |
|---|---|---|
| Day 21 | G0 评审 | 机会地图、VOC、竞品计划、初步商业假设 |
| Day 42 | G1 + G2 评审 | 产品定义、GE 原型、用户测试、CTQ |
| Day 68 | G3 评审 | 技术可行性、互操作矩阵、性能、成本 |
| Day 90 | G4 准备评审 | Beta 范围、预注册指标、路线图、工单 |
| G4 之后 | G4 正式评审 | Beta、盲评、宿主、试点 |
| G5 之前 | G5 评审 | 付费、合同、发布准备 |

G4/G5 不在 90 天内强行通过。

## 9. 变更控制

以下变更必须写 Change Memo，并重新评审：

- Gate 要求或阈值变化；
- 目标用户/场景变化；
- 产品范围/非范围变化；
- 实验主指标/停止规则变化；
- 商业模式/定价变化；
- 关键依赖/供应商变化。

禁止：

- 看到结果后降低门槛；
- 把失败实验从记录中删除；
- 用新指标替换预注册指标；
- 把 `HOLD` 当成 `GO`；
- 在 G0 未通过时扩大功能范围。

## 10. Gate 评审检查清单

评审前：

- [ ] `vidovo ipd validate` 通过；
- [ ] `vidovo ipd trace` 无错误；
- [ ] 证据记录有原始来源、日期、参与者、范围；
- [ ] 实验预注册与结果一致；
- [ ] 未解决的冲突/反例已列出；
- [ ] 交付物链接可访问；
- [ ] 决议草案与证据 ID 对应。

评审后：

- [ ] Decision Record 写入 `repository.json`；
- [ ] 条件、Owner、截止日明确；
- [ ] 未通过项进入下一轮研究；
- [ ] 路线图/工单已更新；
- [ ] 对外表述与证据等级一致。
