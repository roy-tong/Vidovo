# Professional Discovery → v1.5.1 Integration

日期：2026-12-07  
源会话：`session_ba8cfad8-5f71-47de-8f2e-2007a830323b`  
源工作树：`feature/vidovo-professional-discovery`  
目标：`feature/vidovo-v1.5.1` 的本地工程候选

## 合并内容

- 代码：Codex CLI VLM / Active Provider、候选质量四级相关性与 nDCG、Shot Plan Review HTML、修改 Plan 的完整 `ShotPlanV2` 校验、真实后端诊断、平台编码器选择、FFmpeg 身份缓存、OpenOSV 帧序列 RAW 路径、递归可安装 Skill 资源。
- 测试：编码器、OpenOSV 帧序列、候选质量、Provider 契约、Review HTML、Skill 资源、Plan 修改负例。
- 证据：真实 Provider、短 DJI 运行、扩展数据清单、旧 INSV 兼容性、长素材/GPU/NLE/用户/许可阻塞、AGENT-001 九次自然语言 trial、预注册用户研究协议。
- 许可工具：`tools/ffmpeg/build-macos-lgpl.sh` 与 FFmpeg notices；实际二进制和源码归档不在 Git 中。

## 冲突处理

| 文件 | 处理 |
|---|---|
| `raw_workflow.py` | 保留 v1.5.1 的完整素材/分段/取消与 INSV 帧目录隔离；吸收 descriptor 缓存身份、平台编码器、OpenOSV 帧序列和音画时长上限 |
| `stream_render.py` | 保留真实 Visual Parity Gate 与原子失败清理；吸收 FFmpeg executable/version/SHA-256 缓存身份 |
| `spatial/workflows.py` | 保留多 Graph、原子渲染、Perceptual QA、部分失败 checkpoint 与跨版本复用；吸收派生 Sphere 实际哈希、Review HTML 与 `review_path` |
| `vlm.py` | 保留实际 Provider 位置授权、共享预算、脱敏审计与异常审计；吸收 `cloud_submission` 状态机 |
| `skill_installer.py` | 统一到单一 packaged resource 树 `resources/360-editing/`，递归安装 Follow Shot reference，同时保留静态页面打包 |
| docs | 保留两份执行记录；以较新的 AGENT-001 9/9 证据修正先前 preflight 的 0/3 干净通过状态，失败历史不删除 |

## 证据冲突裁决

1. `external-gates.md` 早期写 AGENT-001 为 0/3 干净通过（3 次 trial 均未通过），后续 `agent-001-*trusted/fixed/readback*` 回执和 `.superpowers/sdd/agent-001-report.md` 记录了全局注册后的真实 9/9。采用后者，明确为后续运行，不是改写前期失败。
2. NLE 宿主仍以 `external-gates.md` 与回执为准：文件级 XML/OTIO 成功不代表宿主通过。
3. 真实 Provider smoke 不等于真实 Gold A–E；`EVAL-002`、`COST-001` 保持 Blocked/Partial。
4. 受控 LGPL FFmpeg 技术构建解决的是二进制来源技术问题，不构成 REL-001/REL-002 法务批准。
5. 旧 INSV 完整解码通过不等于 INSV Studio 可拼接；后端不兼容保持记录。

## 验证

- UEP 全量：229 passed（修复审查阻断项与新增 Proof/INSV 门槛测试后，仅既有 OTIO warnings）。
- 真实完整素材：DJI 585 帧与 Insta360 X5 611 帧分别独立交付，均 full_source_coverage、source_unchanged，Technical / Visual Parity / Perceptual PASS；Editorial 与宿主仍 UNCHECKED。
- Agent 全量：306 passed；全新非 editable wheel 环境 306 passed。wheel 哈希、真实双品牌完整素材与最终安装回执见 `docs/release-v1.5.2.md`；本文件不提前声明未完成项。
- 独立合并审查发现的 libx264 Reel 硬编码、固定 INSV 25fps、Sphere 缓存无自身哈希、云端提交状态伪造、整段解码 QA、凭据脱敏缺口、RAW 多资产覆盖和回读无回滚均已修复并有针对性测试。
- 原始媒体、虚拟环境、FFmpeg 二进制与原始 transcript 不进入 Git；`docs/evidence/` 只保留净化摘要与本合并说明。
