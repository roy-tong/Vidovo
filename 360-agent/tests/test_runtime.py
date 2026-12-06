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
