import json
from pathlib import Path

import pytest
from jsonschema import Draft7Validator

from agent360.jobs import ArtifactRef, JobManifest

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "specs" / "task-result.schema.json").read_text(encoding="utf-8"))
FAMILY_SCHEMA = (ROOT.parents[1] / "ovo-lab" / "contracts" / "task-result.schema.json")


def _job(status="QUEUED", *, artifacts=None, receipts=None, stage="QUEUED", error=None):
    return JobManifest(
        job_id="job_task_result",
        source_directory="/tmp/source",
        task="test",
        status=status,
        current_stage=stage,
        error=error,
        artifacts=artifacts or [],
        receipt_refs=receipts or [],
    )


def _artifact():
    return ArtifactRef(
        artifact_id="reel", kind="mp4", status="AVAILABLE", uri="/tmp/reel.mp4",
    )


@pytest.mark.parametrize(
    ("job", "expected"),
    [
        (_job("QUEUED"), "running"),
        (_job("RUNNING", stage="ANALYZE"), "running"),
        (_job("DELIVERED", artifacts=[_artifact()]), "partial_result"),
        (_job("DELIVERED", receipts=["delivery.json"]), "partial_result"),
        (_job("DELIVERED"), "waiting_external"),
        (_job("PARTIAL", artifacts=[_artifact()]), "partial_result"),
        (_job("PARTIAL"), "unable_to_complete"),
        (_job("BLOCKED", artifacts=[_artifact()]), "waiting_external"),
        (_job("BLOCKED"), "waiting_external"),
        (_job("FAILED"), "unable_to_complete"),
        (_job("CANCELLED"), "unable_to_complete"),
        (_job("INTERRUPTED"), "unable_to_complete"),
    ],
)
def test_task_result_status_mapping_and_schema(job, expected):
    result = job.task_result()
    Draft7Validator(SCHEMA).validate(result)
    assert result["schema"] == "ovo.task-result/1"
    assert result["product"] == "vidovo"
    assert result["status"] == expected
    assert result["resume_ref"].endswith(f"vidovo job {job.job_id} --task-result")


def test_partial_result_is_business_acceptance_pending_not_missing_artifacts():
    result = _job("DELIVERED", artifacts=[_artifact()]).task_result()

    assert result["status"] == "partial_result"
    assert result["completed"] == ["已生成 mp4 工件（reel）"]
    assert result["missing_conditions"] == [{
        "code": "business_acceptance_pending",
        "detail": "工程交付已结束，成片质量和采用结果待验收。",
        "scope": "edit",
        "blocking": True,
    }]
    assert result["user_decision_required"] is False
    assert result["next_actions"][0]["requires_user"] is True


def test_interrupted_task_result_offers_recovery_without_a_user_decision():
    result = _job("INTERRUPTED", stage="INTERRUPTED", error="process_interrupted").task_result()

    assert result["status"] == "unable_to_complete"
    assert result["missing_conditions"][0]["code"] == "interrupted"
    assert result["next_actions"] == [{
        "kind": "command",
        "command": "vidovo job job_task_result --recover --action auto",
        "description": "先做恢复检查；可安全继续或进入局部修复。",
        "requires_user": False,
    }]
    assert result["user_decision_required"] is False


def test_local_task_result_schema_matches_the_family_contract():
    if not FAMILY_SCHEMA.is_file():
        pytest.skip("ovo-lab family checkout is not available")
    family = json.loads(FAMILY_SCHEMA.read_text(encoding="utf-8"))
    assert SCHEMA["required"] == family["required"]
    assert SCHEMA["properties"] == family["properties"]
