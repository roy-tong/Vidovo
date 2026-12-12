# Vidovo IPD 研究与产品战略体系

状态：**研究基线已建立，G0–G5 全部 `BLOCKED`**  
基线日期：2026-12-12  
适用对象：产品、研究、设计、技术、评测、商业与发布负责人

## 1. 这套文档解决什么问题

Vidovo 已经证明了一条工程链路：空间素材接入、Spatial Graph、镜头规划、确定性渲染、MP4 与 UEP/NLE 工程交付。工程证据并不等于产品证据。当前仓库中真实用户参与者为 **0**，没有用户问题证据、方案接受证据、付费证据或真实宿主验收。

因此，这套 IPD 体系不把“继续增加功能”当作默认答案，而是先回答四个问题：

1. 空间视频生产链中，哪些变化创造了新的用户价值？
2. 哪类用户有最高频、最强烈、最愿意付费的问题？
3. Vidovo 应该把研发资源放在 AI 摄影、工程互操作、基础剪辑还是 Agent 分发？
4. 什么证据足以支持继续投入、收缩范围、转向或停止？

## 2. 当前基线

| 项目 | 当前状态 |
|---|---|
| 用户研究 | 0 名参与者；USER-001/002 未执行 |
| 市场研究 | 仅有公开资料桌面基线，未完成一手竞品实验室 |
| 产品原型 | GE-01/02/03 仅定义，未完成同素材用户对照 |
| 技术证据 | 18 个 DONE 工单、7 条证据记录；短片与文件级回读有实测 |
| 质量证据 | 合成夹具与真实短片技术 QA；无真人盲评 MOS |
| 商业证据 | 只有模型模板；无报价、账单、付费或合同 |
| 宿主证据 | Premiere/Resolve 真实宿主 `UNCHECKED` |
| Gate | G0–G5 全部 `BLOCKED`，下一个阻塞点是 G0 的 5 人问题证据 |

机器可读状态：

```bash
.venv/bin/vidovo ipd status   --repo docs/ipd/repository.json
.venv/bin/vidovo ipd validate --repo docs/ipd/repository.json
.venv/bin/vidovo ipd trace    --repo docs/ipd/repository.json
.venv/bin/vidovo ipd gate G0  --repo docs/ipd/repository.json
```

`status` 返回证据计数、Gate 状态和下一个阻塞 Gate；`validate` 检查引用、证据等级和决策一致性；`trace` 检查“机会 → 需求 → 能力 → 工单 → 证据”的追溯链；`gate` 在证据不足时拒绝把 Gate 判为通过。

## 3. 文档地图

| 文档 | 回答的问题 | 主要读者 | 对应 Gate |
|---|---|---|---|
| [00-executive-brief.md](00-executive-brief.md) | 一页纸：Vidovo 应该成为什么产品？ | 管理层、投资决策者 | G0–G1 |
| [01-market-opportunity.md](01-market-opportunity.md) | 产业发生了什么变化，机会在哪里？ | 产品战略、商业 | G0 |
| [02-user-needs.md](02-user-needs.md) | 谁有什么问题，证据如何取得？ | 研究、产品、设计 | G0–G2 |
| [03-product-definition.md](03-product-definition.md) | 产品定义、Golden Experience 与 CTQ | 产品、设计、技术 | G1–G2 |
| [04-technical-feasibility.md](04-technical-feasibility.md) | 技术是否可行，边界与实验是什么？ | 技术、评测 | G3 |
| [05-business-case.md](05-business-case.md) | 谁付费，单位经济性如何？ | 商业、财务、管理层 | G3–G5 |
| [06-stage-gate.md](06-stage-gate.md) | 什么证据才能通过 Gate？ | 全体 Gate 评审人 | G0–G5 |
| [07-evaluation.md](07-evaluation.md) | 如何从算法指标走到用户价值？ | 评测、算法、QA | G2–G5 |
| [08-90-day-plan.md](08-90-day-plan.md) | 未来 90 天谁在什么时间交付什么？ | 全体执行团队 | G0–G3 |
| [09-research-operations.md](09-research-operations.md) | 研究资产、追溯、决策与变更如何管理？ | 研究运营、PMO | 全阶段 |
| [10-research-questions.md](10-research-questions.md) | R01–R10 如何回答，何时改变决策？ | 研究负责人、管理层 | G0–G5 |

模板：

| 模板 | 用途 |
|---|---|
| [templates/voc-interview-guide.md](templates/voc-interview-guide.md) | 75 分钟用户访谈提纲、追问与证据记录 |
| [templates/competitor-teardown.md](templates/competitor-teardown.md) | 同素材、同任务的竞品拆解协议 |
| [templates/experiment-preregistration.md](templates/experiment-preregistration.md) | 实验预注册、主指标、停止规则 |
| [templates/gate-review.md](templates/gate-review.md) | 四维 Gate 评审议程与决议 |
| [templates/decision-record.md](templates/decision-record.md) | 决策记录与变更说明 |
| [templates/evidence-record.md](templates/evidence-record.md) | 证据记录字段与等级判定 |
| [templates/golden-experience-spec.md](templates/golden-experience-spec.md) | GE-01/02/03 的可执行规格 |

## 4. 证据等级：同一个六级，不同领域的锚点

`E1–E6` 表示“在该领域内支持某个主张的证据强度”，不表示跨领域可比较。一个 TECHNICAL E2 不能替代 USER E2。

| 等级 | USER | MARKET | TECHNICAL | QUALITY | BUSINESS |
|---|---|---|---|---|---|
| E1 | 用户拥有设备/处于场景 | 公开资料桌面信号 | 单元/合同测试 | 合成夹具计算 | 模型或假设 |
| E2 | 用户描述真实问题 | 一手访谈/观察 | 受控基准 | 真实样本专家复核 | 真实成本输入 |
| E3 | 用户已用手工/外包/脚本解决并付出成本 | 观察到真实支出 | 独立复现 | 双人标注一致 | 试点经济性 |
| E4 | 用户使用原型完成真实任务并接受 | 试点/试用 | 目标环境验证 | 盲评 MOS | 付费试点 |
| E5 | 用户愿意付费/签试点 | 预付款/LOI | 真实宿主/外部验收 | 外部验收 | 真实付款 |
| E6 | 真实付费、复购、持续使用 | 持续收入 | 生产运行 | 现场质量 | 复购/续费 |

完整字段与判定规则见 [templates/evidence-record.md](templates/evidence-record.md) 和 [09-research-operations.md](09-research-operations.md)。

## 5. 五个不可违反的规则

1. **不能把 E2 当成 E4。** 用户说“这个问题很痛”不等于用户接受 Vidovo 的输出。
2. **不能把 E4 当成 E5。** 用户愿意试用不等于用户愿意付费。
3. **不能把工程测试当成用户证据。** 单元测试、合成夹具、短片运行和文件级回读只能支持 TECHNICAL/QUALITY 主张。
4. **不能事后修改门槛。** 每个实验在运行前写入成功标准、停止规则和分析方法。
5. **不能把 Gate 当审批形式。** Gate 只接受证据记录；`GO` 决议如果没有证据，系统会判为 `INVALID`。

## 6. 建议的起点

第一周只做三件事：

1. 指定 Gate Owner：Product Lead、Research Lead、Tech Lead、Design Lead、Eval Lead、Commercial Lead、Release Lead。
2. 启动 25 人 VOC 招募，先完成 5 名记录型/创作者用户，满足 G0 的最低问题证据。
3. 冻结竞品实验室的 5 款软件、同一批授权素材和同一任务，避免“只看宣传页”。

不要在第一周启动新的产品功能开发。现有基础设施维护、关键缺陷修复和已预注册的高优先级任务可以继续；新增功能必须进入需求追溯和 Gate 管理。

## 7. 边界

- 这套文档是研究计划与决策系统，不是市场结论、用户结论或商业结论。
- `repository.json` 中的 `HYPOTHESIS` 不等于已验证需求。
- `BLOCKED` 不是失败，而是“缺少可接受的证据”。
- 任何 Gate 通过都必须附带可复核的原始记录；本仓库不会因为文档写完而自动通过 Gate。
