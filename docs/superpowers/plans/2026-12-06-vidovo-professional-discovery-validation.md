# Vidovo Professional Discovery Validation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不改变 Vidovo 冻结主架构的前提下，补齐专业 Discovery 的摄影 Skill、候选质量度量、用户可理解 Review，并用真实 Gold Set、VLM、长素材、NLE、Codex 和目标用户完成 V1.5 外部验收与 V2.0 商业验证准备。

**Architecture:** 继续执行 Understand → Plan → Render。候选评价、推荐理由、用户选择和摄影 Skill 归 Vidovo / `agent360`；TimeMap、CoordinateFrameGraph、Camera Trajectory、RenderRecipe、OTIO 和通用 Proof 归 UEP。新增 Review 和偏好数据不得进入 UEP Core，模型只产生语义判断，确定性 Spatial Engine 继续生成轨迹。

**Tech Stack:** Python 3.12、Pydantic 2、pytest、MCP、静态 HTML、NumPy、PyAV、OpenTimelineIO、FFmpeg，以及已接入的 OpenOSV / INSV Studio 后端。

## Research Basis

实施前以一手资料校准了 Skill、MCP、人机评价、检索指标、OTIO 和许可方法，证据与适用范围见 `docs/vidovo-professional-discovery-evidence.md`。关键变化：候选评价以 `(query_id, candidate_id)` 为作用域并增加分级相关性/nDCG；Agent 验收使用多 trial 和 transcript + outcome；盲评保留分布与置信区间；Skill 工具名单不视为安全权限边界。公开资料不能替代 Vidovo 的真实素材、宿主和用户验收。

## Global Constraints

- 用户侧名称使用 **OVO Lab · Vidovo**；`360agent` 等只保留为兼容技术标识。
- 首个市场突破口仍是专业创作者 Discovery：更快找到正确镜头，不转向大众模板市场或特效数量竞赛。
- 主架构保持 Understand → Plan → Render；MP4 默认交付，UEP/NLE 工程按需生成。
- UEP Core 不 import Vidovo 的 Object、Event、Candidate、Shot Intent、Preference 或 Skill 业务模型。
- Candidate Pool、Selected Highlights、Shot Plan、RenderRecipe 保持分离；未选候选不得进入高质量渲染。
- 当前 Agent 运镜合同只承诺 Static / Follow / Reveal；Lead / Sweep 不进入本期。
- LLM/VLM 不逐帧输出 yaw、pitch、FOV 或电机/轨迹命令。
- VLM 输出默认是 INFERRED；证据不足必须 UNKNOWN 或 abstain，未配置必须 UNAVAILABLE。
- 真实用户未选择的候选不自动作为负样本；客观质量、用户偏好和主观推荐理由分别记录。
- 新代码先写失败测试并确认失败原因，再写最小实现；两个测试目录分别运行。
- 本计划不追溯修改 V1.2–V1.5 已冻结 Gate；新增 P0 表示本计划/V2.0 就绪的强制项。
- 代码完成、外部验收完成和商业价值验证是三种不同 Done，不得相互替代。
- 真实素材、批注原文、用户身份和云端授权信息不提交 Git；仓库只保存脱敏统计、哈希与回执。
- 本计划交付阶段不执行代码修改或 `git commit`；执行阶段如需提交，按用户当时授权和仓库规范单独进行。

---

## 1. 当前基线与范围

基线证据：`uep/benchmark/vidovo_v12_v15_delivery_receipt.json`。

- 软件版本：V1.5.0 工程候选。
- 已完成：25 项开发工单，开发与全新安装环境均为 UEP 98 项、Agent 55 项测试通过。
- 已验证：双品牌 RAW、Spatial Graph、候选池、Static/Follow/Reveal、选中后渲染、有限回读和真实 MP4 visual parity。
- 未验证：真实 VLM、双人 Gold Set、10 分钟/1 小时性能、Shot MOS、专业 Discovery 效率、真实 NLE 宿主、全局 Codex、分发许可和真实用户价值。

本期只完成一条连贯产品线：

```text
专业 Skill
→ 可审查候选与 Shot Plan
→ 真实空间/镜头质量评测
→ 长素材与工程生产验收
→ 专业创作者任务验证
→ V2.0 是否扩大测试的决策
```

以下事项不属于本期：700+ 特效、贴纸/文字市场、热点运营、AI 换天空/子弹时间、大众一键成片主路径、自动旁白/BGM、章节化叙事粗剪、个性化记忆大脑。叙事粗剪和授权偏好学习只有在第 11 个任务决定继续后另立计划。

## 2. 参考节奏与角色

参考周期为 **6 周**，不是外部依赖未到位时的交付承诺。核心研发约 **18–24 人日**，外部标注、模型、宿主、法务与用户验收另计。

| 阶段 | 参考时间 | 目标 | 可独立交付的结果 |
|---|---|---|---|
| M1 专业化与可度量 | 第 1 周 | Skill、候选评价、方案卡 | 新测试、安装包内 Skill 参考、候选质量报告、静态 Review |
| M2 真实语义与镜头质量 | 第 2–3 周 | Gold Set、真实 VLM、A–E、Shot 盲评 | 真实感知与镜头 Benchmark；未获外部输入则保留 Blocked |
| M3 生产与互操作 | 第 3–4 周 | 长素材、成本、Codex、NLE、许可 | 长素材报告、宿主矩阵、全局 Agent 回执、发行结论 |
| M4 用户价值 | 第 5 周 | 5 名专业创作者封闭测试 | 原始任务记录、阻塞清单、Discovery 效率报告 |
| M5 商业决策 | 第 6 周 | 预注册扩大测试标准 | Go / Hold / Stop 决策与下一版范围 |

推荐角色：1 名后端/Agent 工程师、1 名视觉/评测工程师、1 名产品兼用户研究、1 名 QA；设计、法务和各 NLE 宿主验收可兼职。人员不足时按任务依赖串行，不并行跳过 Gate。

## 3. 工单总表

优先级均指本计划。状态沿用 2026-12-06 基线；新增子工单均为“未开始”。

| ID | 工单 | 类型 | 优先级 | 前置 | 当前状态 | 估算 |
|---|---|---|---|---|---|---|
| AGENT-001A | 专业 Skill 合同与 Follow 参考实现 | 研发 | P0 | 无 | 未开始 | 2 人日 |
| DISC-003A | 查询相关性、显式候选评价与 nDCG 统计 | 研发 | P0 | 无 | 未开始 | 3 人日 |
| DISC-003B | “我会这样拍”Shot Plan Review | 研发 | P0 | 无 | 未开始 | 3 人日 |
| EVAL-001A | 扩展候选/视角/镜头标注规范 | 研发+标注准备 | P0 | DISC-003A | 未开始 | 1 人日 |
| EVAL-001 | 双人独立 Real-world Gold Set | 外部验收 | P0 | EVAL-001A、授权素材 | Blocked | 5–8 人日 |
| ACTIVE-001 | 真实 Provider、任务级授权与小样本调用 | 外部验收 | P0 | Provider 输入、授权 | Blocked | 2–4 人日 |
| EVAL-002 | 空间感知 A–E 同模型对照 | 外部验收 | P0 | EVAL-001、ACTIVE-001 | Blocked | 3–5 人日 |
| COST-001 | 真实模型、算力、磁盘和单位成本 | 外部验收 | P0 | ACTIVE-001、真实任务 | Blocked | 1–2 人日 |
| EVAL-003 | Shot Planning A–E 与人工盲评 | 外部验收 | P0 | EVAL-002、PLAN-002 | Blocked | 3–5 人日 |
| PERF-001 | 10 分钟冷/热真实性能基线 | 外部验收 | P0 | 授权 10 分钟素材 | Blocked | 2 人日+机时 |
| PERF-002 | 1 小时分段、恢复与经济性 | 外部验收 | P0 | PERF-001、授权 1 小时素材 | Blocked | 2–3 人日+机时 |
| GPU-001 | GPU/CPU/原厂 Studio 对照 | 可选外部验收 | P1 | PERF-001、受支持硬件 | Blocked | 2–4 人日 |
| AGENT-001 | 全局 Codex 自然语言任务验收 | 外部验收 | P0 | AGENT-001A、用户授权安装 | Blocked | 1–2 人日 |
| NLE-001 | Premiere/Resolve 指定版本宿主矩阵 | 外部验收 | P0 | 真实宿主、测试工程 | Blocked | 3–5 人日 |
| REL-001 | 独立安装、隐私、诊断与分发许可 | 发布验收 | P0 | PERF-002、法务输入 | Blocked | 3–7 人日 |
| DISC-003 | 真实 Discovery 效率与信任报告 | 用户验收 | P0 | DISC-003A/B、Gold Set | Blocked | 与 USER-001 合并 |
| USER-001 | 5 名目标创作者封闭任务测试 | 用户验收 | P0 | V1.5 必需外部 Gate | 未开始 | 5 人日 |
| USER-002 | 预注册最低标准与扩大测试决策 | 商业验收 | P0 | USER-001 | 未开始 | 2 人日 |
| DATA-001 | 授权选择/修改/评价数据链 | 后续研发 | P1 | USER-001、明确授权 | 未开始 | 另立详细计划 |
| REL-002 | V2.0 正式发布与升级回滚 | 发布验收 | P0 | REL-001、USER-002 | 未开始 | 另立发布计划 |

## 4. 统一 Done 与证据规则

### 研发工单 Done

1. 指定测试先失败后通过，相关全量回归通过。
2. 产物使用上述精确接口，未扩大运镜、NLE 或隐私合同。
3. 新文件、Schema、Skill 引用和用户文案已检查。
4. 测试 Provider、Synthetic Fixture 和短片结果只声明各自覆盖范围。

### 外部验收 Done

1. 回执包含真实输入哈希、模型/应用/OS 版本、执行日期、操作者和原始证据位置。
2. 双人标注保留两份独立记录和分歧解决；不得只提交合并后的答案。
3. 真实 VLM 回执包含 provider、model、调用数、Token、费用、授权范围和失败/弃权。
4. NLE 必须在真实应用中完成打开、编辑、保存和回读；文件级 XML/OTIO 结果不算宿主通过。
5. 用户测试保留任务计时、选择、修改和回原素材记录；五人测试不得写成 PMF。

---

### Task 1: AGENT-001A 专业 Skill 合同与 Follow 参考实现

**Files:**
- Create: `360-agent/src/agent360/resources/360-editing/references/follow-shot.md`
- Modify: `360-agent/src/agent360/resources/360-editing/SKILL.md`
- Modify: `360-agent/src/agent360/skill_installer.py`
- Modify: `360-agent/pyproject.toml`
- Test: `360-agent/tests/test_skill_installer.py`

**Interfaces:**
- Consumes: 现有 MCP `plan_shots`、`review_shot_plans`、`render_selected_shots`。
- Produces: 安装后 `360-editing/references/follow-shot.md`；不改变 MCP 工具签名。

- [ ] **Step 1: 写安装后必须包含专业参考的失败测试**

```python
def test_skill_install_contains_follow_shot_professional_contract(tmp_path):
    target = install_codex_skill(tmp_path / "skills")
    reference = target.parent / "references" / "follow-shot.md"

    assert reference.is_file()
    text = reference.read_text(encoding="utf-8")
    assert "Preconditions" in text
    assert "Allowed tools" in text
    assert "Negative rules" in text
    assert "Validation" in text
    assert "render_selected_shots" in text
    assert "Lead" not in text and "Sweep" not in text
```

- [ ] **Step 2: 确认当前安装器不复制参考目录**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_skill_installer.py::test_skill_install_contains_follow_shot_professional_contract -v`  
Expected: FAIL，`reference.is_file()` 为 False。

- [ ] **Step 3: 复制完整 Skill 包并保持幂等**

目录只递归创建，`resources.as_file` 仅用于文件资源，不得在 Python >=3.10 的支持合同下对目录调用它。可复用实现如下；最终代码见 `360-agent/src/agent360/skill_installer.py`，API 合同单测和 Python 3.12 editable/non-editable 最终修复证据见 `docs/evidence/professional-discovery/final-fix-validation.json`（Python 3.10/3.11 未实际执行）。

```python
def _copy_resource_directory(source, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for child in source.iterdir():
        target = destination / child.name
        if child.is_dir():
            _copy_resource_directory(child, target)
        else:
            with resources.as_file(child) as source_file:
                shutil.copy2(source_file, target)


def install_codex_skill(destination: Path) -> Path:
    source = resources.files("agent360").joinpath("skills", "360-editing")
    target_directory = destination / "360-editing"
    _copy_resource_directory(source, target_directory)
    return target_directory / "SKILL.md"
```

- [ ] **Step 4: 编写 Follow Skill 的实际合同**

`follow-shot.md` 必须包含以下可直接执行的内容，并链接回主 Skill 的隐私和 NLE 约束：

```markdown
# Follow Shot

## Use case
Tracked subject moves through a verified event and the user wants the subject to remain visible.

## Preconditions
- The target ObjectTrack belongs to the referenced Graph Revision.
- The subject has at least two usable observations; otherwise recommend Static or abstain.
- Source range, horizon reference and aspect ratio are known.

## Allowed tools (instructional scope, not security enforcement)
- plan_shots
- review_shot_plans
- render_selected_shots

The MCP client and server remain responsible for authorization, input validation, audit and user confirmation. This list does not establish a sandbox or cross-client permission guarantee.

## Positive strategy
- Preserve movement direction and subject completeness.
- Recommend two or three alternatives with concise reasons.
- Render only the explicitly selected Shot Plan.

## Negative rules
- Do not invent a subject, event or tracking confidence.
- Do not switch Graph Revision silently.
- Do not render every candidate.
- Do not expose raw trajectory values as the primary user explanation.

## Validation
- Shot Plan references the original Graph Revision.
- Targeted modification increments only that Plan Revision.
- Deterministic QA passes before delivery.
```

主 `SKILL.md` 增加相对链接 `references/follow-shot.md`，不得宣称已实现高级剪辑知识库或未验证的质量收益。

- [ ] **Step 5: 运行安装与 MCP 回归**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_skill_installer.py 360-agent/tests/test_mcp_server.py 360-agent/tests/test_mcp_planning.py -v`  
Expected: 全部 PASS；重复安装不重复嵌套目录。

---

### Task 2: DISC-003A 查询相关性、候选评价与排序统计

**Files:**
- Create: `360-agent/src/agent360/candidate_quality.py`
- Test: `360-agent/tests/test_candidate_quality.py`

**Interfaces:**
- Consumes: 人工明确评价；不读取“未选择”作为拒绝，不把未评价候选自动视为相关性 0。
- Produces: `CandidateReview`、`summarize_candidate_reviews(reviews: list[CandidateReview]) -> dict`、`ndcg_at_k(ranked_candidate_ids: list[str], reviews: list[CandidateReview], k: int = 10) -> float | None`。
- 评价作用域为 `(query_id, candidate_id)`；相关性 0=不相关、1=可用、2=良好、3=优秀。

- [ ] **Step 1: 写显式评价、查询作用域和分级排序的失败测试**

```python
import pytest


def _reviews():
    from agent360.candidate_quality import CandidateReview

    return [
        CandidateReview(query_id="find-jump", candidate_id="a", reviewer="r1", relevance=3),
        CandidateReview(query_id="find-jump", candidate_id="b", reviewer="r1", relevance=2),
        CandidateReview(query_id="find-jump", candidate_id="c", reviewer="r1", relevance=0, reason="duplicate"),
    ]


def test_candidate_quality_uses_only_explicit_reviews():
    from agent360.candidate_quality import summarize_candidate_reviews

    report = summarize_candidate_reviews(_reviews())

    assert report["reviewed_count"] == 3
    assert report["acceptance_rate"] == pytest.approx(2 / 3)
    assert report["rejection_reason_counts"] == {"duplicate": 1}
    assert report["rejection_reason_rates"]["duplicate"] == 1.0


def test_ndcg_rewards_query_relevant_candidates_at_the_front():
    from agent360.candidate_quality import ndcg_at_k

    assert ndcg_at_k(["a", "b"], _reviews(), k=2) == 1.0
    assert 0 < ndcg_at_k(["b", "a"], _reviews(), k=2) < 1.0


def test_ndcg_rejects_unreviewed_ranked_candidates():
    from agent360.candidate_quality import ndcg_at_k

    with pytest.raises(ValueError, match="explicit relevance review"):
        ndcg_at_k(["unreviewed"], _reviews(), k=1)


def test_same_candidate_can_be_reviewed_for_another_query():
    from agent360.candidate_quality import CandidateReview, summarize_candidate_reviews

    reviews = _reviews() + [
        CandidateReview(query_id="find-scenery", candidate_id="a", reviewer="r1", relevance=0, reason="not_relevant")
    ]
    assert summarize_candidate_reviews(reviews)["reviewed_count"] == 4


def test_candidate_quality_rejects_unadjudicated_duplicate_query_candidate():
    from agent360.candidate_quality import CandidateReview, summarize_candidate_reviews

    with pytest.raises(ValueError, match="duplicate candidate review"):
        summarize_candidate_reviews(_reviews() + [
            CandidateReview(query_id="find-jump", candidate_id="a", reviewer="r2", relevance=1)
        ])
```

- [ ] **Step 2: 确认评价接口不存在**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_candidate_quality.py -v`  
Expected: FAIL with `ModuleNotFoundError`。

- [ ] **Step 3: 实现严格评价模型、显式拒绝原因和 nDCG**

```python
import math
from collections import Counter
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CandidateReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_id: str
    candidate_id: str
    reviewer: str
    relevance: int = Field(ge=0, le=3)
    reason: Optional[Literal[
        "duplicate", "technical_defect", "poor_composition",
        "poor_motion", "not_relevant", "other",
    ]] = None

    @model_validator(mode="after")
    def validate_rejection_reason(self):
        if self.relevance == 0 and self.reason is None:
            raise ValueError("explicit rejection requires a reason")
        if self.relevance > 0 and self.reason is not None:
            raise ValueError("relevant candidate cannot have a rejection reason")
        return self


def _validate_reviews(reviews):
    if not reviews:
        raise ValueError("candidate quality requires explicit reviews")
    ids = [(review.query_id, review.candidate_id) for review in reviews]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate candidate review requires adjudication")


def summarize_candidate_reviews(reviews: list[CandidateReview]) -> dict:
    _validate_reviews(reviews)
    rejected = [review for review in reviews if review.relevance == 0]
    counts = Counter(review.reason for review in rejected)
    return {
        "schema": "org.ovolab.vidovo.candidate-quality/1",
        "reviewed_count": len(reviews),
        "acceptance_rate": (len(reviews) - len(rejected)) / len(reviews),
        "rejection_reason_counts": dict(sorted(counts.items())),
        "rejection_reason_rates": {
            reason: count / len(rejected) for reason, count in sorted(counts.items())
        } if rejected else {},
    }


def ndcg_at_k(ranked_candidate_ids, reviews, k=10):
    _validate_reviews(reviews)
    if k <= 0 or len(ranked_candidate_ids) != len(set(ranked_candidate_ids)):
        raise ValueError("ranking must be unique and k must be positive")
    if len({review.query_id for review in reviews}) != 1:
        raise ValueError("nDCG requires reviews for one query")
    relevance = {review.candidate_id: review.relevance for review in reviews}
    top = ranked_candidate_ids[:k]
    if any(candidate_id not in relevance for candidate_id in top):
        raise ValueError("ranked candidates require explicit relevance review")

    def dcg(values):
        return sum((2 ** value - 1) / math.log2(index + 2) for index, value in enumerate(values))

    ideal = sorted(relevance.values(), reverse=True)[:k]
    ideal_dcg = dcg(ideal)
    return dcg([relevance[candidate_id] for candidate_id in top]) / ideal_dcg if ideal_dcg else None
```

双人意见先按 EVAL-001A 解决分歧，再将一条 adjudicated review 送入接口；不得静默覆盖 reviewer 分歧。nDCG 的理想排序包含该查询的全部已评候选，但排序前 k 项必须全部有显式评价；没有相关结果时返回 None 并单独计数。

- [ ] **Step 4: 运行候选合同和 Discovery 回归**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_candidate_quality.py 360-agent/tests/test_contracts.py 360-agent/tests/test_discovery_review.py -v`  
Expected: PASS；现有 ShotCandidate Schema 不发生破坏性修改。

- [ ] **Step 5: 用缺陷夹具验证原因枚举和无效评价**

至少覆盖重复、模糊/抖动、主体裁切、运动质量差、内容不相关和其他；空评价、相关候选带拒绝原因、不相关候选无原因、重复排序、跨查询 nDCG 和全零相关性的 None 结果均必须有测试。

---

### Task 3: DISC-003B “我会这样拍”Shot Plan Review

**Files:**
- Create: `360-agent/src/agent360/review_report.py`
- Modify: `360-agent/src/agent360/spatial/workflows.py`
- Test: `360-agent/tests/test_review_report.py`
- Test: `360-agent/tests/test_mcp_planning.py`

**Interfaces:**
- Consumes: `list[ShotCandidatePlan]`。
- Produces: `write_shot_plan_review(output_path: Path, candidates: list[ShotCandidatePlan]) -> Path`。
- `plan_shots_for_project` 的返回新增 `review_path: str`，既有 candidates 和 Graph 引用不变。

- [ ] **Step 1: 写用户文案、转义和无底层轨迹失败测试**

```python
from pathlib import Path

from agent360.review_report import write_shot_plan_review
from test_discovery_review import _candidates


def test_review_report_explains_plan_without_exposing_trajectory(tmp_path):
    candidates = _candidates()

    path = write_shot_plan_review(tmp_path / "review.html", candidates)
    text = path.read_text(encoding="utf-8")

    assert "我会这样拍" in text
    assert "Static" in text and "Follow" in text and "Reveal" in text
    assert "推荐理由" in text
    assert "INFERRED" in text
    assert "quaternion_wxyz" not in text
    assert "hfov_rad" not in text
```

`_candidates()` 复用 `test_discovery_review.py` 的 Graph 构造方式；另加 `recommendation_reason="<script>alert(1)</script>"`，断言 HTML 被转义。

- [ ] **Step 2: 确认 Review 接口不存在**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_review_report.py -v`  
Expected: FAIL with `ModuleNotFoundError`。

- [ ] **Step 3: 实现 Vidovo 侧静态 Review**

```python
import html
from pathlib import Path

from agent360.spatial.planning import ShotCandidatePlan


def write_shot_plan_review(output_path: Path, candidates: list[ShotCandidatePlan]) -> Path:
    cards = []
    for candidate in candidates:
        plan = candidate.plan
        cards.append(
            "<article class='shot' data-shot-id='" + html.escape(plan.shot_id) + "'>"
            "<h3>我会这样拍：" + html.escape(plan.camera_action) + "</h3>"
            "<p>画幅：" + html.escape(plan.aspect_ratio) + "</p>"
            "<p>推荐理由：" + html.escape(candidate.recommendation_reason) + "</p>"
            "<p>证据状态：" + html.escape(plan.status) +
            "；置信度：" + f"{plan.confidence:.2f}" + "</p>"
            "<p>当前未选择时不会进入高质量渲染。</p></article>"
        )
    document = (
        "<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
        "<title>Vidovo Shot Plan Review</title><main>"
        "<h1>Vidovo 镜头方案</h1>" + "".join(cards) + "</main></html>"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(document, encoding="utf-8")
    return output_path
```

该文件只负责展示。选择和定点修改仍通过 MCP 完成，避免静态 HTML 暗示不存在的交互能力。

- [ ] **Step 4: 将 Review 接入 plan_shots_for_project**

```python
from agent360.review_report import write_shot_plan_review

candidates = generate_viewpoint_candidates(graph, target_subject, aspect_ratio)
review_path = write_shot_plan_review(project.path / "shot-plan-review.html", candidates)
payload = {
    "schema": "org.ovolab.vidovo.shot-plan-set/1",
    "graph_document_id": graph_document_id,
    "candidates": [candidate.model_dump(mode="json", by_alias=True) for candidate in candidates],
    "review_path": str(review_path),
}
```

在 `test_mcp_planning.py` 中断言 `Path(planned.structuredContent["review_path"]).is_file()`；选择和渲染仍只产生一个 Follow 输出。

- [ ] **Step 5: 运行 Review、Graph 所有权和渲染回归**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_review_report.py 360-agent/tests/test_mcp_planning.py 360-agent/tests/test_discovery_review.py -v`  
Expected: PASS；`uep/src` 无 `agent360.review_report` import。

---

### Task 4: EVAL-001A / EVAL-001 标注规范与真实 Gold Set

**Files:**
- Modify: `uep/fixtures/benchmark/annotation_guide.md`
- Create during execution, not committed with source footage: `artifacts/dataset-validation/real_gold/reviewer-a.json`
- Create during execution, not committed with source footage: `artifacts/dataset-validation/real_gold/reviewer-b.json`
- Create during execution, not committed with source footage: `artifacts/dataset-validation/real_gold/adjudication.json`
- Create: `uep/benchmark/eval_001_real_gold_receipt.json`

**Interfaces:**
- Consumes: `BenchmarkManifest`、`EventAnnotation`、Task 2 的显式候选评价。
- Produces: 可复现的真实 Asset/Object/Track/Event/View/Shot 数据集和脱敏回执。

- [ ] **Step 1: 扩展标注指南**

增加以下定义和例子：

- Candidate relevance 只在 `(query_id, candidate_id)` 作用域内成立；未选择、未点击、未渲染不等于相关性 0。
- 相关性使用 0=不相关、1=可用、2=良好、3=优秀；0 分必须带 Task 2 的六个显式拒绝原因之一，并保留 reviewer 自由文本补充。
- Duplicate 只表示人工确认的重复内容，不由时间接近或同主体自动推断。
- View 标注主体完整率、切头/切人、遮挡、畸变、接缝和可接受视角。
- Shot 盲评分别记录技术缺陷和偏好；MOS 不与用户个人风格混成客观质量。
- 同一 query/candidate 的两名 reviewer 冲突必须保留，adjudication 记录最终决定与原因。
- 名义类别同时报告原始一致率、混淆分布和 Cohen's kappa；有序评分可报告加权 kappa、均值绝对差和原始分布。事件时间边界使用 temporal IoU 与起止偏差，不套用类别 kappa。小样本或类别不平衡导致 kappa 不可解释时明确报告，不设通用合格阈值。

- [ ] **Step 2: 冻结数据集构成**

至少覆盖：运动/静态、近距主体、双人/多主体、跨接缝、极区、遮挡后重现、弱光和无明显高光。每类同时包含正例与困难负例；DJI 与 Insta360 素材分别报告，不混成单一品牌结论。

- [ ] **Step 3: 双人独立标注并解决分歧**

两名 reviewer 不看对方结果完成独立标注。对事件边界、ObjectTrack 合并、重复候选、视角可接受性和 Shot MOS 计算一致率；未解决项保留 CONFLICTED，不进入需要确定真值的统计。

- [ ] **Step 4: 验证 Manifest 与 Schema**

Run: `.venv312/bin/python -m pytest uep/tests/test_evaluation.py uep/tests/test_schemas.py -v`  
Expected: PASS。再用 `BenchmarkManifest.model_validate` 校验脱敏后的 Manifest；真实原始批注文件只保存在授权数据目录。

- [ ] **Step 5: 写真实 Gold 回执**

回执至少记录素材数量、品牌、总时长、source hash、reviewer 匿名 ID、独立标注哈希、分歧数量、解决数量和覆盖分组。缺任一类必要真实素材时，EVAL-001 仍为 Blocked，并明确缺口。

---

### Task 5: ACTIVE-001 / EVAL-002 / COST-001 真实 VLM、A–E 与成本

**Files:**
- Modify only after provider selection: `360-agent/src/agent360/spatial/perception.py`
- Create provider adapter tests: `360-agent/tests/test_real_provider_contract.py`
- Create: `uep/benchmark/active_001_real_provider_receipt.json`
- Create: `uep/benchmark/eval_002_perception_receipt.json`
- Create: `uep/benchmark/cost_001_real_cost_receipt.json`

**Interfaces:**
- Consumes: `VLMTaskRouter`、`run_active_perception`、Task 4 Gold Set。
- Produces: 同一真实 model version 下 A/B/C/D/E 对照和真实成本报告。

执行输入不是可省略项：provider 名称、endpoint 或本地运行时、精确 model version、鉴权方式、素材授权范围、帧/音频权限、保留策略和撤销方式。缺少这些输入时不得选择测试 Provider 冒充完成。

- [ ] **Step 1: 为真实 Provider 写合同测试**

测试必须使用可重复的非生产假服务验证 HTTP/本地适配器行为：空证据不调用、未授权不上传原视频、超预算返回 BLOCKED、provider 错误返回 FAILED、成功结果保留 UNVERIFIED/INFERRED 与 evidence refs。测试断言不得包含真实密钥。

- [ ] **Step 2: 完成真实小样本烟雾任务**

在同一授权候选上运行 stop、request_more、abstain 三条路径。记录每次上传的证据类型、数量、哈希、模型版本、Token、费用和延迟。烟雾任务只证明 Provider 连通与合同，不证明语义质量。

- [ ] **Step 3: 执行空间感知 A–E**

使用同一 Gold Set、同一模型版本和固定分析 recipe：

```text
A Direct ERP
B Fixed multi-view
C Sensor recall + adaptive perspective
D Active perception + multi-frame VLM
E Spatial Graph multi-view fusion and object association, without Shot Planning
```

分别报告 Candidate Recall、Selected Precision、Spatial Accuracy、成本，以及运动/静态、近距、跨接缝、极区分组；同时给出等预算和等质量比较。

- [ ] **Step 4: 运行主动感知与成本单元回归**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_active_perception.py 360-agent/tests/test_cost.py 360-agent/tests/test_real_provider_contract.py -v`  
Expected: PASS；真实模型结果不得写入 mock 测试。

- [ ] **Step 5: 形成真实成本报告**

复用 `CostLedger.report`，按源素材小时报告 VLM 调用、Token、美元或其他实际币种、墙钟耗时和磁盘。另记录本地算力配置。若 VLM 相对低成本透视无显著收益，执行第 8 节停止条件，不用增加调用掩盖结果。

---

### Task 6: PERF-001 / PERF-002 / GPU-001 长素材与后端验收

**Files:**
- Create: `uep/benchmark/perf_001_real_10min_receipt.json`
- Create: `uep/benchmark/perf_002_real_1hour_receipt.json`
- Create when hardware is available: `uep/benchmark/gpu_001_backend_receipt.json`
- Reuse: `360-agent/src/agent360/runtime.py`、`360-agent/src/agent360/cost.py`

**Interfaces:**
- Consumes: 现有 `JobService.submit(..., mode="discovery")`、分段/恢复实现和真实授权素材。
- Produces: 冷/热缓存、分段恢复、内存/磁盘/调用/单位成本实测。

- [ ] **Step 1: 通过真实 Discovery 链运行 10 分钟素材**

使用以下现有 API，不用短片耗时外推：

```python
import os
import time
from pathlib import Path
from agent360.runtime import create_job_service

service = create_job_service(Path(os.environ["RUNTIME_DIR"]))
job = service.submit(
    os.environ["SOURCE_DIR"],
    "Find reviewable candidates without rendering unselected shots",
    mode="discovery",
)
while service.get_job(job.job_id).status in {"QUEUED", "RUNNING"}:
    time.sleep(2)
print(service.get_job(job.job_id).model_dump_json(by_alias=True, indent=2))
service.close()
```

冷运行使用全新 RUNTIME_DIR；热运行明确复用的 Graph/Viewport/缓存身份。macOS 可用 `/usr/bin/time -l` 记录进程峰值内存和墙钟时间。

- [ ] **Step 2: 记录冷/热分项**

报告源时长、分辨率、品牌、后端、采样计划、分析耗时、渲染耗时、总耗时、峰值内存、磁盘、候选数和选中后渲染数。冷/热输出帧或候选证据必须一致；性能提升不得来自偷偷减少分析范围。

- [ ] **Step 3: 运行 1 小时分段与取消恢复**

在真实 1 小时素材上分别验证正常完成、分析中取消、恢复和磁盘预算受限。恢复后不得重复拼接、重复扣费或重用错误 Graph Revision。记录单源小时成本，但不宣称所有硬件均有相同表现。

- [ ] **Step 4: 执行确定性输出回归**

Run: `.venv312/bin/python -m pytest 360-agent/tests/test_runtime.py 360-agent/tests/test_segmentation.py 360-agent/tests/test_budget.py 360-agent/tests/test_cost.py -v`  
Expected: PASS；长素材回执与测试结果分开保存。

- [ ] **Step 5: 可选后端对照**

有受支持 GPU 和原厂 Studio 时，固定素材、输出尺寸、FPS 和 Recipe，对照画质、吞吐、显存/内存和功耗。没有硬件时 GPU-001 保持 Blocked，但不阻塞 CPU 已满足的其他 Gate。

---

### Task 7: EVAL-003 Shot Planning A–E 与人工盲评

**Files:**
- Create during execution: `artifacts/dataset-validation/shot_blind_review/blind-manifest.json`
- Create: `uep/benchmark/eval_003_shot_planning_receipt.json`
- Reuse: `uep/src/uep/evaluation.py::evaluate_shot_planning_methods`

**Interfaces:**
- Consumes: Task 4 Gold Set、真实感知结果、Static/Follow/Reveal Shot Plans。
- Produces: 各方法 MOS、成对偏好、技术缺陷和分组结果。

- [ ] **Step 1: 生成盲评包**

A 固定中心视角、B 人工可接受/最佳视角、C 主体位置规则、D Shot Planning + Spatial Engine、E 多方案加用户选择。移除方法名、生成顺序和模型标识，随机化展示顺序，保留私有映射用于统计。

- [ ] **Step 2: 分离技术质量和偏好**

每名 reviewer 先记录黑帧、切头、遮挡、畸变、抖动、运动突兀等技术缺陷，再进行 MOS 1–5 和成对偏好。不得把个人喜欢 Reveal 直接写成 Follow 技术失败。

- [ ] **Step 3: 运行 Benchmark 统计**

Run: `.venv312/bin/python -m pytest uep/tests/test_evaluation.py -v`  
Expected: PASS。真实结果调用 `evaluate_shot_planning_methods`， pairwise comparisons 必须大于零，空 MOS 不得生成平均分。

- [ ] **Step 4: 分组报告**

按 Static/Follow/Reveal、16:9/9:16、运动/静态、近距、跨接缝和极区分别报告；保留每内容、每 reviewer 的原始评分，报告样本量、评分分布、平均值的置信区间、成对偏好和 reviewer 分歧，不只给总平均。P.910 仅作为常规重取景视频的方法参考；当前不是 HMD 360 测试，不直接套用 P.919，也不宣称完整标准合规。

- [ ] **Step 5: 决定是否保留自动生成**

如果多机位不能减少找镜头时间或盲评不优于低成本规则，则缩减自动生成，强化搜索、比较、手动定位和 Static/Follow，不扩展新运镜。

---

### Task 8: AGENT-001 / NLE-001 真实 Agent 与宿主验收

**Files:**
- Create: `artifacts/discovery/agent_001_global_codex_receipt.json`
- Create: `artifacts/discovery/nle_001_host_matrix_receipt.json`
- Modify after evidence: `docs/vidovo-external-blockers.md`

**Interfaces:**
- Consumes: Task 1 Skill 包、现有 MCP 和 UEP/NLE 工程。
- Produces: 全局 Codex 任务证据和指定应用版本的真实宿主矩阵。

- [ ] **Step 1: 用户授权后执行全局 Skill 安装**

全局目录写入必须在执行时获得用户明确授权。记录安装路径和文件哈希；项目内 `install-skill --destination ./artifacts/...` 仍只算项目内安装。

- [ ] **Step 2: 执行三条真实自然语言任务，每条三个独立 trial**

任务一：Discovery，只生成 Graph/候选/Review，不高渲全部候选。任务二：选择 Follow、改成 9:16、只渲染该镜头。任务三：只读回读冲突工程，确认 Agent 不在冲突时 apply。每个 trial 保存原始指令、工具调用、最终文件/工程状态、错误、耗时和人工结论。分别报告首次 trial 成功率、三个 trial 全部成功率和失败类型；单次成功不得写成稳定能力。评价最终 outcome，不只相信 Agent 的文字总结。

- [ ] **Step 3: 在真实 Premiere 和 Resolve 执行矩阵**

记录应用版本、OS、导入导出路径。逐项验证入出点、移动、删除、重取景、素材绑定保护；新增片段/轨道、转场和变速按合同验证支持、损耗或冲突。

- [ ] **Step 4: 验证失败保护**

故意构造无法映射的新增 clip、素材丢失和变速修改。宿主回读必须报告冲突；不得静默重连、覆盖或破坏其他 Shot。

- [ ] **Step 5: 更新外部阻塞证据**

只有真实全局 Codex 和真实宿主分别通过，才把 AGENT-001/NLE-001 改为 Done。单项失败时保留精确失败矩阵，不将整个产品描述为完全不兼容或完全兼容。

---

### Task 9: REL-001 / REL-002 安装、隐私、许可与发布边界

**Files:**
- Create: `artifacts/discovery/rel_001_release_receipt.json`
- Modify after evidence: `docs/vidovo-external-blockers.md`
- Modify after evidence: `docs/release-v1.5.0.md` or the next actual release document

**Interfaces:**
- Consumes: 长素材结果、真实依赖清单、隐私授权路径和许可结论。
- Produces: 可分发/不可分发结论、支持矩阵、升级与回滚输入。

- [ ] **Step 1: 全新环境安装**

在没有研发虚拟环境的目录创建 Python 3.12 环境，安装 `./uep[test]` 和 `./360-agent[test]`，运行 `vidovo version`、`vidovo doctor` 和全量测试。记录实际依赖和后端路径。

- [ ] **Step 2: 审核隐私与降级**

逐项验证无 VLM、未授权云、缺失 IMU、后端不可用、宿主未验证和磁盘预算不足时的用户可见状态。默认不上传原视频；撤销授权后新任务必须 BLOCKED 或本地降级。

- [ ] **Step 3: 完成分发许可决策**

对实际待发布 FFmpeg 二进制记录来源、版本、SHA-256、完整 configure flags、`--enable-gpl`/`--enable-nonfree` 状态、动态/静态链接和外部库，并保存对应源码与修改。对 INSV Studio GPL-3.0-or-later 后端分别形成书面结论。可选后端、用户自备后端、独立进程和捆绑分发不得混为同一许可结论；技术清单不替代负责人/法务批准。

- [ ] **Step 4: 运行发布回归**

Run: `.venv312/bin/python -m pytest uep/tests`  
Run: `.venv312/bin/python -m pytest 360-agent/tests`  
Expected: 全部 PASS，记录当次准确数量，不沿用 98/55 作为未来测试数量。

- [ ] **Step 5: 决定发布状态**

许可未决、独立安装失败或必需外部 Gate 未通过时，REL-001 保持 Blocked。REL-002 还需 USER-002 通过，并另行验证安装包升级和回滚。

---

### Task 10: DISC-003 / USER-001 五人专业 Discovery 封闭测试

**Files:**
- Create during execution: `artifacts/discovery/user-001/raw/{anonymous-user-id}.json`
- Create: `artifacts/discovery/user-001/summary-receipt.json`
- Reuse: `360-agent/src/agent360/discovery_metrics.py`

**Interfaces:**
- Consumes: Task 1–3 的可审查工作流、真实 VLM/Gold/性能/宿主必需 Gate。
- Produces: 首次任务完成率、找镜头时间、候选保留、修改、回原素材、信任和阻塞清单。

- [ ] **Step 1: 冻结测试任务和原始记录格式**

每名用户使用自己的授权素材完成三组任务，并先执行一次原有手动工作流作为 baseline：

```json
{
  "schema": "org.ovolab.vidovo.user-task-record/1",
  "anonymous_user_id": "user-01",
  "task_id": "find-follow-deliver",
  "baseline_manual_seconds": 0,
  "assisted_seconds": 0,
  "first_task_completed": false,
  "candidate_count": 0,
  "selected_count": 0,
  "modified_shot_ids": [],
  "returned_to_source_for_more": false,
  "trust_score": 1,
  "blocking_issues": []
}
```

执行时将零值替换为真实记录；不得把未执行任务写成零耗时成功。

任务分别为：找到指定主体/事件；比较并定点修改一个 Shot Plan；交付 MP4，并在宿主可用时执行一次受限回读/重取景。

- [ ] **Step 2: 招募与当前产品匹配的用户**

5 人均应是需要处理全景素材的专业或技术型创作者，不用大众小白反馈替代专业 Discovery 结论。记录其原工作流和素材类型，不收集不必要身份信息。

- [ ] **Step 3: 计算效率但不事后修改口径**

复用 `evaluate_discovery_efficiency`，报告每人和总体的时间节省、candidate retention、回原素材率和 trust。另列首选接受率、修改率和阻塞原因；候选数量本身不是成功指标。

- [ ] **Step 4: 分类问题**

将问题分为感知漏检、重复/废片、视角质量、推荐理由不可信、Review 操作、性能、工程互操作和安装/许可。每个问题关联原始任务记录和复现素材哈希。

- [ ] **Step 5: 只作工作流结论**

USER-001 可以证明主要阻塞和可修复问题，不能证明 PMF、付费或广泛留存。若核心任务无法完成，先修复并重复同类任务，不进入扩大测试。

---

### Task 11: USER-002 / DATA-001 预注册与商业决策

**Files:**
- Create: `docs/vidovo-v20-preregistered-validation.md`
- Create: `artifacts/discovery/user-002/gate-decision.json`
- Modify after decision: `docs/vidovo-roadmap-and-backlog.md`

**Interfaces:**
- Consumes: USER-001 原始记录和全部必需外部 Gate。
- Produces: Go / Hold / Stop、扩大测试最低标准和是否释放 DATA-001。

- [ ] **Step 1: 在扩大测试前冻结最低标准**

至少包含首次任务完成率、候选保留率、修改率、找到目标镜头时间、回原素材率、单位素材节省时间、重复使用率、真实付费转化和单位任务成本。数值由 USER-001 baseline、目标商业约束和干系人签字确定；不得测试后调低门槛。

- [ ] **Step 2: 作 Go / Hold / Stop 决策**

Go：必需工程 Gate 通过且预注册指标具有可达证据。Hold：外部依赖缺失或用户价值不稳定，只列解除条件。Stop：自动生成不节省时间或成本不可接受，保留搜索/比较/手动定位，停止扩运镜和自动成片。

- [ ] **Step 3: 决定是否释放 DATA-001**

只有用户明确授权后才设计 Graph → Plan → Render → 选择/修改 → 评价数据链。授权范围、撤回、删除、保留期限和偏好/客观质量分离必须先定义；未选候选仍不得自动作为负样本。

- [ ] **Step 4: 全量验证最终交付物**

Run: `.venv312/bin/python -m pytest uep/tests`  
Run: `.venv312/bin/python -m pytest 360-agent/tests`  
Expected: 全部 PASS。并核对所有外部回执、用户原始记录和版本状态一致。

- [ ] **Step 5: 更新路线而不篡改历史**

路线图追加本轮结论和证据链接。未通过项保持 Blocked；另立叙事粗剪、偏好学习或 V2.0 正式发布计划，不在本计划中顺带扩大实现。

## 5. 依赖与并行规则

可并行：

```text
AGENT-001A ───────────────┐
DISC-003A → EVAL-001A ────┼→ 后续用户验收
DISC-003B ────────────────┘
授权素材准备 → EVAL-001
Perf 素材准备与 Skill/Review 开发可并行
```

必须串行：

```text
EVAL-001 + ACTIVE-001 → EVAL-002 → EVAL-003
PERF-001 → PERF-002 → REL-001
AGENT-001A → 全局 AGENT-001
V1.5 必需外部 Gate → USER-001 → USER-002 → REL-002
USER-001 + 用户授权 → DATA-001
```

NLE-001 可与 VLM/性能验收并行，但不能用文件回读替代宿主结果。法务审查可提前开始，最终 REL-001 必须基于实际发布二进制和后端方案。

## 6. 后续独立 backlog，不进入本期承诺

| 候选项 | 启动条件 | 可借鉴材料 | 明确边界 |
|---|---|---|---|
| 章节化叙事粗剪 | 专业 Discovery 用户价值成立 | openstoryline、剪辑知识库 | 可选组装，不替代 Discovery |
| 对话/音乐/自由节奏 Skills | 有真实叙事粗剪需求 | 剪辑知识库 | 规则经 Gold Set 和盲评验证 |
| 场景化运镜模板库 | Static/Follow/Reveal 已验证 | 特效模板规划 | 不扩 Lead/Sweep，除非单独改合同 |
| 授权偏好学习 | DATA-001 和隐私合同完成 | DJI 长期规划 | 客观质量与偏好分离，可撤回 |
| 前期拍摄建议 | 后期镜头数据证明可复用 | AI 掌镜 PRD | 不直接控制硬件，另立安全合同 |
| 产品概念 Demo | 有真实端到端产物 | HomeMates 分镜 | 真实输出，不以生成画面冒充能力 |

## 7. 发布 Gate

### V1.5 外部工程 Gate 全部解除

- EVAL-001、ACTIVE-001、EVAL-002、COST-001。
- EVAL-003、DISC-003 的工程部分和真实 Benchmark。
- PERF-001、PERF-002、NLE-001、AGENT-001、REL-001。
- GPU-001 可按平台保持 P1/Blocked，但不得宣称对应 GPU 已验证。

### V2.0 商业验证准入

- USER-001 完成，关键阻塞已修复。
- USER-002 在扩大测试前冻结指标和样本范围。
- REL-001 许可、隐私、安装和支持矩阵完整。
- 真实复用和付费只能来自实际行为，不由访谈意愿替代。

## 8. 停止条件

- VLM 相对低成本透视无显著收益：限制模型调用，保留确定性 Discovery。
- Candidate Recall 低：补视觉覆盖，不用提高精选阈值掩盖漏检。
- 候选重复/废片使 Review 负担高于手动工作流：停止增加候选数量，先修召回和清洗。
- 多机位不能缩短找镜头时间：减少自动生成，强化搜索、比较和手动控制。
- 长素材成本不可接受：降低采样/分辨率或限制范围，并如实改变产品承诺。
- 宿主回读静默破坏：停止 apply，只保留只读冲突报告和单向 E1。
- 全局 Codex 未授权或未验证：保持项目内 Skill 声明，不宣称真实 Agent 验收通过。
- 许可未决：停止捆绑分发，不因源码可运行而默认具备发行权。
- USER-002 未达到预注册标准：按结果收缩产品，不事后修改验收线。

## 9. 最终验收命令与交付清单

每次研发任务完成后运行相关测试；M3 和 M5 运行：

```bash
.venv312/bin/python -m pytest uep/tests
.venv312/bin/python -m pytest 360-agent/tests
.venv312/bin/vidovo version
.venv312/bin/vidovo doctor
```

最终交付应包含：

1. 安装包内专业 Follow Skill 与主工作流引用。
2. 候选显式评价和拒绝原因统计。
3. 可读的 Shot Plan Review 与 MCP 选择/修改/渲染闭环。
4. 双人真实 Gold Set 回执、A–E 感知与 Shot 盲评回执。
5. 10 分钟/1 小时真实性能和成本回执。
6. 全局 Codex、真实 NLE、安装诊断和许可回执。
7. 五人原始任务记录、Discovery 效率报告和 USER-002 决策。
8. 所有未通过项仍在 `docs/vidovo-external-blockers.md` 中明确列出。
