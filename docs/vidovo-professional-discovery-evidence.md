# Vidovo Professional Discovery：研究证据与方法校准

日期：2026-12-06  
状态：作为 `docs/superpowers/plans/2026-12-06-vidovo-professional-discovery-validation.md` 的研究依据；不代表已通过任何标准认证。

## 1. 研究原则

用户提供的 DJI 规划、Agent 知识库、openstoryline 和 AI 掌镜材料作为**问题假设与产品启发**，不作为专业结论的独立证据。本计划按以下优先级校准：

1. 标准组织与正式协议：ISO、ITU-T、MCP、Agent Skills、OpenTimelineIO。
2. 官方工程与许可文档：FFmpeg、INSV Studio、Netflix VMAF。
3. 同行评审论文和原始论文：信息检索、视频高光、标注者一致性。
4. 供应商工程文章：只用于工程方法，不作为独立科学共识。

没有可靠证据支持的运镜速度、色温、BPM、高光保留比例、Agent 幻觉率和商业提升数字，不进入 Vidovo 合同。以下引用用于限定方法，不表示 Vidovo 已符合对应标准全部要求。

## 2. 结论—证据—实施映射

### 2.1 Skill 应采用按需加载的包结构，但工具字段不是安全边界

[Agent Skills Specification](https://agentskills.io/specification) 定义 Skill 至少包含 `SKILL.md`，可带 `scripts/`、`references/`、`assets/`；详细参考应按需加载，主文件保持聚焦，文件引用使用相对路径。

关键限制：规范中的 `allowed-tools` 是**实验性的预授权字段**，不同客户端支持可能不同。因此 Vidovo 不因 Skill 写了工具名单就宣称权限被强制隔离。

实施校准：

- AGENT-001A 保留 `references/follow-shot.md` 和相对链接。
- Skill 中明确“工具范围只是操作说明”，实际授权由 MCP 客户端、服务端输入校验和用户确认承担。
- 安装测试验证包结构和内容，不虚构跨客户端权限兼容性。

### 2.2 敏感工具需要人在回路、可审计输入输出和真实授权

[MCP Tools Specification 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) 建议用户能够拒绝工具调用，并要求服务端校验输入、实施访问控制、限流和清理输出；客户端应对敏感操作请求确认、展示工具输入、校验结果、设置超时并记录审计日志。工具注解来自不可信服务器时也必须视为不可信。

实施校准：

- 云端上传、`readback_project(apply=true)`、全局安装和素材绑定变更需要明确确认。
- 只读冲突报告默认安全；冲突存在时不得 apply。
- AGENT-001 验收同时检查工具 transcript 与最终文件/工程状态，不能只看 Agent 文字回复。

### 2.3 Agent 评估必须区分轨迹、结果、能力和回归，并处理非确定性

[Anthropic: Demystifying evals for AI agents](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) 将 task、trial、grader、transcript 和 outcome 分开，建议组合代码、模型和人工 grader；能力评测与回归评测也应分开。非确定任务需要多次 trial，不能只凭一次成功声明稳定能力。

[Anthropic: Writing effective tools for agents](https://www.anthropic.com/research/writing-tools-for-agents) 进一步强调真实任务、可验证结果、保留原始 transcript，并避免过度规定唯一工具调用路径。

实施校准：

- 三条全局 Codex 任务各执行三次独立 trial。
- 每次验收保存最终 MP4/Shot Plan/冲突报告状态，以及工具调用、错误、耗时和重试。
- 分别报告首次成功率、三次全部成功率和工具/结果失败原因。
- 确定性 QA 继续作为回归 Gate；模型/人工评价只覆盖其适合的主观部分。

### 2.4 高光相关性必须以查询为条件，排序质量不能只报二值接受率

[Järvelin & Kekäläinen, 2002, DOI 10.1145/582415.582418](https://dl.acm.org/doi/10.1145/582415.582418) 提出基于分级相关性的累积增益和相对理想排序的评价，支持把高价值结果排在前面，而非把所有相关结果视为等价。

[QVHighlights, NeurIPS 2021](https://arxiv.org/abs/2107.09609) 将自然语言查询、查询相关 moment 和相关 clip 的分级 saliency 联合标注，说明“高光”不是脱离用户意图的普适标签。

实施校准：

- Candidate Review 使用 `(query_id, candidate_id)` 作为评价作用域。
- 采用 Vidovo 自定义四级相关性：0=不相关，1=可用，2=良好，3=优秀；该刻度是本项目操作定义，不宣称与 QVHighlights 或 ITU 刻度等价。
- 保留显式 accept/reject 和拒绝原因，同时增加 `nDCG@k`。
- nDCG 只对已明确评价的排序项计算；未评候选不能自动作为相关性 0。
- 没有相关结果的查询，nDCG 记为 `null` 并单独报告，不强行记 0。

### 2.5 双人标注需要报告一致性，分歧不能被合并文件掩盖

Cohen 的原始论文分别定义了名义类别的一致性校正与有序类别的加权一致性：

- [Cohen 1960: A coefficient of agreement for nominal scales](https://doi.org/10.1177/001316446002000104)
- [Cohen 1968: Weighted kappa](https://doi.org/10.1037/h0026256)

实施校准：

- accept/reject、拒绝原因等名义类别同时报告原始一致率、混淆分布和 Cohen's kappa。
- 有序相关性/MOS 可报告加权 kappa，但同时保留均值绝对差和原始分布。
- 事件时间边界用 temporal IoU 和起止偏差报告，不套用类别 kappa。
- 小样本、类别极不平衡或 kappa 不可计算时明确说明，不将某个 kappa 阈值当成通用质量合格证。
- adjudication 是独立记录，不能覆盖两份原始标注。

### 2.6 视频主观评价要区分适用范围，不能只报一个平均分

[ITU-T P.910](https://www.itu.int/rec/t-rec-p.910) 当前页面列出 2026 版为预发布有效版本，主题是多媒体应用的主观视频质量评价。它适用于重取景后常规视频评价的方法参考。

[ITU-T P.919 (2020)](https://www.itu.int/rec/T-REC-P.919-202010-I/en) 面向头戴显示器上的 360° 视频主观测试。Vidovo 当前主要输出重取景 MP4，因此不能把 P.919 的 HMD 结论直接套用到普通 2D 输出，也不能宣称按 P.910 做了完整合规测试。

实施校准：

- 盲评随机化方法和内容顺序，隐藏生成方法。
- 技术缺陷与偏好分开，保留每个内容和 reviewer 的原始评分。
- 报告评分分布、样本量、每内容结果、平均值的置信区间和成对偏好，不只给全局长平均。
- 小样本结果只用于当前样本和方法比较，不外推所有创作者。

### 2.7 可用性评价必须绑定用户、目标和使用情境

[ISO 9241-11:2018](https://www.iso.org/obp/ui/en/#!iso:std:63500:en) 将可用性定义为特定用户在特定使用情境下达成特定目标的有效性、效率和满意度；效率是结果与所耗资源的关系，满意度也不等同于一句“喜欢”。

实施校准：

- USER-001 固定专业/技术型全景创作者、真实任务和素材情境。
- 有效性：任务完成与结果正确性。
- 效率：时间、操作、修改、模型费用和计算资源。
- 满意度：信任、认知负担及具体原因。
- 五人封闭测试是形成性工作流评估，不是统计意义上的 PMF 证明。

### 2.8 OTIO 是剪辑信息交换，不是任意宿主效果无损协议

[OpenTimelineIO Architecture](https://opentimelineio.readthedocs.io/en/latest/tutorials/architecture.html) 将 OTIO 定义为 editorial information 交换库，核心包括 Timeline、Track、Clip、Transition、ExternalReference 和时间模型。

[OpenTimelineIO Adapters](https://opentimelineio.readthedocs.io/en/latest/tutorials/adapters.html) 说明适配器具有不同维护和支持水平。文件能被解析不代表 Premiere/Resolve 内某个效果、变速或新增素材可无损回读。

实施校准：

- 保留受限 NLE 支持矩阵和逐版本/OS 宿主验收。
- 无法映射的编辑必须报告损耗或冲突。
- OTIO/XML 文件回读、应用打开、应用编辑保存和回读是不同证据层级。

### 2.9 VMAF 不是构图、叙事或高光相关性评分

[Netflix VMAF 官方仓库](https://github.com/Netflix/vmaf) 将 VMAF 定义为感知视频质量评价工具，提供多种模型和训练/验证工具。即使采用，也应对应其模型、参考/失真视频与观看条件。

实施校准：

- 当前 QA 继续使用帧数、时间码、音画同步、黑帧、哈希和 Handle 等确定性检查。
- 不用 VMAF 替代主体完整率、空间映射、构图 MOS 或用户查询相关性。
- 如未来引入 VMAF，必须单独验证参考视频、失真类型、模型版本和输出适用范围。

### 2.10 AI 风险管理支持证据、透明与持续评估，但不是一张合规贴纸

[NIST AI Risk Management Framework](https://www.nist.gov/itl/ai-risk-management-framework) 是自愿采用的风险管理框架，覆盖 AI 产品/系统的设计、开发、使用和评价；NIST 页面同时指出 AI RMF 1.0 正在修订。

实施校准：

- 保留 Provenance、模型/Recipe 版本、UNKNOWN、授权范围和撤销状态。
- 不把“引用 NIST”写成“NIST 认证”或“风险已经消除”。
- 外部证据缺失时保持 Blocked，而不是用框架名词替代测试。

### 2.11 许可结论必须对应实际二进制与发布方式

[FFmpeg License and Legal Considerations](https://www.ffmpeg.org/legal.html) 说明 FFmpeg 通常采用 LGPL-2.1-or-later，但启用可选 GPL 部分时 GPL 适用于整个 FFmpeg；是否启用 `--enable-gpl`、`--enable-nonfree`、动态/静态链接、对应源码和外部库都影响发布检查。该页面本身也明确不是法律意见。

本地 `third_party/insv-studio/README.md` 和 `LICENSE` 表明 INSV Studio 使用 GPL-3.0-or-later；它是独立项目，并非 Insta360 官方背书。

实施校准：

- REL-001 记录实际 FFmpeg 二进制哈希、版本、完整 configure flags、来源和对应源码。
- 用户自备后端、捆绑后端和独立进程分发分别评估。
- 技术清单完成后仍需负责人/法务作发布决定；本研发任务不自行宣布法律批准。

## 3. 对原始材料中薄弱内容的处理

| 原始说法或方法 | 校准后的处理 |
|---|---|
| “尽可能多调用工具丰富视频” | 不采纳。工具数量不是目标，以任务结果、成本和用户选择为准。 |
| 固定保留 80% 素材或固定去重额度 | 不采纳。按查询、场景和漏检/误删成本标定。 |
| 单一美学分数直接决定高光 | 不采纳。技术质量、查询相关性、叙事作用和偏好分开。 |
| 运镜速度、色温差等示例阈值普遍适用 | 不作为合同；必须用 Vidovo Gold Set 和盲评标定。 |
| 工具调用即可压制幻觉 | 只能提供证据；仍需结果校验、人工复核和 UNKNOWN。 |
| Agent 单次成功即可验收 | 改为多 trial、transcript + outcome、失败原因和成本报告。 |
| OTIO/XML 成功即 NLE 互操作完成 | 必须真实宿主验证。 |
| 五人测试验证 PMF | 五人只用于发现工作流问题。 |
| 引用某个标准即符合标准 | 仅借鉴明确方法，不宣称认证或完整合规。 |

## 4. 尚未由外部资料证明的内容

以下仍需 Vidovo 自己的真实数据，公开资料无法替代：

- DJI/Insta360 双品牌素材上的 Candidate Recall 和空间关联质量。
- Static/Follow/Reveal 是否减少专业用户找镜头时间。
- 真实 VLM 是否优于低成本传感器+透视基线。
- 10 分钟/1 小时性能、长任务恢复和单位成本。
- Premiere/Resolve 指定版本的实际回读行为。
- 用户复用、付费和可持续商业价值。

这些项目继续保留真实素材、双人标注、真实 Provider、宿主和用户证据要求。
