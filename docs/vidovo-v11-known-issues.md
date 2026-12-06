# Vidovo V1.1 基线已知问题

基线任务：`job_55949162d9534131`。

- 多视角颜色检测重复使用 ERP，几何映射与关联结果不可作为空间语义事实。
- 执行器按品牌硬编码颜色目标并自动选择候选，不构成通用 Discovery。
- 坐标规范旧文件存在 `y=down`，与投影及冻结合同的 `+Y=up` 冲突。
- 真实视频 Proof Bundle 的 visual_parity 和宿主验证仍为 UNCHECKED。
- 长素材、小时级性能、GPU 加速和生产硬件矩阵未验证。
- VLM、主体语义、动作识别和人工高光召回未验证。
- Premiere / Resolve / Final Cut 真实宿主 G4 未验证。
- 全局 Codex 自然语言验收、真实用户测试和商业发布未完成。
- FFmpeg 与 INSV Studio 的分发许可仍需独立审计。
