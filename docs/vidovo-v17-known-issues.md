# Vidovo v1.7.0 已知问题与边界

日期：2026-12-09  
状态：工程候选；以下问题覆盖 v1.6.0–v1.7.0，不阻塞本地主链路，但会影响发布声明或后续版本设计。

## 1. 手工 Shot Plan 修改与预算 clamp

- `review_shot_plans` 允许修改画幅、动作、叙事意图和 Handle。
- 渲染阶段仍会按全局目标时长做 `TARGET_BUDGET_EXHAUSTED` clamp。
- 手工选择/修改后的候选排序不保证与默认 Edit 的 intent-aware 初始排序完全一致。
- 当前处理：保留 `review_budget_receipt` 并如实报告 excluded 候选；不把手工方案自动宣传为最优排序。

## 2. 进程中断的恢复边界

- `RUNNING` Job 的 `runner.json` 记录 owner PID；进程消失后，下一次 `JobService` 启动会把 Job 标记为 `INTERRUPTED`。
- `--recovery` 只读；`--recover` 可 resume、repair-ready、blocked 或 wait。
- 已用真实子进程 `kill -9` 和合成渲染进程验证 dead-owner 识别、`INTERRUPTED` 标记与 resume 保留 partial 输出；完整 UEP/长素材编码中途 kill -9 再跨主机恢复仍是外部演练。
- `resume` 会从头重跑任务，不是字节级断点续渲；`repair` 只标记工程可修复，实际修复仍需 `repair-shots`。

## 3. `ovo.task-result/1` 的状态边界

- Vidovo 1.6.0–1.7.0 只产生 `running`、`waiting_external`、`partial_result`、`unable_to_complete`。
- 不产生 `needs_decision` 和 `completed`：Vidovo 不拥有业务验收账本。
- `DELIVERED` 有工件时是 `partial_result`，表示业务验收/采用未记录，不是产物不完整。
- `user_decision_required` 固定为 `false`；`next_actions[*].requires_user=true` 只表示下一步动作需要人，不表示任务停在决策态。
- 如果宿主需要验收决策，应使用 OVO 任务账本，而不是改写 Vidovo 投影。

## 4. 镜头偏好画像

- 画像只来自已交付、已审核 Edit job 中人工选中且 `HUMAN_VERIFIED` 的镜头动作。
- 它是本地具名偏好记录，不是训练数据、审美判决、身份或商业授权。
- 少于两个 job、没有稳定动作、画像损坏时返回错误，不生成空画像。
- 画像不自动过期；`camera-profile NAME --delete` 是显式删除入口。
- `DATA-001` 仍是 `NOT_RELEASED`；画像不得用于训练、跨用户推荐或云端同步。

## 5. 外部 Gate 不变

以下事项仍是外部 Gate，v1.6.0–v1.7.0 的本地功能不改变其状态：

- EVAL-001/002/003：双人 Gold Set、真实 VLM A–E、真人 MOS/盲评。
- ACTIVE-001 剩余项 / COST-001：直接 provider abstain、真实 Gold、货币成本。
- PERF-001/002：10 分钟/1 小时连续素材、冷/热、取消/恢复。
- GPU-001：GPU 与原厂 Studio 对照。
- NLE-001：Premiere/Resolve 真实宿主矩阵。
- REL-001/002：分发模式、法务、安装升级/回滚。
- DISC-003 / USER-001/002：5 名专业创作者、预注册门槛、商业决策。
- DATA-001：用户单独授权与删除/撤回政策。

## 6. 文档边界

- `docs/vidovo-roadmap-and-backlog.md` 的 1.2–1.5 工单状态保留历史；v1.6.0–v1.7.0 补记在 §15。
- `docs/vidovo-progress-review.md` 的 1.5.2 及更早结论保留历史；v1.6.0–v1.7.0 补记在 §10。
- 旧回执中的测试数量、AGENT-001 Blocked 状态和 1.5.0 工单计数不追溯改写；以最新回执和 §15 为准。
