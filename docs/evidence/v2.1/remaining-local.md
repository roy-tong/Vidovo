# 本地待完成工单

更新：2026-12-14。计数以 `ticket-status.json` 为准（147 条，含模块级条目）：80 `CODE_DONE`、4 `PARTIAL`、26 `DONE`、37 `BLOCKED`。没有新增 `DONE`。

## 仍需本地代码/产品路径

| ID | 版本 | 优先级 | 状态 | 工单 | 还缺什么 |
|---|---|---|---|---|---|
| `AGENT-704` | V1.16 | P1 | PARTIAL | AI 信任与反馈 | 约束输入、拒绝理由、review 重放已完成；真正模型重跑未接 |

模块级 `review.py`、`integration.py`、`cli.py` 的 `PARTIAL` 是面板展示用条目，对应功能已由上述工单测试覆盖；`UX-608` 已由通用等距柱状 MP4 discovery 测试覆盖。

## 外部 Gate（只保留 harness，不伪造通过）

| ID | 状态 | 需要的外部输入 |
|---|---|---|
| `EVAL-001/002/003/102–109` | BLOCKED | 真实双品牌素材、双人 Gold Set、仲裁与 MOS 盲评 |
| `HL-107` | BLOCKED | 真实 Gold Set 上的 Event Value 权重校准 |
| `VP-207` | BLOCKED | 真实 Gold Set 上的构图/可见性 MOS |
| `CAM-309` | BLOCKED | 真实 Gold Set 上的运镜 MOS 与少动指标 |
| `CRITIC-409` | BLOCKED | 真实盲评 MOS 与 Critic 一致性 |
| `PERF-001/002` | BLOCKED | 固定硬件上的 10 分钟与 1 小时真实素材 |
| `GPU-001` | BLOCKED | Windows + NVIDIA 对照 |
| `MEDIA-006/007` | BLOCKED | 真实 GoPro/.360/Linux、20GB 卡直读 |
| `UX-610` | BLOCKED | 移动端与 AMD/8K60 真实环境 |
| `NLE-801–806` | BLOCKED | Premiere/Resolve 宿主打开、编辑、保存、重开、回读 |
| `USER-001/002`、`REL-001/002`、`DATA-001/002`、`DISC-003`、`ACTIVE-001`、`COST-001` | BLOCKED | 真实用户任务、发布、数据与商业授权 |

## 复现命令

```bash
cd 临时工作区/vidovo-full-dev-20261213
PYTHONPATH="$PWD/360-agent/src:$PWD/uep/src" \
  /Users/roytong/Documents/ai/01-商业项目/ovo\ family/Vidovo/.venv/bin/python \
  -m pytest 360-agent/tests -q
```

外部 Gate harness：

```bash
PYTHONPATH="$PWD/360-agent/src:$PWD/uep/src" \
  /Users/roytong/Documents/ai/01-商业项目/ovo\ family/Vidovo/.venv/bin/python \
  360-agent/scripts/v2_1_external_gates.py --output docs/evidence/v2.1/external-gates.json
```
