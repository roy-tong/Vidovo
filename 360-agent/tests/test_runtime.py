import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agent360.jobs import ArtifactRef, JobManifest
from agent360.runtime import JobService


def _persist_running_job(storage, tmp_path, *, job_id="job_interrupted", pid=999999,
                          source=True, project_path=None, mode="edit"):
    source_dir = tmp_path / "source"
    if source:
        source_dir.mkdir(exist_ok=True)
    job = JobManifest(
        job_id=job_id, source_directory=str(source_dir), task="test",
        status="RUNNING", current_stage="RENDER", mode=mode,
    )
    if project_path:
        job.stage_refs["project_path"] = str(project_path)
    directory = storage / job_id
    directory.mkdir(parents=True)
    (directory / "job.json").write_text(
        job.model_dump_json(by_alias=True, indent=2), encoding="utf-8")
    (directory / "runner.json").write_text(json.dumps({"pid": pid}), encoding="utf-8")
    return job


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


def test_job_events_share_trace_and_use_attempt_when_supported(tmp_path, monkeypatch):
    pytest.importorskip("ovo_telemetry", reason="shared telemetry SDK is not installed")
    from ovo_telemetry import TelemetryClient
    import agent360.telemetry as telemetry

    client = TelemetryClient("vidovo", "1.9.3", home=str(tmp_path / "telemetry"),
                             auto_flush=False)
    if hasattr(telemetry, "_TELEMETRY"):
        monkeypatch.setattr(telemetry._TELEMETRY, "_client", client)
    else:
        monkeypatch.setattr(telemetry, "_CLIENT", client)

    def executor(job, workspace, cancelled, report):
        return {"status": "DELIVERED"}

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "test")
    service.close()
    rows = [row["payload"] for row in client.outbox.inspect(
        limit=50, include_acked=True)]
    job_events = [row for row in rows
                  if (row.get("identity") or {}).get("task_id") == job.job_id
                  and row.get("event_type") != "job.submitted"]
    assert job_events
    assert len({row["identity"]["trace_id"] for row in job_events}) == 1
    attempts = {row["identity"].get("attempt_id") for row in job_events}
    if hasattr(client, "attempt"):
        assert len(attempts) == 1 and None not in attempts
    else:
        assert attempts == {None}
    assert service.get_job(job.job_id).status == "DELIVERED"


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


def test_dead_running_job_becomes_interrupted_and_can_resume(tmp_path):
    def executor(job, workspace, cancelled, report):
        return {"status": "DELIVERED", "artifacts": []}

    storage = tmp_path / "runtime"
    _persist_running_job(storage, tmp_path)
    service = JobService(storage, executor)
    interrupted = service.get_job("job_interrupted")
    assert interrupted.status == "INTERRUPTED"
    assert interrupted.stage_refs["previous_stage"] == "RENDER"
    check = service.recovery_check("job_interrupted")
    assert check["can_resume"] is True
    assert check["recommended_action"] == "resume"
    result = service.recover_job("job_interrupted", "resume")
    assert result["action"] == "resume"
    deadline = time.monotonic() + 5
    terminal = {"DELIVERED", "PARTIAL", "FAILED", "CANCELLED", "BLOCKED"}
    while service.get_job("job_interrupted").status not in terminal and time.monotonic() < deadline:
        time.sleep(0.01)
    assert service.get_job("job_interrupted").status == "DELIVERED"
    service.close()


def test_live_runner_keeps_the_job_running(tmp_path):
    def executor(job, workspace, cancelled, report):
        return {"status": "DELIVERED", "artifacts": []}

    storage = tmp_path / "runtime"
    _persist_running_job(storage, tmp_path, job_id="job_live", pid=os.getpid())
    service = JobService(storage, executor)
    assert service.get_job("job_live").status == "RUNNING"
    assert service.recovery_check("job_live")["owner_alive"] is True
    service.close()


def test_recovery_marks_a_saved_project_repair_ready(tmp_path, monkeypatch):
    def executor(job, workspace, cancelled, report):
        return {"status": "DELIVERED", "artifacts": []}

    class FakeProject:
        @classmethod
        def open(cls, path):
            return cls()

        def read_extension(self, namespace, name):
            return {"shot_results": [
                {"shot_id": "shot_1", "render_status": "FAILED"},
                {"shot_id": "shot_2", "render_status": "DONE"},
            ]}

    monkeypatch.setattr("uep.project.UEPProject.open", FakeProject.open)
    project_path = tmp_path / "project.uep"
    project_path.write_text("{}", encoding="utf-8")
    storage = tmp_path / "runtime"
    _persist_running_job(storage, tmp_path, job_id="job_repair", project_path=project_path)
    service = JobService(storage, executor)
    check = service.recovery_check("job_repair")
    assert check["can_repair"] is True
    assert check["failed_shots"] == ["shot_1"]
    result = service.recover_job("job_repair", "auto")
    assert result["action"] == "repair"
    assert service.get_job("job_repair").status == "PARTIAL"
    assert service.get_job("job_repair").current_stage == "RECOVERY_REPAIR"
    service.close()


def test_recovery_blocks_when_neither_source_nor_project_exists(tmp_path):
    def executor(job, workspace, cancelled, report):
        return {"status": "DELIVERED", "artifacts": []}

    storage = tmp_path / "runtime"
    _persist_running_job(storage, tmp_path, job_id="job_blocked", source=False)
    service = JobService(storage, executor)
    result = service.recover_job("job_blocked", "auto")
    assert result["action"] == "blocked"
    assert service.get_job("job_blocked").status == "BLOCKED"
    service.close()


def test_interrupted_task_result_names_the_recovery_command(tmp_path):
    job = JobManifest(job_id="job_task", source_directory=str(tmp_path),
                      task="test", status="INTERRUPTED", current_stage="INTERRUPTED",
                      error="process_interrupted")
    result = job.task_result()
    assert result["status"] == "unable_to_complete"
    assert result["next_actions"][0]["command"].endswith("--recover --action auto")


def _persist_job(storage, tmp_path, *, job_id, status="DELIVERED", reviewed=True,
                 mode="edit", project_name=None):
    job = JobManifest(
        job_id=job_id, source_directory=str(tmp_path / "source"), task="test",
        status=status, current_stage=status, mode=mode,
    )
    if reviewed:
        job.stage_refs["reviewed"] = "true"
    if project_name:
        project = tmp_path / f"{project_name}.uep"
        project.write_text("{}", encoding="utf-8")
        job.stage_refs["project_path"] = str(project)
    directory = storage / job_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "job.json").write_text(
        job.model_dump_json(by_alias=True, indent=2), encoding="utf-8")
    return job


def _candidate(action, *, selected=True, status="HUMAN_VERIFIED"):
    return {"plan": {"camera_action": action, "status": status}, "selected": selected}


def _fake_projects(monkeypatch, projects):
    class FakeProject:
        def __init__(self, candidates):
            self.candidates = candidates

        @classmethod
        def open(cls, path):
            return cls(projects[str(path)])

        def read_extension(self, namespace, name):
            return {"candidates": self.candidates}

    monkeypatch.setattr("uep.project.UEPProject.open", FakeProject.open)


def _service(tmp_path):
    return JobService(tmp_path / "runtime", lambda *args: {"status": "DELIVERED"})


def test_learn_camera_requires_two_reviewed_delivered_jobs_and_named_owner(tmp_path):
    service = _service(tmp_path)
    _persist_job(service.storage_root, tmp_path, job_id="job_a", project_name="a")
    _persist_job(service.storage_root, tmp_path, job_id="job_b", project_name="b",
                 reviewed=False)

    with pytest.raises(ValueError, match="at least two"):
        service.learn_camera_preference(["job_a"], "editor")
    with pytest.raises(ValueError, match="named owner"):
        service.learn_camera_preference(["job_a", "job_b"], " ")
    with pytest.raises(ValueError, match="requires a delivered, reviewed edit"):
        service.learn_camera_preference(["job_b", "job_a"], "editor")
    service.close()


def test_learn_camera_counts_only_selected_human_verified_single_action_jobs(tmp_path, monkeypatch):
    service = _service(tmp_path)
    projects = {}
    for job_id, candidates in {
        "job_a": [_candidate("Follow"), _candidate("Static", selected=False)],
        "job_b": [_candidate("Follow", status="INFERRED")],
        "job_c": [_candidate("Follow"), _candidate("Reveal")],
        "job_d": [_candidate("Static")],
    }.items():
        _persist_job(service.storage_root, tmp_path, job_id=job_id, project_name=job_id)
        projects[str(tmp_path / f"{job_id}.uep")] = candidates
    _fake_projects(monkeypatch, projects)

    result = service.learn_camera_preference(
        ["job_a", "job_b", "job_c", "job_d"], "editor")
    assert result["owner"] == "editor"
    assert result["camera_action"] is None
    assert result["examples"] == [
        {"job_id": "job_a", "camera_action": "Follow"},
        {"job_id": "job_d", "camera_action": "Static"},
    ]

    # A second Follow vote gives Follow a strict lead; the mixed job still contributes nothing.
    _persist_job(service.storage_root, tmp_path, job_id="job_e", project_name="job_e")
    projects[str(tmp_path / "job_e.uep")] = [_candidate("Follow")]
    result = service.learn_camera_preference(
        ["job_a", "job_b", "job_c", "job_d", "job_e"], "editor")
    assert result["camera_action"] == "Follow"
    assert result["examples"] == [
        {"job_id": "job_a", "camera_action": "Follow"},
        {"job_id": "job_d", "camera_action": "Static"},
        {"job_id": "job_e", "camera_action": "Follow"},
    ]
    service.close()


def test_learn_camera_requires_a_strict_lead_between_actions(tmp_path, monkeypatch):
    service = _service(tmp_path)
    projects = {}
    for job_id, action in {
        "job_follow_1": "Follow", "job_follow_2": "Follow",
        "job_static_1": "Static", "job_static_2": "Static",
    }.items():
        _persist_job(service.storage_root, tmp_path, job_id=job_id, project_name=job_id)
        projects[str(tmp_path / f"{job_id}.uep")] = [_candidate(action)]
    _fake_projects(monkeypatch, projects)

    result = service.learn_camera_preference(
        ["job_follow_1", "job_follow_2", "job_static_1", "job_static_2"], "editor")
    assert result["camera_action"] is None
    service.close()


def test_learn_camera_rejects_non_edit_or_missing_project_jobs(tmp_path):
    service = _service(tmp_path)
    _persist_job(service.storage_root, tmp_path, job_id="job_discovery", mode="discovery",
                 project_name="d")
    _persist_job(service.storage_root, tmp_path, job_id="job_no_project")
    with pytest.raises(ValueError, match="requires a delivered, reviewed edit"):
        service.learn_camera_preference(["job_discovery", "job_no_project"], "editor")
    service.close()


def test_a_really_killed_runner_is_detected_on_next_service_start(tmp_path):
    storage = tmp_path / "runtime"
    job = JobManifest(
        job_id="job_killed", source_directory=str(tmp_path), task="test",
        status="RUNNING", current_stage="RENDER",
    )
    directory = storage / "job_killed"
    directory.mkdir(parents=True)
    (directory / "job.json").write_text(
        job.model_dump_json(by_alias=True, indent=2), encoding="utf-8")
    script = (
        "import json, os, pathlib, time; "
        f"path = pathlib.Path({str(directory)!r}); "
        "path.joinpath('runner.json').write_text(json.dumps({'pid': os.getpid()})); "
        "time.sleep(60)"
    )
    process = subprocess.Popen([sys.executable, "-c", script])
    runner = directory / "runner.json"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            json.loads(runner.read_text(encoding="utf-8"))
            break
        except (FileNotFoundError, json.JSONDecodeError):
            time.sleep(0.01)
    else:
        process.kill()
        process.wait(timeout=5)
        raise AssertionError("child runner did not publish its PID")
    process.kill()
    process.wait(timeout=5)

    service = JobService(storage, lambda *args: {"status": "DELIVERED"})
    interrupted = service.get_job("job_killed")
    assert interrupted.status == "INTERRUPTED"
    assert interrupted.stage_refs["previous_stage"] == "RENDER"
    assert service.recovery_check("job_killed")["can_resume"] is True
    service.close()


def test_pid_reuse_with_a_different_start_marker_is_interrupted(tmp_path):
    def executor(job, workspace, cancelled, report):
        return {"status": "DELIVERED", "artifacts": []}

    storage = tmp_path / "runtime"
    _persist_running_job(storage, tmp_path, job_id="job_reused_pid", pid=os.getpid())
    runner = storage / "job_reused_pid" / "runner.json"
    document = json.loads(runner.read_text(encoding="utf-8"))
    document["process_start"] = "a different process start time"
    runner.write_text(json.dumps(document), encoding="utf-8")
    service = JobService(storage, executor)
    assert service.get_job("job_reused_pid").status == "INTERRUPTED"
    service.close()


def test_job_write_keeps_the_previous_file_when_replace_fails(tmp_path, monkeypatch):
    service = JobService(tmp_path / "runtime", lambda *args: {"status": "DELIVERED"})
    job = JobManifest(job_id="job_atomic", source_directory=str(tmp_path), task="test")
    service._write(job)
    target = tmp_path / "runtime" / "job_atomic" / "job.json"
    before = target.read_text(encoding="utf-8")

    import agent360.runtime as runtime_module
    original_replace = runtime_module.os.replace

    def fail_replace(source, destination):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(runtime_module.os, "replace", fail_replace)
    job.status = "RUNNING"
    with __import__("pytest").raises(OSError):
        service._write(job)
    assert target.read_text(encoding="utf-8") == before
    assert not list((tmp_path / "runtime" / "job_atomic").glob(".job.json.*.tmp"))
    monkeypatch.setattr(runtime_module.os, "replace", original_replace)
    service.close()


def test_killed_render_process_resumes_without_losing_partial_output(tmp_path):
    storage = tmp_path / "runtime"
    script = r"""
import sys, time
from pathlib import Path
from agent360.jobs import ArtifactRef
from agent360.runtime import JobService
root = Path(sys.argv[1])
def executor(job, workspace, cancelled, report):
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "partial.mp4").write_bytes(b"partial-render")
    report("RENDER", 0.5)
    time.sleep(60)
    return {"status": "DELIVERED", "artifacts": [
        ArtifactRef(artifact_id="reel", kind="mp4", uri=str(workspace / "partial.mp4"))]}
service = JobService(root, executor)
source = root / "source"
source.mkdir(parents=True, exist_ok=True)
job = service.submit(str(source), "render")
print(job.job_id, flush=True)
time.sleep(60)
"""
    process = subprocess.Popen([sys.executable, "-c", script, str(storage)],
                               stdout=subprocess.PIPE, text=True)
    job_id = process.stdout.readline().strip()
    assert job_id
    partial = storage / job_id / "partial.mp4"
    deadline = time.monotonic() + 10
    while (not partial.is_file() or json.loads((storage / job_id / "job.json").read_text())
           .get("status") != "RUNNING") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert partial.read_bytes() == b"partial-render"
    process.kill()
    process.wait(timeout=5)

    def fast_executor(job, workspace, cancelled, report):
        return {"status": "DELIVERED", "artifacts": [
            ArtifactRef(artifact_id="reel", kind="mp4", uri=str(workspace / "partial.mp4"))]}

    service = JobService(storage, fast_executor)
    interrupted = service.get_job(job_id)
    assert interrupted.status == "INTERRUPTED"
    result = service.recover_job(job_id, "resume")
    assert result["action"] == "resume"
    deadline = time.monotonic() + 10
    while service.get_job(job_id).status not in {"DELIVERED", "PARTIAL", "FAILED", "BLOCKED"}             and time.monotonic() < deadline:
        time.sleep(0.01)
    assert service.get_job(job_id).status == "DELIVERED"
    assert partial.read_bytes() == b"partial-render"
    service.close()


def test_cancel_from_another_process_is_seen_by_the_runner(tmp_path):
    import threading

    started = threading.Event()
    observed = {}

    def executor(job, workspace, cancelled, report):
        started.set()
        deadline = time.monotonic() + 8
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(0.02)
        observed["cancelled"] = cancelled()
        return {"status": "PARTIAL", "artifacts": []}

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "test")
    assert started.wait(5)
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "from agent360.runtime import JobService\n"
        "service = JobService(Path(sys.argv[1]), lambda *a: {'status': 'PARTIAL'})\n"
        "service.cancel_job(sys.argv[2])\n"
        "service.close()\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src") + os.pathsep + env.get(
        "PYTHONPATH", "")
    completed = subprocess.run([sys.executable, "-c", script, str(tmp_path / "runtime"), job.job_id],
                               capture_output=True, text=True, env=env, timeout=20)
    assert completed.returncode == 0, completed.stderr
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        current = service.get_job(job.job_id)
        if current.status == "CANCELLED":
            break
        time.sleep(0.05)
    service.close()
    assert observed.get("cancelled") is True
    assert service.get_job(job.job_id).status == "CANCELLED"


def test_executor_cannot_complete_a_job_with_an_unknown_status(tmp_path):
    def executor(job, workspace, cancelled, report):
        return {"status": "FAILED"}

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "test")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        current = service.get_job(job.job_id)
        if current.status in ("DELIVERED", "PARTIAL", "FAILED"):
            break
        time.sleep(0.02)
    service.close()
    assert service.get_job(job.job_id).status == "FAILED"
    assert "invalid result status" in (service.get_job(job.job_id).error or "")


def test_unknown_executor_status_is_not_mapped_to_delivered(tmp_path):
    def executor(job, workspace, cancelled, report):
        return {"status": "TELEPORTED"}

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "test")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        current = service.get_job(job.job_id)
        if current.status in ("DELIVERED", "PARTIAL", "FAILED"):
            break
        time.sleep(0.02)
    service.close()
    assert service.get_job(job.job_id).status == "FAILED"


def test_cas_conflict_preserves_manifest_on_disk(tmp_path):
    from agent360.job_store import JobConflict

    service = _service(tmp_path)
    job = _persist_job(service.storage_root, tmp_path, job_id="job_cas", status="QUEUED")
    service.store.upsert(job.job_id, status="QUEUED", cancel_requested=False,
                         current_stage="QUEUED", progress=0.0)
    # Bump revision to 2 in store.
    service.store.upsert(job.job_id, status="RUNNING", cancel_requested=False,
                         current_stage="INSPECT", progress=0.1)
    stale = JobManifest.model_validate_json(
        (service.storage_root / job.job_id / "job.json").read_text(encoding="utf-8"))
    stale.status = "DELIVERED"
    with pytest.raises(JobConflict):
        service._write(stale, expected_revision=1)
    on_disk = JobManifest.model_validate_json(
        (service.storage_root / job.job_id / "job.json").read_text(encoding="utf-8"))
    assert on_disk.status == "QUEUED"
    service.close()


def test_lease_reclaims_when_pid_start_marker_differs(tmp_path):
    service = _service(tmp_path)
    job = _persist_job(service.storage_root, tmp_path, job_id="job_pid_reuse", status="RUNNING")
    service.store.upsert(job.job_id, status="RUNNING", cancel_requested=False,
                         current_stage="RENDER", progress=0.5)
    # Simulate an old process holding the lease with current PID but stale start marker.
    acquired = service.store.acquire_lease(
        job.job_id, owner="stale-runner", pid=os.getpid(),
        start_marker="Thu Jan  1 00:00:00 1970", ttl_seconds=600.0)
    assert acquired is True
    # A new runner with the real start marker must be able to reclaim despite PID collision.
    reclaimed = service.store.acquire_lease(
        job.job_id, owner="fresh-runner", pid=os.getpid(),
        start_marker=service._process_start_marker(os.getpid()), ttl_seconds=600.0)
    assert reclaimed is True
    assert service.store.lease_owner(job.job_id)["owner"] == "fresh-runner"
    service.close()
