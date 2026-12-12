# Vidovo 90 天 IPD 执行计划

日期：2026-12-12  
范围：G0–G3，G4 准备；不包含 G4/G5 强行通过  
原则：不推翻现有 UEP/技术架构，不暂停必要维护，新增功能必须追溯到需求与 Gate

## 1. 90 天的目标

不是“做完产品”，而是完成四个可审计的判断：

1. 是否存在真实、高频、值得付费的用户问题？
2. 哪个 Golden Experience 最值得主攻？
3. 技术、成本、互操作边界是否支持继续投入？
4. 下一阶段的 PRD、路线图、工单和 Owner 是否清晰？

## 2. 团队与角色

| 角色 | 职责 | 投入假设 |
|---|---|---|
| Product Lead | 产品判断、Gate 主持、范围与优先级 | 1.0 FTE |
| Research Lead | VOC、用户测试、证据质量 | 1.0 FTE |
| Design Lead | GE 原型、交互、可解释性、Review | 1.0 FTE |
| Tech Lead | 技术可行性、架构、性能、宿主 | 1.0 FTE |
| Algorithm Engineer | 高光、跟踪、取景、运镜实验 | 1.0–2.0 FTE |
| Eval/Data Lead | Gold、标注、MOS、Benchmark | 1.0 FTE |
| Commercial Lead | 定价、付费研究、试点 | 0.5 FTE |
| QA/Release Lead | 交付 QA、宿主、发布准备 | 0.5 FTE |
| PMO/Research Ops | 仓库、追溯、会议、变更记录 | 0.5 FTE |

合计约 **7.5–8.5 FTE**。这是资源假设，不是编制承诺。

## 3. 四个阶段

### 阶段一：机会与需求研究（Day 1–21）

**目标：通过 G0，确定 2–3 个候选高价值场景。**

| 任务 | 方法 | 交付物 | Owner |
|---|---|---|---|
| P1-01 招募 25 人 | 筛选、同意书、排期 | 参与者名册（匿名） | Research Lead |
| P1-02 前 5 人 VOC | 75 分钟深访 + 真实项目展示 | 5 份 E2 问题证据 | Research Lead |
| P1-03 竞品桌面拆解 | 公开资料 + 功能矩阵 | 竞品桌面基线 | Product Lead |
| P1-04 竞品实验室准备 | 统一素材、任务、输出规格 | 实验室协议 | Research Lead |
| P1-05 12 场景需求分析 | 访谈编码 + 亲和图 | JTBD & Need Matrix | Research Lead |
| P1-06 市场模型输入 | 客户数、ARPU、频率假设 | 输入表（标记假设） | Commercial Lead |
| P1-07 G0 评审 | 四维检查 | Gate Review + Decision | Product Lead |

**G0 通过门槛：**

- ≥5 名用户 E2 问题证据；
- MARKET E1 桌面基线；
- 至少 2–3 个候选场景；
- 每个场景有目标用户、问题、现有替代方案、初步商业假设。

**G0 输出：** 主攻候选、相邻候选、停止/暂缓清单。

### 阶段二：产品体验验证（Day 22–42）

**目标：通过 G1/G2，确定一个主攻场景和一个相邻场景。**

| 任务 | 方法 | 交付物 | Owner |
|---|---|---|---|
| P2-01 完成 25 人 VOC | 访谈 + 编码 | VOC Database | Research Lead |
| P2-02 竞品实验室执行 | 5 款产品同素材同任务 | Competitive Intelligence Report | Research Lead |
| P2-03 产品定义工作坊 | 定位、范围、非范围、CTQ | Product Thesis v1 | Product Lead |
| P2-04 GE-01 原型 | 运动高光 + 智能运镜 | 可运行原型 + 成片 | Design/Tech |
| P2-05 GE-02 原型 | 旅行叙事剪辑 | 可运行原型 + 成片 | Design/Tech |
| P2-06 GE-03 原型 | 工程转换 | 转换报告 + 工程文件 | Tech Lead |
| P2-07 A/B/C/D 对照 | 同素材、同任务、随机顺序 | 时间/质量/接受度报告 | Research Lead |
| P2-08 专家复核 | 7 维镜头评分 + Hard Fail | Expert Review | Eval Lead |
| P2-09 G1/G2 评审 | 四维检查 | Decision Records | Product Lead |

**G1 通过门槛：**

- ≥15 名用户 E2；
- 产品范围/非范围明确；
- CTQ 与测量方法冻结；
- 主攻/相邻场景明确。

**G2 通过门槛：**

- ≥5 名用户 E4 接受；
- 专家复核无硬失败；
- 原型可复现；
- HED/TTAO 有基线记录。

### 阶段三：技术与商业验证（Day 43–68）

**目标：通过 G3，确认投入范围、成本与风险。**

| 任务 | 方法 | 交付物 | Owner |
|---|---|---|---|
| P3-01 高光 Gold | 双人标注 + 裁决 | Real Gold Set | Eval Lead |
| P3-02 空间感知 A–E | 等预算对照 | Perception Benchmark | Eval Lead |
| P3-03 镜头规划 A–E | 盲评 + 成对比较 | Planning Benchmark | Eval Lead |
| P3-04 长素材性能 | 10 分钟/1 小时授权素材 | Performance Report | Tech Lead |
| P3-05 宿主验证 | Premiere/Resolve 指定版本 | Host Matrix | Tech Lead |
| P3-06 互操作保真 | 逐特征映射 | Fidelity Matrix | Tech Lead |
| P3-07 成本模型 | 算力/模型/存储/支持 | Unit Cost Model | Commercial Lead |
| P3-08 付费意愿 | 真实报价 + 试点 | Pricing/Pilot Report | Commercial Lead |
| P3-09 G3 评审 | 四维检查 | Decision Record | Product Lead |

**G3 通过门槛：**

- ≥3 条 TECHNICAL E2；
- QUALITY E2；
- BUSINESS E2 成本模型；
- 关键风险与停止条件明确；
- 长素材/宿主/成本边界可解释。

### 阶段四：产品定义与投资决策（Day 69–90）

**目标：冻结产品定位，形成 PRD、路线图、工单和 G4 准备。**

| 任务 | 方法 | 交付物 | Owner |
|---|---|---|---|
| P4-01 产品定位冻结 | 工作坊 + 证据复核 | Product Thesis v2 | Product Lead |
| P4-02 产品组合 | Core/UEP/Interop/Agent | Portfolio Decision | Product Lead |
| P4-03 版本规划 | 依赖、风险、资源 | Roadmap v1 | Product Lead |
| P4-04 研发工单 | 需求→能力→工单→测试 | Work Orders | Tech Lead |
| P4-05 预注册 G4 | 指标、样本、停止规则 | G4 Protocol | Eval Lead |
| P4-06 商业方案 | 定价、渠道、支持 | Commercial Plan | Commercial Lead |
| P4-07 G4 准备评审 | 四维检查 | G4 Readiness Report | Product Lead |

**Day 90 输出：**

- Vidovo PRD v1；
- 产品组合与资源分配；
- 12 个月路线图；
- R&D 工单与 Owner；
- G4 预注册协议；
- 明确的停止/延后清单；
- Gate Review Report。

## 4. 周节奏

| 时间 | 活动 | 产出 |
|---|---|---|
| 周一 30 min | 研究/研发同步 | 本周问题、依赖、风险 |
| 周三 60 min | 证据评审 | 新证据、等级、冲突、反例 |
| 周五 60 min | 决策/变更 | Decision Log、Change Memo、仓库更新 |
| 每两周 | 用户测试/竞品实验室 | 原始记录、复盘 |
| 每月 | 投资组合评审 | 资源调整、停止清单 |

## 5. 交付物登记

| ID | 交付物 | 截止 | Owner | Gate |
|---|---|---|---|---|
| D01 | 市场机会地图 | Day 14 | Product Lead | G0 |
| D02 | VOC Database（25 人） | Day 35 | Research Lead | G0/G1 |
| D03 | JTBD & Need Matrix | Day 21 | Research Lead | G0 |
| D04 | Competitive Intelligence Report | Day 35 | Research Lead | G0/G1 |
| D05 | Product Thesis v1 | Day 35 | Product Lead | G1 |
| D06 | GE-01/02/03 原型 | Day 42 | Design/Tech | G2 |
| D07 | A/B/C/D 对照报告 | Day 42 | Research Lead | G2 |
| D08 | CTQ Specification | Day 42 | Eval Lead | G1 |
| D09 | Technical Feasibility Report | Day 60 | Tech Lead | G3 |
| D10 | Interop Fidelity Matrix | Day 60 | Tech Lead | G3 |
| D11 | Performance Report | Day 60 | Tech Lead | G3 |
| D12 | Unit Cost Model | Day 60 | Commercial Lead | G3 |
| D13 | Pricing/Pilot Report | Day 68 | Commercial Lead | G3/G5 |
| D14 | PRD v1 | Day 85 | Product Lead | G4 |
| D15 | Roadmap & Work Orders | Day 85 | Product Lead/Tech Lead | G4 |
| D16 | G4 Protocol | Day 88 | Eval Lead | G4 |
| D17 | Gate Review Report | Day 90 | Product Lead | G4 |

## 6. 关键路径

```text
招募/同意 → 5 人 VOC → G0
  → 25 人 VOC + 产品定义 + GE 原型 → G1/G2
    → Gold/长素材/宿主/成本 → G3
      → PRD/路线图/工单 → G4 准备
```

**最长路径：** 用户招募 → 访谈 → 编码 → 原型 → 同素材对照 → 盲评 → G2。

**最容易延迟：** 授权素材、双人标注、真实宿主、付费试点。

**缓解：**

- 提前锁定素材与宿主；
- 标注与访谈并行；
- 原型用低清/局部素材先跑通，再做高渲；
- 试点客户提前签约，不等产品完成。

## 7. 预算科目

不在此处虚构金额。预算至少覆盖：

- 参与者激励；
- 竞品软件许可/硬件；
- 授权素材/拍摄；
- 标注与盲评；
- 云/GPU/存储；
- 外部法律/许可审查；
- 差旅/场地（如需要）；
- 应急 10–15%。

## 8. 风险与缓解

| 风险 | 可能性 | 影响 | 缓解 |
|---|---|---|---|
| 招募不到合格用户 | 中 | 高 | 提前 2 周启动，扩大渠道，设置备选名单 |
| 用户只看演示不展示真实项目 | 中 | 高 | 筛选时要求素材与工程，访谈前预审 |
| 原型质量不足 | 高 | 中 | 先做局部/低清，不承诺全自动 |
| 双人标注延迟 | 高 | 高 | 并行标注、明确裁决人、先小样本 |
| 宿主不可用 | 中 | 高 | 提前安装指定版本，准备只读回退 |
| 付费试点为 0 | 中 | 高 | 先访谈预算与决策人，调整包装/价格 |
| 研究被功能开发挤占 | 高 | 高 | Gate Owner 有权冻结未追溯工单 |
| 证据质量不足 | 中 | 高 | 每周证据评审，Research Ops 抽查 |

## 9. 哪些研发继续，哪些暂停

### 继续

- 现有基础设施维护；
- S0/S1 缺陷修复；
- 已验证的高优先级任务；
- 与 GE-01/02/03 直接相关的原型；
- 评测、标注、宿主、性能实验；
- 文档与证据整理。

### 暂停/冻结

- 未追溯到 NEED/GE/CTQ 的新功能；
- 新格式/新平台扩张；
- 未验证的自动化承诺；
- 以“竞品有”为理由的功能复制；
- 没有停止规则的模型/算法堆叠。

## 10. 前 10 个工作日清单

| 日期 | 动作 | Owner |
|---|---|---|
| Day 1 | 指定 7 个 Gate Owner；确认预算 | Product Lead |
| Day 1 | 冻结新增功能规则 | Product Lead |
| Day 2 | 启动 25 人招募；发出筛选问卷 | Research Lead |
| Day 2 | 确定 5 款竞品与版本 | Research Lead |
| Day 3 | 锁定第一批授权素材与输出规格 | Tech Lead |
| Day 3 | 建立 VOC 目录与匿名 ID 规则 | Research Ops |
| Day 4 | 完成前 2 名用户访谈 | Research Lead |
| Day 5 | 证据评审：检查 E2 质量 | Research Lead |
| Day 6–8 | 完成前 5 名访谈；开始编码 | Research Lead |
| Day 9 | 竞品实验室试跑 1 款 | Research Lead |
| Day 10 | G0 预检查；更新 repository | Product Lead |

## 11. 90 天成功标准

- G0 通过；
- G1 通过；
- 至少一个 GE 通过 G2；
- G3 有明确结论（通过或带缺口通过）；
- 形成主攻场景、产品组合、PRD、路线图、工单；
- 至少一个商业假设被真实数据支持或推翻；
- 所有结论可追溯到证据记录；
- 明确停止/延后/继续清单。

**如果 G0/G1/G2 未通过，不算项目失败；把“继续投入”当作默认答案才是失败。**
