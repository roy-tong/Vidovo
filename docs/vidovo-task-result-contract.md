# Vidovo `ovo.task-result/1` 投影契约

日期：2026-12-09  
状态：v1.6.0 引入，v1.7.0 维持工程候选  
正本：`ovo-lab/contracts/task-result.schema.json`（家族契约）  
本地镜像：`360-agent/specs/task-result.schema.json`（仓库内测试校验用，不随 wheel 发布；运行时契约以家族正本为准）

## 1. 作用

`JobManifest.task_result()` 把一个已有 Vidovo Job 的**当前状态**投影为家族可读的 `ovo.task-result/1` 文档。它只读、不启动任务、不改变任务状态，也不把“产物已生成”解释为“业务已验收”。

对外入口：

```bash
vidovo job <job_id> --task-result
```

MCP：

```python
get_job(job_id, task_result=True)
```

## 2. 字段

| 字段 | 语义 |
|---|---|
| `schema` | 固定 `ovo.task-result/1` |
| `task_id` | Vidovo Job ID |
| `product` | 固定 `vidovo` |
| `status` | 六个业务态之一，见第 3 节 |
| `completed` | 已标记 `AVAILABLE` 且有 URI 的工件说明；不是任务全部完成，也不逐个检查文件是否仍存在 |
| `observations` | 当前步骤、交付或阻塞的人类可读说明 |
| `evidence_refs` | 可用工件的 URI 与 receipt 引用，去重保序 |
| `missing_conditions` | 阻塞项，含 `code`、`detail`、可选 `scope`、`blocking` |
| `next_actions` | 下一步动作，含 `kind`、`description`、`requires_user` |
| `user_decision_required` | 任务本身是否停在需要用户决策的状态 |
| `resume_ref` | 重新读取该任务状态的命令 |
| `human_effort_minutes` | 可选；Vidovo 1.6.0–1.7.0 不生成 |

## 3. 状态语义

| 状态 | Vidovo 何时产生 | 含义 |
|---|---|---|
| `running` | `QUEUED` / `RUNNING` | 任务尚未结束 |
| `waiting_external` | `DELIVERED` 但没有可用工件或 receipt；`BLOCKED` | 需要外部输入/环境，当前没有可交付结果 |
| `needs_decision` | Vidovo 1.6.0–1.7.0 不产生 | 预留给宿主任务账本的人工审查/验收 |
| `partial_result` | `DELIVERED` 有工件或 receipt；`PARTIAL` 有工件或 receipt | **产物已生成，业务验收/采用未记录** |
| `completed` | Vidovo 1.6.0–1.7.0 不产生 | 需要具名用户或宿主账本验收后才能使用 |
| `unable_to_complete` | `INTERRUPTED` / `PARTIAL` 无工件 / `FAILED` / `CANCELLED` | 当前无法完成；错误或中断原因在 `observations` / `missing_conditions` |

### `partial_result` 的精确含义

`partial_result` **不表示产物缺一半**。它表示：

- 已有的 `completed` / `evidence_refs` 可以被读取；
- 交付物没有被具名用户或宿主业务账本验收；
- `missing_conditions` 里会出现 `business_acceptance_pending`；
- 因此不能把该状态写成 `completed`、PMF、采用或商业成功。

如果产物确实不完整，应使用 `unable_to_complete`（例如 `PARTIAL` 且没有可用工件），而不是 `partial_result`。

### `user_decision_required` 与 `requires_user`

这两个字段不是同义词：

- `user_decision_required=true` 只用于任务停在 `needs_decision`：需要人工补充输入、审查或验收，任务本身不能继续。
- `next_actions[*].requires_user=true` 只表示“下一步动作需要人来做”，任务可能已经交付，也可能只是建议。
- Vidovo 1.6.0–1.7.0 不拥有业务验收账本，因此不产生 `needs_decision`，`user_decision_required` 保持 `false`。如果宿主需要验收决策，应使用 OVO 任务账本，而不是把 Vidovo 的投影改写成已验收。

## 4. Job 状态映射

| JobManifest.status | 有可用工件/receipt | task-result.status |
|---|---|---|
| `QUEUED` / `RUNNING` | 任意 | `running` |
| `DELIVERED` | 是 | `partial_result` |
| `DELIVERED` | 否 | `waiting_external` |
| `PARTIAL` | 是 | `partial_result` |
| `PARTIAL` | 否 | `unable_to_complete` |
| `BLOCKED` | 任意 | `waiting_external` |
| `INTERRUPTED` | 任意 | `unable_to_complete`，下一步为 `--recover --action auto` |
| `FAILED` / `CANCELLED` | 任意 | `unable_to_complete` |

## 5. 边界

- 投影不改变 Job 状态，不触发后台执行，不删除或移动工件。
- 投影不是 NLE 宿主验收、Editorial QA、用户采用或商业验收。
- `evidence_refs` 只证明引用存在，不证明内容质量。
- `missing_conditions` 缺失不等于通过；未知项应显式写为阻塞或 UNCHECKED。
- 该契约不替代 `agent360.job-manifest/1`，后者仍是 Job 的完整持久化模型。
