# 先冻结素材和任务，再比较版本

Pilot 规划为七个场景各八条、至少 150 个标注事件。扩展集规划为七个场景各二十条。优先选用 3–10 分钟、权利明确的原始拍摄素材，覆盖快速动作、遮挡、多主体、接缝、极区、低光、缺音频、IMU 异常、画质不足和长期无显著事件。

每条记录绑定拍摄会话、素材 SHA-256、时长、音频、任务、输出比例和目标时长。同一拍摄会话和素材不得跨训练、验证、测试划分。同一素材可在一个划分内测试不同任务。每个金标用例至少有两位独立标注者、裁定记录和素材权限出处。可同时提交多个参考区间和参考视角。

| 比较对象 | 保留证据 |
| --- | --- |
| 专业手工剪辑 | 编辑任务、使用工具、成片和人工复核 |
| Insta360 Studio | 软件版本、输出设置、成片 |
| DJI 原生工具 | 设备与软件版本、输出设置、成片 |
| Vidovo | 软件版本、候选池、入选事件、镜头方案、质量回执、成片 |

```bash
vidovo editorial-schema benchmark > benchmark.schema.json
vidovo benchmark-run JOB_ID --version-label local-build > vidovo-run.json
vidovo benchmark-review frozen-run.json > report.json
vidovo benchmark-review next-run.json --previous-report report.json > comparison.json
vidovo benchmark-review frozen-run.json --require-pass
```

将单素材任务导出的运行记录填入清单的 `cases[].runs`。导出使用已渲染、帧对齐的源区间。正式可见率、MOS 和技术缺陷由独立评测补录。对照盲评保留胜、负、平以及评审证据。版本比较要求同一数据集与相同冻结条件，读数缺失时保留空值。报告可保存为 JSON，并列出素材和任务、候选命中、逐镜头结果、成片 MOS、缺陷、对照和发布状态。

当前代码提供清单、校验和报告入口。56 条及 140 条真实数据、专业和竞品基线、独立盲评尚待收集。合成用例用于验证计算，真实短片用于验证工程链路。发布门槛只读取已冻结的测试划分与完整的独立证据。
