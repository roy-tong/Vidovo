import json
import time
from pathlib import Path

from agent360.jobs import ArtifactRef
from agent360.runtime import JobService


def test_job_persists_delivered_artifacts(tmp_path):
    def executor(job, workspace, cancelled, report):
        workspace.joinpath("result.txt").write_text("done")
        return {
            "status": "DELIVERED",
            "artifacts": [ArtifactRef(artifact_id="result", kind="text", uri=str(workspace / "result.txt"))],
            "receipt_refs": ["result.txt"],
        }

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "test")
    service.close()

    restored = JobService(tmp_path / "runtime", executor)
    delivered = restored.get_job(job.job_id)

    assert delivered.status == "DELIVERED"
    assert delivered.progress == 1
    assert restored.get_artifact(job.job_id, "result").uri.endswith("result.txt")


def test_cancel_requested_job_is_cooperative(tmp_path):
    def executor(job, workspace, cancelled, report):
        deadline = time.monotonic() + 5
        while not cancelled():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return {"status": "PARTIAL", "artifacts": []}

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "test")
    service.cancel_job(job.job_id)
    service.close()

    assert service.get_job(job.job_id).status == "CANCELLED"


def test_job_service_binds_job_model_budget_for_executor(tmp_path):
    from agent360.jobs import ResourceBudget
    from agent360.model_budget import current_model_call_budget

    observed = {}

    def executor(job, workspace, cancelled, report):
        budget = current_model_call_budget()
        observed["max_calls"] = budget.max_calls
        observed["acquired"] = budget.try_acquire()
        observed["calls"] = budget.calls
        return {"status": "DELIVERED"}

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit(
        str(tmp_path / "source"),
        "test",
        budget=ResourceBudget(max_model_calls=0),
    )
    service.close()

    assert service.get_job(job.job_id).status == "DELIVERED"
    assert observed == {"max_calls": 0, "acquired": False, "calls": 0}


def test_human_review_enriches_agent_pool_without_changing_unreviewed_recommendations(tmp_path):
    pool_paths = []

    def executor(job, workspace, cancelled, report):
        workspace.mkdir(parents=True, exist_ok=True)
        pool_path = workspace / "candidate_pool.json"
        pool_paths.append(pool_path)
        pool = {
            "schema": "uep.candidate-pool/1",
            "candidates": [
                {
                    "candidate_id": "recommended_rejected",
                    "status": "SELECTED",
                    "selection_kind": "INFERRED",
                },
                {
                    "candidate_id": "recommended_unreviewed",
                    "status": "SELECTED",
                    "selection_kind": "INFERRED",
                },
                {"candidate_id": "human_new_selection", "status": "UNVERIFIED"},
            ],
            "selected_highlights": [],
            "selection_status": "IN_PROGRESS",
        }
        pool_path.write_text(json.dumps(pool), encoding="utf-8")
        return {
            "status": "DELIVERED",
            "artifacts": [
                ArtifactRef(
                    artifact_id="dji_pool",
                    kind="candidate_pool",
                    uri=str(pool_path),
                    status="AVAILABLE",
                )
            ],
        }

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "test", mode="discovery")
    service.close()
    pool_path = pool_paths[0]

    reviewed = service.review_candidates(
        job.job_id,
        {"recommended_rejected": "REJECTED", "human_new_selection": "SELECTED"},
    )

    by_id = {candidate["candidate_id"]: candidate for candidate in reviewed["candidates"]}
    assert by_id["recommended_rejected"]["review_kind"] == "HUMAN_VERIFIED"
    assert by_id["recommended_rejected"]["selection_kind"] == "INFERRED"
    assert by_id["human_new_selection"]["review_kind"] == "HUMAN_VERIFIED"
    assert by_id["human_new_selection"]["selection_kind"] == "HUMAN_VERIFIED"
    assert by_id["recommended_unreviewed"]["selection_kind"] == "INFERRED"
    assert "review_kind" not in by_id["recommended_unreviewed"]
    highlights = {candidate["candidate_id"]: candidate for candidate in reviewed["selected_highlights"]}
    assert highlights["human_new_selection"]["selection_kind"] == "HUMAN_VERIFIED"
    assert highlights["recommended_unreviewed"]["selection_kind"] == "INFERRED"
    persisted = json.loads(pool_path.read_text(encoding="utf-8"))
    assert reviewed["render_status"] == "NOT_REQUESTED"
    reviewed.pop("render_status")
    assert persisted == reviewed


def test_edit_review_delegates_to_versioned_pipeline(tmp_path, monkeypatch):
    def executor(job, workspace, cancelled, report):
        return {"status": "DELIVERED", "artifacts": []}

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "edit")
    service.close()
    expected = {
        "status": "DELIVERED",
        "render_status": "DELIVERED",
        "project_version": 2,
        "selected_candidate_ids": ["candidate_b"],
        "shots": [{"candidate_id": "candidate_b"}],
    }
    calls = []

    def review(job_arg, workspace, decisions):
        calls.append((job_arg.job_id, workspace, decisions))
        return expected

    monkeypatch.setattr("agent360.review_pipeline.apply_candidate_review", review)
    result = service.review_candidates(job.job_id, {"candidate_b": "SELECTED"})

    assert result == expected
    assert calls == [
        (job.job_id, tmp_path / "runtime" / job.job_id, {"candidate_b": "SELECTED"})
    ]


def test_failed_edit_review_does_not_mark_active_job_reviewed(tmp_path, monkeypatch):
    def executor(job, workspace, cancelled, report):
        return {"status": "DELIVERED", "artifacts": []}

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "edit")
    service.close()
    before = service.get_job(job.job_id).model_dump(mode="json", by_alias=True)
    monkeypatch.setattr(
        "agent360.review_pipeline.apply_candidate_review",
        lambda *args: {"status": "PARTIAL", "error": "injected"},
    )

    result = service.review_candidates(job.job_id, {"candidate_b": "SELECTED"})

    assert result["status"] == "PARTIAL"
    assert service.get_job(job.job_id).model_dump(mode="json", by_alias=True) == before
