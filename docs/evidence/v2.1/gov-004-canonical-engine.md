# GOV-004：规划引擎归一决策

日期：2026-12-13  
状态：PLANNED 决策记录，需在 V1.13 由负责人确认。

## 现状

- `agent360/highlight/` 已实现六层高光引擎：events、evaluation、viewpoints、directing、editing、critic，并输出 `org.ovolab.vidovo.panoramic-highlight/1`。
- `agent360/spatial/planning.py`、`planning_candidates.py`、`director.py` 仍负责 `vidovo edit` 的 ShotPlan v2、候选池、序列编排和当前渲染路径。
- 两者都能输出事件、镜头和评分。如果同时作为权威输出，会出现两套 shot_id、两套质量和两套 review 状态。

## 决策

1. **`highlight` 是产品级规划文档的权威源。** 它负责 Event / Highlight / ShotDesign / EditPlan / Critic 的业务语义，是 Discovery、审阅和后续导演能力的统一表达。
2. **`spatial/planning` 保留为确定性几何与 ShotPlan v2 编译层。** 它继续服务当前 `vidovo edit` 渲染路径，直到 `highlight` ShotDesign → ShotPlan v2 的转换器通过验收。
3. **同一任务只允许一个渲染来源。** V1.13–V1.14 的 `highlight_plan` artifact 是规划/审阅文档，不直接驱动渲染；渲染仍由 `shot_plans` 驱动。INT-002 完成后，才允许由选中的 highlight 驱动渲染。
4. **两份文档共享同一 Spatial Graph Revision 和 Candidate Pool。** 不允许各自重新扫描素材或生成不同的主体 ID。
5. **任何新的规划能力先进入 `highlight`，不再在 `spatial/planning` 里新增业务语义。** 几何、坐标、轨迹执行仍在 UEP/Spatial Engine。

## 后续

- INT-001：`vidovo edit` 生成 `highlight_plan` artifact。
- INT-002：选中 highlight → ShotPlan v2 / render 的转换与选择性渲染。
- INT-003：review 状态写回 job。
- INT-004：highlight 指标进入 Proof Bundle / EVAL。
