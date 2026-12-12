# Gate 评审模板

版本：1.0  
适用：G0–G5  
原则：证据先行、四维评审、决议可追溯、没有证据不能 GO

## 1. 会议信息

```yaml
gate_id: G0
gate_name: Opportunity Gate
date: 2026-12-21
chair: Product Lead
quorum:
  business: Commercial Lead
  user: Research Lead
  engineering: Tech Lead
  quality: Eval Lead
attendees: []
absent: []
```

## 2. 输入检查

评审前必须完成：

- [ ] `vidovo ipd validate` 通过；
- [ ] `vidovo ipd trace` 无错误；
- [ ] 证据记录有原始来源、日期、范围、参与者；
- [ ] 实验预注册与结果一致；
- [ ] 反例/负向结果已列出；
- [ ] 交付物可访问；
- [ ] 决议草案与证据 ID 对应；
- [ ] 利益冲突已披露。

## 3. 议程（90 分钟）

| 时间 | 内容 | 负责人 |
|---:|---|---|
| 5 min | 目标与规则 | Chair |
| 10 min | 证据摘要 | Research Lead |
| 15 min | 用户维度 | Research Lead |
| 10 min | 商业维度 | Commercial Lead |
| 10 min | 工程维度 | Tech Lead |
| 10 min | 质量维度 | Eval Lead |
| 15 min | 风险、反例、未解决问题 | All |
| 10 min | 决议与条件 | Chair |
| 5 min | 记录与下一步 | PMO |

## 4. 四维评审

每个维度独立给结论：`PASS` / `PASS_WITH_GAPS` / `FAIL` / `NOT_RUN`。

| 维度 | 关键问题 | 结论 | 证据 ID | 缺口/风险 |
|---|---|---|---|---|
| Business | 市场是否值得投入？ | | | |
| User | 用户是否认可？ | | | |
| Engineering | 技术是否可行？ | | | |
| Quality | 结果是否达标？ | | | |

### 4.1 一票否决

任一维度可投 `HOLD`/`STOP`，但必须写：

- 具体证据/缺口；
- 影响的 Gate 要求；
- 可修复路径；
- 复审时间。

## 5. 证据核对

| 要求 ID | 要求 | 证据 ID | 状态 | 备注 |
|---|---|---|---|---|
| G0-MARKET-DESK | MARKET E1 | | | |
| G0-USER-PROBLEM | USER E2 ×5 | | | |

## 6. 决议

```yaml
decision: GO/HOLD/STOP/PIVOT
rationale: 
conditions:
  - 
owner: 
due: 
review_date: 
```

### 6.1 决议规则

| 决议 | 条件 |
|---|---|
| GO | 所有必需证据满足；上游 Gate PASSED；四维无否决；证据 ID 明确 |
| HOLD | 证据不足/需补充；缺口、Owner、截止日明确 |
| STOP | 不值得继续；停止范围、资产保留、原因明确 |
| PIVOT | 方向调整；新 Thesis、范围、Gate 计划明确 |

`GO` 如果没有满足证据，系统会判 `INVALID`，不能写入仓库为通过。

## 7. 条件与风险

| 条件 | Owner | 截止日 | 验证方式 |
|---|---|---|---|
| | | | |

| 风险 | 影响 | 缓解 | 触发停止条件 |
|---|---|---|---|
| | | | |

## 8. 反例与未解决问题

- 哪些证据与结论相反？
- 哪些用户/场景没有覆盖？
- 哪些失败样本未解释？
- 哪些数字是假设而非测量？
- 哪些结论不能对外？

## 9. 决议后的动作

- [ ] 写入 `repository.json` 的 `decisions`；
- [ ] 更新 Gate 状态；
- [ ] 更新路线图/工单；
- [ ] 通知相关团队；
- [ ] 记录 Change Memo（如范围/门槛变化）；
- [ ] 安排下一次评审。

## 10. 签署

| 角色 | 姓名/角色 | 结论 | 日期 |
|---|---|---|---|
| Product Lead | | | |
| Research Lead | | | |
| Tech Lead | | | |
| Eval Lead | | | |
| Commercial Lead | | | |
| Release Lead | | | |

签署表示“我审阅了证据并同意决议”，不表示“我保证商业成功”。

## 11. 对外表述

评审后对外只能使用与证据等级一致的表述：

- `PASS`：可写“达到当前 Gate 的内部证据标准”；
- `PASS_WITH_GAPS`：必须写缺口；
- `NOT_RUN`/`BLOCKED`：不能写“已验证”；
- 用户证据不足：不能写“用户认可”；
- 付费证据不足：不能写“商业验证”；
- 宿主未验证：不能写“支持 Premiere/Resolve”。
