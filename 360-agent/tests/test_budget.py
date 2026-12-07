import pytest

from agent360.jobs import JobManifest, OutputTarget, ResourceBudget


def _job(budget):
    return JobManifest(
        job_id="job_budget",
        source_directory="/tmp/source",
        task="test",
        output=OutputTarget(),
        budget=budget,
    )


def test_analysis_and_render_budgets_are_stage_scoped(tmp_path):
    from agent360.job_executor import check_budget

    with pytest.raises(TimeoutError, match="analysis"):
        check_budget(_job(ResourceBudget(max_analysis_seconds=1)), tmp_path, "DISCOVER", 2)
    check_budget(_job(ResourceBudget(max_analysis_seconds=1)), tmp_path, "RENDER", 2)
    with pytest.raises(TimeoutError, match="render"):
        check_budget(_job(ResourceBudget(max_render_seconds=1)), tmp_path, "RENDER", 2)


def test_disk_budget_counts_the_job_workspace_only(tmp_path):
    from agent360.job_executor import check_budget

    (tmp_path / "payload.bin").write_bytes(b"12345")
    outside = tmp_path.parent / "outside.bin"
    outside.write_bytes(b"123456789")
    try:
        with pytest.raises(ValueError, match="disk"):
            check_budget(_job(ResourceBudget(max_disk_bytes=4)), tmp_path, "RENDER", 0)
        check_budget(_job(ResourceBudget(max_disk_bytes=5)), tmp_path, "RENDER", 0)
    finally:
        outside.unlink()


def test_model_call_budget_atomically_pre_acquires_across_threads():
    from concurrent.futures import ThreadPoolExecutor

    from agent360.cost import ModelCallBudget

    budget = ModelCallBudget(7)
    with ThreadPoolExecutor(max_workers=16) as executor:
        acquired = list(executor.map(lambda _: budget.try_acquire(), range(64)))

    assert sum(acquired) == 7
    assert budget.calls == 7
    assert budget.remaining == 0
    assert budget.try_acquire() is False
    assert budget.calls == 7


def test_job_factory_shares_max_model_calls_with_vlm_and_active_perception():
    from agent360.model_budget import model_call_budget_for_job
    from agent360.spatial.active import ActivePerceptionDecision, ActivePerceptionTask, run_active_perception
    from uep.vlm import VLMJudgment, VLMTask, VLMTaskRouter

    class Provider:
        name = "local-fixture"
        execution_location = "local"

        def __init__(self):
            self.calls = 0

        def analyze(self, task, evidence=None):
            self.calls += 1
            if evidence is not None:
                return ActivePerceptionDecision(action="stop", confidence=1)
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
            )

    provider = Provider()
    budget = model_call_budget_for_job(_job(ResourceBudget(max_model_calls=1)))
    router = VLMTaskRouter(provider=provider, model_call_budget=budget)
    vlm_task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
    )
    active_task = ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=["proxy.jpg"],
    )

    assert router.analyze(vlm_task).status == "UNVERIFIED"
    result = run_active_perception(provider, active_task, lambda request: [], model_call_budget=budget)

    assert result.status == "BLOCKED"
    assert result.iterations == 0
    assert provider.calls == 1
    assert budget.calls == 1


def test_job_bound_budget_is_consumed_by_default_runtime_wrappers():
    from agent360.model_budget import bind_model_call_budget
    from agent360.perception_runtime import analyze_with_job_budget, run_active_with_job_budget
    from agent360.spatial.active import ActivePerceptionDecision, ActivePerceptionTask
    from uep.vlm import ModelCallBudget, VLMJudgment, VLMTask

    class Provider:
        name = "local-fixture"
        execution_location = "local"

        def __init__(self):
            self.calls = 0

        def analyze(self, task, evidence=None):
            self.calls += 1
            if evidence is not None:
                return ActivePerceptionDecision(action="stop", confidence=1)
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
            )

    provider = Provider()
    vlm_task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
    )
    active_task = ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=["proxy.jpg"],
    )

    with bind_model_call_budget(ModelCallBudget(0)):
        assert analyze_with_job_budget(vlm_task, provider).status == "BLOCKED"
        assert run_active_with_job_budget(provider, active_task, lambda request: []).status == "BLOCKED"

    assert provider.calls == 0


def test_job_executor_invocation_uses_shared_zero_budget_wrappers(tmp_path):
    from agent360.jobs import ResourceBudget
    from agent360.perception_runtime import analyze_with_job_budget, run_active_with_job_budget
    from agent360.runtime import JobService
    from agent360.spatial.active import ActivePerceptionDecision, ActivePerceptionTask
    from uep.vlm import VLMJudgment, VLMTask

    class Provider:
        name = "local-fixture"
        execution_location = "local"

        def __init__(self):
            self.calls = 0

        def analyze(self, task, evidence=None):
            self.calls += 1
            if evidence is not None:
                return ActivePerceptionDecision(action="stop", confidence=1)
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
            )

    provider = Provider()
    observed = {}

    def executor(job, workspace, cancelled, report):
        vlm_task = VLMTask(
            task_type="event_semantics",
            candidate_id="candidate_001",
            asset_id="asset_001",
            source_range_ns=[0, 1],
            evidence_refs=["proxy.jpg"],
        )
        active_task = ActivePerceptionTask(
            candidate_id="candidate_001",
            asset_id="asset_001",
            evidence_refs=["proxy.jpg"],
        )
        observed["vlm"] = analyze_with_job_budget(vlm_task, provider).status
        observed["active"] = run_active_with_job_budget(
            provider,
            active_task,
            lambda request: [],
        ).status
        return {"status": "DELIVERED"}

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit(
        str(tmp_path / "source"),
        "test",
        budget=ResourceBudget(max_model_calls=0),
    )
    service.close()

    assert service.get_job(job.job_id).status == "DELIVERED"
    assert observed == {"vlm": "BLOCKED", "active": "BLOCKED"}
    assert provider.calls == 0


def test_cloud_active_wrapper_requires_and_writes_audit(tmp_path):
    from agent360.model_budget import bind_model_call_budget
    from agent360.perception_runtime import run_active_with_job_budget
    from agent360.spatial.active import ActivePerceptionDecision, ActivePerceptionTask
    from uep.vlm import CloudConsent, ModelCallBudget

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def analyze(self, task, evidence):
            return ActivePerceptionDecision(action="stop", confidence=0.9)

    consent = CloudConsent(
        allowed_assets=["asset_001"],
        allow_frames=True,
        retention_policy="delete_after_task",
    )
    task = ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=["proxy.jpg"],
    )
    with bind_model_call_budget(ModelCallBudget(1)):
        with pytest.raises(ValueError, match="audit_path"):
            run_active_with_job_budget(
                Provider(),
                task,
                lambda request: [],
                cloud_authorized=True,
                cloud_consent=consent,
            )

        audit_path = tmp_path / "active-audit.jsonl"
        result = run_active_with_job_budget(
            Provider(),
            task,
            lambda request: [],
            cloud_authorized=True,
            cloud_consent=consent,
            audit_path=audit_path,
        )

    assert result.status == "INFERRED"
    event = audit_path.read_text(encoding="utf-8")
    assert "cloud-fixture" in event
    assert "proxy.jpg" not in event
    import json

    payload = json.loads(event)
    assert payload["cloud_authorized"] is True
    assert payload["cloud_consent"]["allowed_assets"] == ["asset_001"]
    assert payload["cloud_consent"]["retention_policy"] == "delete_after_task"


def test_one_shot_cloud_wrapper_requires_audit_path():
    import pytest

    from agent360.perception_runtime import analyze_with_job_budget
    from uep.vlm import CloudConsent, VLMTask

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def analyze(self, task):
            raise AssertionError("must not be called without an audit path")

    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
    )
    with pytest.raises(ValueError, match="audit_path"):
        analyze_with_job_budget(
            task,
            Provider(),
            cloud_consent=CloudConsent(
                allowed_assets=["asset_001"],
                allow_frames=True,
                retention_policy="delete_after_task",
            ),
        )
