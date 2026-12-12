# 证据记录模板

版本：1.0  
用途：把原始研究/测试/商业记录转成可复核的 EvidenceRecord

## 1. 字段

```yaml
evidence_id: EV-USR-001
domain: USER/MARKET/TECHNICAL/QUALITY/BUSINESS
level: E1/E2/E3/E4/E5/E6
kind: INTERVIEW/OBSERVATION/DIARY/USABILITY_TEST/PILOT/BENCHMARK/
      EXPERT_REVIEW/BLIND_MOS/HOST_TEST/COST_MODEL/PAYMENT_INTENT/
      CONTRACT/PAYMENT/TELEMETRY/OTHER
claim: "这条证据支持什么主张"
source_ref: "原始记录路径/URL/回执"
captured_on: 2026-12-15
participants: 1
participant_ids: ["anon-001"]
scope: "样本、场景、设备、版本、限制"
verification: SELF_REPORTED/OBSERVED/MEASURED/AUDITED
notes: "反例、异常、偏差"
```

## 2. 等级判定

### USER

| 等级 | 锚点 | 例子 |
|---|---|---|
| E1 | 用户拥有设备/处于场景 | 用户展示相机与素材 |
| E2 | 用户描述真实问题 | 最近一次任务中，找高光花了 2 小时 |
| E3 | 用户已付出行为成本 | 购买插件、外包、写脚本、手工重复 |
| E4 | 用户使用原型完成真实任务并接受 | 5 名用户完成 GE-01 并接受输出 |
| E5 | 用户愿意付费/签试点 | 报价后预付、签 LOI、签试点 |
| E6 | 真实付费、复购、持续使用 | 账单、续费、持续任务 |

### MARKET

| 等级 | 锚点 |
|---|---|
| E1 | 公开资料桌面信号 |
| E2 | 一手访谈/观察 |
| E3 | 观察到真实支出 |
| E4 | 试点/试用 |
| E5 | 预付款/LOI |
| E6 | 持续收入 |

### TECHNICAL

| 等级 | 锚点 |
|---|---|
| E1 | 单元/合同测试 |
| E2 | 受控基准 |
| E3 | 独立复现 |
| E4 | 目标环境验证 |
| E5 | 真实宿主/外部验收 |
| E6 | 生产运行 |

### QUALITY

| 等级 | 锚点 |
|---|---|
| E1 | 合成夹具计算 |
| E2 | 真实样本专家复核 |
| E3 | 双人标注一致 |
| E4 | 盲评 MOS |
| E5 | 外部验收 |
| E6 | 现场质量 |

### BUSINESS

| 等级 | 锚点 |
|---|---|
| E1 | 模型/假设 |
| E2 | 真实成本输入 |
| E3 | 试点经济性 |
| E4 | 付费试点 |
| E5 | 真实付款 |
| E6 | 复购/续费 |

## 3. 示例：E2 问题证据

```yaml
evidence_id: EV-USR-001
domain: USER
level: E2
kind: INTERVIEW
claim: "运动创作者在 3 分钟滑雪素材中手工找高光平均耗时 95 分钟，并经常漏掉后半段动作。"
source_ref: artifacts/ipd/user-research/anon-003/interview-notes.md
captured_on: 2026-12-15
participants: 1
participant_ids: ["anon-003"]
scope: "1 名滑雪创作者，Insta360 X5，3 分 12 秒素材，Premiere Pro 2026；形成性访谈，不外推总体。"
verification: OBSERVED
notes: "用户展示了原始素材与时间线；95 分钟为屏幕录制计时，不含渲染等待。"
```

## 4. 示例：E4 方案接受

```yaml
evidence_id: EV-USR-010
domain: USER
level: E4
kind: USABILITY_TEST
claim: "5 名目标用户中 4 名接受 GE-01 的 30 秒竖屏输出，无需重做。"
source_ref: artifacts/ipd/user-research/ge01/acceptance-summary.json
captured_on: 2026-12-30
participants: 5
participant_ids: ["anon-003", "anon-007", "anon-011", "anon-014", "anon-018"]
scope: "5 名运动/户外创作者，同一批 5 条素材，Vidovo build 1.13.0；不接受者 1 名因主体出框。"
verification: OBSERVED
notes: "接受定义：用户愿意直接发布或只做非实质性修改；HED 中位数 0.22。"
```

## 5. 示例：TECHNICAL E2

```yaml
evidence_id: EV-TEC-002
domain: TECHNICAL
level: E2
kind: BENCHMARK
claim: "两个真实短片完成端到端交付，Technical/Visual Parity/Perceptual PASS。"
source_ref: docs/release-v1.5.2.md
captured_on: 2026-12-07
participants: 0
scope: "DJI 585 帧/23.4s；Insta360 611 帧/24.44s；Editorial/宿主 UNCHECKED；不外推长素材。"
verification: MEASURED
```

## 6. 反模式

| 反模式 | 问题 | 正确做法 |
|---|---|---|
| 用户说“不错”记 E4 | 没有真实任务/接受 | 记录任务、输出、修改、接受 |
| 开发者自测记 USER | 开发者不是目标用户 | 记 TECHNICAL |
| 合成夹具记 QUALITY E4 | 不是真人盲评 | 记 QUALITY E1 |
| 文件级回读记 TECHNICAL E5 | 不是宿主验证 | 记 E2/E3，宿主单独验证 |
| 一次成功记 E4 | 不稳定 | 多 trial，记录失败率 |
| 5 人访谈记 MARKET E4 | 不是试点 | E2，试点另记 |
| 没有来源的数字 | 不可复核 | 标 `HYPOTHESIS`，不写证据 |

## 7. 入库检查

- [ ] ID 唯一；
- [ ] domain/level 匹配；
- [ ] claim 具体、可证伪；
- [ ] source_ref 可访问；
- [ ] 日期、参与者、范围完整；
- [ ] 反例/限制已写；
- [ ] 不含个人信息/未授权素材；
- [ ] 已用 `vidovo ipd validate` 检查。
