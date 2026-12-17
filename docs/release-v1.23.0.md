# Vidovo & UEP v1.23.0 — AI 导演规划、五级成片审校与真实生产渲染统一（2026-12-17）

## 1. AI 导演架构直接驱动三条真实生产管线

- **三维价值解耦与 11 类非互斥镜头角色**：候选镜头同时记录事件价值（`event_value`）、镜头价值（`shot_quality`）与叙事价值（`narrative_value`），并分配 11 类镜头角色（`event_shot`、`hero_shot`、`establishing_shot`、`detail_shot`、`reaction_shot`、`interaction_shot`、`action_shot`、`b_roll`、`bridge_shot`、`atmosphere_shot`、`closing_shot`），日落空镜与细节反应不再被单一高光 Top-K 淘汰。
- **三层时长解耦与动作节点识别**：`Event Span / Usable Span / Edit Span` 独立保存，自动剔除等待与准备冗余动作，同一事件可按作品结构裁出 1.5s 快切或 6s 留白。
- **创作契约、10 类镜头组与 8 类成片结构接入真实渲染**：`CreativeBrief`、`ShotGroupPlan`、五维节奏与六层声音规划（`RhythmSoundPlan`）已接入 `mixed_pipeline`、`edit_pipeline` 与 `planar_pipeline`，混合渲染不再丢失 `panini` / `stereographic` 投影、`direction_lock` 坐标系与 `hold` 静止区间关键帧。

## 2. 空间摄影性能、六层声音混音与像素级成片核验

- **全景重投影缓存加速与底部盲区保护**：`uep.reproject` 对静止 `Hold` 关键帧复用双线性采样表并改用 `float32` 索引，大幅降低 5.7K/8K 渲染耗时；`fov_optimizer` 与 `event_camera` 增加 `-42°` 俯仰保护（`nadir_guarded`），防止广角人物取景带入自拍杆盲区。
- **变速音频保留与六层混音落地**：`uep.stream_render` 在 `SpeedCurve` 变速渲染时自动串联 `atempo` 滤镜保留同期声；`audio_renderer` 在成片交付阶段执行对话保护、配乐 `-14 dB` 闪避、爆发前静默留白与响度标准化，保持音画同步。
- **渲染后像素核验与跨机位色彩对齐**：`post_render_verifier` 解码真实输出 MP4 帧，自动拦截黑帧、高光死白、暗部死黑与广角边缘人物拉伸畸变，触发五级审校（L1–L5 + E01–E16 + MOS-9）硬错误一票否决；`uep.color` 计算跨镜头亮度与冷暖补偿参数。

## 3. Editing Skills 知识库与 Direct 局部导演交互

- **31 项专业剪辑技能包**：内置 8 大类 31 项 `Editing Skills`（含硬约束至个人偏好五级规则与打破规则例外条件），可通过 Python API、MCP（`full` 档共 48 项工具，`task` 默认档保持 12 项）与本地 Web 审片台调用。
- **自然语言局部导演与自由取景录制**：`revision_engine` 支持按镜头序号做局部视角旋转、运镜减速、时长微调与节奏公式切换，未修改镜头直接复用增量 DAG 缓存；新增 `freeview_recorder` 支持浏览器拖拽与陀螺仪轨迹转换为平滑四元数关键帧。

## 证据边界

桌面 Premiere / Resolve 真机宿主导入回执、物理 1 小时 8K 原片压测与双人独立盲评 MOS 数据集在获得真实外部回执前保持 `UNCHECKED`。
第三方相机拼接工具（`INSV Studio CLI`、`OpenOSV`）仅限本机调用，不随开源包再分发。
