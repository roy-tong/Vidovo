# Vidovo IPD 研究运营手册

日期：2026-12-12  
适用范围：所有 IPD 研究资产、证据、决策、Gate 与变更  
机器可读仓库：`docs/ipd/repository.json`

## 1. 目的

IPD 对 Vidovo 的意义不是增加一套审批流程，而是建立持续的产品决策能力：

```text
市场与用户循环：市场变化 → 用户行为 → 需求发现 → 机会判断 → 产品决策
技术与产品循环：产品定义 → Golden Experience → 技术实现 → 质量评测 → 产品迭代
商业与投资循环：产品交付 → 用户验收 → 真实使用 → 付费转化 → 资源重新分配
```

研究运营负责让这三个循环留下可复核的记录，而不是让决策停留在会议纪要和个人记忆里。

## 2. 仓库结构

`docs/ipd/repository.json` 是机器可读的唯一事实源，包含：

| 集合 | 作用 | 关键字段 |
|---|---|---|
| `evidence` | 证据记录 | `evidence_id`、`domain`、`level`、`kind`、`claim`、`source_ref`、`participants`、`scope` |
| `opportunities` | 市场机会 | `opportunity_id`、`market_track`、`status`、`need_ids` |
| `needs` | 用户需求/JTBD | `need_id`、`segments`、`scenario_ids`、`capability_ids`、`status` |
| `scenarios` | 12 个研究场景 | `scenario_id`、`user_task`、`ctq_refs` |
| `capabilities` | 技术/产品能力 | `capability_id`、`layer`、`work_order_ids` |
| `work_orders` | 研发工单 | `work_order_id`、`gate_id`、`status`、`test_refs`、`evidence_ids` |
| `gates` | Gate 定义 | `requirements`、`entry_gate_ids`、`deliverable_refs` |
| `decisions` | 决议 | `gate_id`、`decision`、`evidence_ids`、`decided_on` |
| `experiments` | 预注册实验 | `hypothesis`、`success_criterion`、`stop_criterion`、`status` |

### 2.1 文档与仓库的关系

- 文档负责解释方法、背景与结论边界；
- 仓库负责记录结构化证据、关系、状态与 Gate；
- 文档中的数字和结论必须能追溯到仓库中的证据 ID；
- 仓库中的 `HYPOTHESIS` 不能因为文档写得漂亮而变成 `VALIDATED`。

## 3. ID 规范

| 前缀 | 对象 | 示例 |
|---|---|---|
| `EV-` | 证据 | `EV-TEC-002` |
| `OPP-` | 机会 | `OPP-01` |
| `NEED-` | 需求 | `NEED-04` |
| `SCN-` / `S` | 场景 | `S04` |
| `CAP-` | 能力 | `CAP-DIRECT` |
| 现有工单 ID | 研发工单 | `DISC-003`、`NLE-001` |
| `G` | Gate | `G0` |
| `DEC-` | 决策 | `DEC-2026-001` |
| `EXP-` | 实验 | `EXP-GE01` |

规则：

- 同一集合内 ID 唯一；
- 不重用已删除/废弃 ID；
- 工单 ID 沿用现有路线图，避免两套编号；
- 参与者使用匿名 ID（`anon-001`），不记录姓名、邮箱、电话、地址、雇主。

## 4. 证据包

每个证据记录至少包含：

1. `evidence_id`；
2. `domain` 与 `level`；
3. `kind`（访谈、观察、可用性测试、基准、宿主测试、付款等）；
4. `claim`：这条证据支持什么主张；
5. `source_ref`：原始记录路径、URL 或回执；
6. `captured_on`：日期；
7. `participants` 与匿名 `participant_ids`；
8. `scope`：样本、场景、设备、版本、限制；
9. `verification`：自报/观察/测量/审计；
10. `notes`：反例、异常、偏差。

### 4.1 证据包目录建议

```text
artifacts/ipd/
  user-research/
    anon-001/
      consent-record.pdf
      interview-notes.md
      artifacts/
  competitor-lab/
    insta360-studio/
      run-001/
  benchmarks/
    gold-001/
  host-validation/
  pilots/
```

原始媒体、个人信息、密钥、未授权素材不得进入仓库；仓库只保存引用、哈希与匿名摘要。

## 5. 追溯链

每一张研发工单都必须能回答：

```text
市场机会 OPP
  → 用户需求 NEED
    → 场景 S
      → 能力 CAP
        → 工单 WO
          → 测试/验收
            → 证据 EV
              → Gate 决议 DEC
```

### 5.1 当前追溯规则

- 每个机会至少关联一个需求；
- 每个需求至少关联一个场景、一个机会、一个能力；
- 每个能力至少关联一个工单、一个场景；
- 每个 DONE 工单必须有测试引用或证据；
- `VALIDATED` 需求必须有 USER E2+；
- `VALIDATED` 机会必须有 USER E2+ 与 MARKET E2+；
- `GO` 决议必须有满足 Gate 要求的证据与显式 `evidence_ids`；
- 下游 Gate 不能在上游未通过时 `PASSED`。

### 5.2 CLI

```bash
.venv/bin/vidovo ipd status   --repo docs/ipd/repository.json
.venv/bin/vidovo ipd validate --repo docs/ipd/repository.json
.venv/bin/vidovo ipd trace    --repo docs/ipd/repository.json
.venv/bin/vidovo ipd gate G0  --repo docs/ipd/repository.json
.venv/bin/vidovo ipd model market-model.json
```

`validate` 失败时退出码为 1；`trace` 有错误时退出码为 1；`gate` 的退出码见 [06-stage-gate.md](06-stage-gate.md#6-机器可读-gate)。

## 6. 决策记录

每个 Gate 决议必须写 `DecisionRecord`：

```json
{
  "decision_id": "DEC-2026-001",
  "gate_id": "G0",
  "decision": "HOLD",
  "rationale": "Only three user interviews completed; two more required.",
  "evidence_ids": ["EV-USR-001", "EV-USR-002", "EV-USR-003"],
  "decided_on": "2026-12-20",
  "owner_role": "Product Lead",
  "conditions": ["Complete 5 interviews by 2026-12-24"]
}
```

规则：

- `GO` 必须有 `evidence_ids`；
- `HOLD` 必须写缺口、Owner、截止日；
- `STOP` 必须写停止范围与资产保留方式；
- `PIVOT` 必须写新方向、影响范围与新 Gate 计划；
- 同一 Gate 多次决议保留历史，最新一条生效；
- 不用会议纪要替代 DecisionRecord。

模板见 [templates/decision-record.md](templates/decision-record.md)。

## 7. 变更记录

以下变更必须写 Change Memo：

- Gate 要求/阈值；
- 目标用户/场景；
- 产品范围/非范围；
- 实验主指标/停止规则；
- 商业模式/定价；
- 关键依赖/供应商；
- 数据/隐私/授权范围。

Change Memo 至少包含：

1. 变更内容；
2. 触发原因/新证据；
3. 影响的需求、工单、Gate；
4. 是否影响已通过结论；
5. 谁批准、何时生效；
6. 回滚方式。

## 8. 研究质量门禁

每份证据进入仓库前，Research Ops 抽查：

- [ ] 是否有原始记录/回执？
- [ ] 是否记录了日期、样本、范围、限制？
- [ ] 是否混淆了用户证据与工程证据？
- [ ] 是否把 E2 写成 E4/E5？
- [ ] 是否有反例/负向结果？
- [ ] 是否包含个人信息/未授权素材？
- [ ] 是否能被独立复核？

抽查比例：

- 关键 Gate 证据：100%；
- 普通访谈：≥20%；
- 竞品实验室：100% 的失败样本；
- 付费/合同：100% 原件核对。

## 9. 节奏

| 频率 | 活动 | 负责人 | 输出 |
|---|---|---|---|
| 每周 | 证据评审 | Research Lead | 新增/修正证据 |
| 每周 | 决策/变更 | Product Lead | Decision/Change Log |
| 每两周 | 用户测试复盘 | Research Lead | 问题清单、修复项 |
| 每月 | 组合评审 | Product Lead | 资源/停止清单 |
| 每 Gate | 四维评审 | Gate Owners | Gate Report |

## 10. 隐私与数据治理

- 原始素材默认本地处理，不上传；
- 云调用需要任务级授权、范围、保留期、撤销方式；
- 访谈同意书与研究数据分开保存；
- 匿名 ID 不能反向映射到个人信息；
- 源文件哈希也可能可链接，不授权公开；
- 未授权素材、敏感内容、他人作品不得进入研究；
- `DATA-001` 未释放前，不把用户素材用于训练或偏好学习；
- 删除请求必须覆盖原始记录、备份与派生数据。

## 11. 版本与审计

- `repository.json` 的 `updated_on` 每次修改更新；
- 证据只追加，不覆盖；修正用新记录 + `notes` 说明；
- 删除用状态/废弃标记，不物理删除历史；
- Gate 决议保留历史；
- 文档与仓库不一致时，以仓库的结构化证据为准，并修文档；
- 发布/对外材料必须引用具体证据 ID 与边界。

## 12. 这套系统不做什么

- 不自动生成用户证据；
- 不自动判断审美；
- 不替代真实宿主测试；
- 不替代法律/许可审查；
- 不把文档完成当成 Gate 通过；
- 不把模型输出当成事实；
- 不保证商业成功。

它只做一件事：**让“我们为什么继续投入”这个问题，有一个可检查的答案。**
