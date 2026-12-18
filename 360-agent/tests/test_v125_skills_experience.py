"""VID-179 / VID-180: skill utilization review and the local editing-experience record."""
from __future__ import annotations

import json
from pathlib import Path

from agent360.editing_skills.registry import CODE_SKILL_MAP, EditingSkillRegistry, retirement_candidates, skill_utilization
from agent360.experience import experience_summary, read_editing_experience, record_editing_experience


def test_retirement_review_needs_enough_reports_and_never_auto_retires() -> None:
    few = [{"all_error_codes": ["E02"]}] * 2
    assert retirement_candidates(few)["status"] == "insufficient_evidence"
    reports = [{"all_error_codes": ["E02"]}] * 5
    review = retirement_candidates(reports)
    assert review["status"] == "review_ready"
    assert review["utilization"]["cinematography/composition"]["attributed_findings"] == 5
    assert "cinematography/composition" not in review["candidates"]
    assert "rhythm/visual-rhythm" in review["candidates"]
    assert "not to remove it" in review["boundary"]


def test_utilization_counts_each_code_once_per_report() -> None:
    reports = [{"all_error_codes": ["E03", "E04", "E17"]}, {"all_error_codes": ["E04"]}]
    counts = skill_utilization(reports)
    assert counts["cinematography/camera-motion"]["attributed_findings"] == 3
    assert counts["cinematography/camera-motion"]["reports_with_finding"] == 2
    assert "E17" not in CODE_SKILL_MAP  # provenance guard has no owning skill


def test_editing_experience_is_local_immutable_and_descriptive(tmp_path: Path) -> None:
    result = {
        "version_id": "v2", "parent_version_id": "v1",
        "revision_plan": {"steps": [{"kind": "reframe"}, {"kind": "trim"}]},
        "rework_outcome": {"outcome": "improved"}, "film_critic_verdict": "PASS_WITH_GAP",
        "film_critic_mos9": 3.9, "dirty_shot_ids": ["s1"],
    }
    row = record_editing_experience(tmp_path, result, instruction="tighten the opening")
    assert record_editing_experience(tmp_path, result) == row  # idempotent on version id
    assert len(read_editing_experience(tmp_path)) == 1
    summary = experience_summary(tmp_path)
    assert summary["status"] == "recorded"
    assert summary["by_rework_outcome"] == {"improved": 1}
    assert summary["by_revision_kind"] == {"reframe": 1, "trim": 1}
    assert "never applied" in summary["boundary"]
    assert experience_summary(tmp_path / "elsewhere")["status"] == "empty"


def test_each_editing_skill_exposes_verifiable_decision_policy() -> None:
    registry = EditingSkillRegistry.load_default()
    policies = [registry.decision_policy(skill.skill_id) for skill in registry.all_skills]
    assert len(policies) == 31
    assert all(policy["applicability"] and policy["trigger"] and policy["constraints"] for policy in policies)
    assert all(policy["exceptions"] and policy["expected_benefit"] and policy["evaluation"] for policy in policies)
    hard = registry.decision_policy("cinematography/panoramic-reframing")
    soft = registry.decision_policy("cinematography/camera-motion")
    assert hard["status"] == "DEFAULT_ENABLED"
    assert soft["status"] == "EXPERIMENTAL"
    ablated = registry.with_ablation(disabled_skill_ids=["cinematography/camera-motion"])
    assert ablated.decision_policy("cinematography/camera-motion")["status"] == "DISABLED_FOR_ABLATION"
