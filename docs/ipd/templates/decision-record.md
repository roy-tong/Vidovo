# 决策记录模板

版本：1.0  
用途：记录 Gate 决议、范围变化、资源调整与重大产品判断

## 1. 元数据

```yaml
decision_id: DEC-2026-001
date: 2026-12-21
gate_id: G0
decision: GO/HOLD/STOP/PIVOT
owner_role: Product Lead
participants: []
supersedes: null
```

## 2. 决策问题

用一句话写清楚要决定什么：

> 是否批准 Vidovo 进入 G1 产品定义阶段？

## 3. 背景

- 当前阶段；
- 触发决策的事件/证据；
- 不决策的后果；
- 约束（时间、预算、法律、资源）。

## 4. 证据

| 证据 ID | 内容 | 等级 | 支持/反对 | 备注 |
|---|---|---|---|---|
| | | | | |

要求：

- 不只列支持证据；
- 反例、负向结果、未解决问题必须列出；
- 区分事实、推断、假设；
- 不用“团队认为”替代证据。

## 5. 选项

| 选项 | 描述 | 优点 | 缺点 | 风险 |
|---|---|---|---|---|
| A | | | | |
| B | | | | |
| C | | | | |

至少列出一个“不行动/收缩”选项。

## 6. 决议

```yaml
decision: GO
rationale: 
```

### 6.1 条件

| 条件 | Owner | 截止日 | 验证 |
|---|---|---|---|
| | | | |

### 6.2 影响

- 产品范围：
- 技术路线：
- 资源：
- 时间线：
- 对外表述：
- 需要停止/延后的工作：

## 7. 风险与缓解

| 风险 | 可能性 | 影响 | 缓解 | 触发条件 |
|---|---|---|---|---|
| | | | | |

## 8. 变更记录（如适用）

```yaml
change_id: CHG-2026-001
change: 
reason: 
affected:
  - need_ids: []
  - work_order_ids: []
  - gate_ids: []
approved_by: 
effective_on: 
rollback: 
```

## 9. 复审

```yaml
review_date: 
review_owner: 
review_trigger: 
```

## 10. 签署

| 角色 | 结论 | 日期 |
|---|---|---|
| Product Lead | | |
| Research Lead | | |
| Tech Lead | | |
| Eval Lead | | |
| Commercial Lead | | |

## 11. 记录规则

- 决议写入 `repository.json` 的 `decisions`；
- `GO` 必须有 `evidence_ids`；
- `HOLD` 必须有缺口、Owner、截止日；
- `STOP` 必须写停止范围与资产保留；
- `PIVOT` 必须写新方向与新 Gate 计划；
- 不覆盖历史决议；新决议用新 ID；
- 不用会议纪要替代本记录。
