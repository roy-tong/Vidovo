# Vidovo Benchmark 标注规范

## 数据分层

- `SYNTHETIC_FIXTURE`：只用于数学、投影、边界和确定性算法测试。
- `REAL_WORLD_GOLD`：用于真实场景识别、轨迹、镜头质量和用户偏好评测，不得由合成数据替代。

## 标注对象

- Asset：品牌、格式、分辨率、时长和原始哈希。
- Object：素材内主体 ID、类别、球面方向、可见性；不是现实人物身份。
- Track：时间轨迹、跨视角关联、遮挡和重新出现；记录不确定性。
- Event：事件类型、开始/结束时间和 reviewer；候选信号不等于语义事件。
- View：可见性、遮挡、畸变、主体完整率和等效像素误差。
- Shot：可接受视角、Static/Follow/Reveal 意图和 MOS 1–5；实评在 V1.4 进行。

## 双人复核

两名 reviewer 先独立标注，再记录分歧和解决结果。事件起止差异、身份关联和 MOS 分歧不得静默覆盖。未达成一致的项目保留 CONFLICTED 或 UNREVIEWED。

## 评价纪律

Candidate Recall 以人工事件区间为分母；Selected Precision 以系统精选镜头为分母。未被用户选择的候选不自动视为负样本。数学误差、真实检测误差、空间关联、镜头 MOS 和用户偏好分别报告。
