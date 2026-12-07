from uep.vlm import VLMTask, VLMTaskRouter


def test_unconfigured_vlm_is_unavailable_not_simulated():
    router = VLMTaskRouter()
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1_000_000_000],
        evidence_refs=["candidate_001.jpg"],
    )

    judgment = router.analyze(task)

    assert judgment.status == "UNAVAILABLE"
    assert judgment.event_type is None
    assert judgment.narrative_role is None
    assert not judgment.cloud_used


def test_unconfigured_cloud_provider_does_not_claim_cloud_usage():
    router = VLMTaskRouter(cloud_authorized=True)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1_000_000_000],
        evidence_refs=["proxy.jpg"],
        requires_cloud=True,
    )

    judgment = router.analyze(task)

    assert judgment.status == "UNAVAILABLE"
    assert not judgment.cloud_used


def test_cloud_requires_explicit_authorization():
    from uep.vlm import VLMJudgment

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def __init__(self):
            self.calls = 0

        def analyze(self, task):
            self.calls += 1
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
            )

    provider = Provider()
    router = VLMTaskRouter(provider=provider, cloud_authorized=False)
    task = VLMTask(
        task_type="photography_value",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1_000_000_000],
        evidence_refs=["proxy.jpg"],
        requires_cloud=True,
    )

    judgment = router.analyze(task)

    assert judgment.status == "BLOCKED"
    assert not judgment.cloud_used
    assert provider.calls == 0


def test_call_and_evidence_budgets_are_enforced():
    from uep.vlm import VLMJudgment

    class Provider:
        name = "local-fixture"
        execution_location = "local"

        def __init__(self):
            self.calls = 0

        def analyze(self, task):
            self.calls += 1
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
            )

    provider = Provider()
    router = VLMTaskRouter(provider=provider, max_calls=0)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1_000_000_000],
        evidence_refs=["proxy.jpg"],
    )

    assert router.analyze(task).status == "BLOCKED"
    assert provider.calls == 0

    router = VLMTaskRouter(provider=provider, max_evidence_items=1)
    task.evidence_refs = ["one.jpg", "two.jpg"]
    assert router.analyze(task).status == "BLOCKED"
    assert provider.calls == 0


def test_cloud_consent_scopes_content_and_revocation():
    from uep.vlm import CloudConsent, VLMJudgment

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def analyze(self, task):
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
            )

    consent = CloudConsent(
        allowed_assets=["asset_001"],
        allow_original_video=False,
        retention_policy="delete_after_task",
        revoked=False,
    )
    router = VLMTaskRouter(
        provider=Provider(),
        cloud_authorized=True,
        cloud_consent=consent,
    )
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
        evidence_kind="original_video",
        requires_cloud=True,
    )

    assert router.analyze(task).status == "BLOCKED"
    task.evidence_kind = "frames"
    assert router.analyze(task).status == "UNVERIFIED"
    consent.revoked = True
    assert router.analyze(task).status == "BLOCKED"


def test_cloud_provider_requires_grant_even_if_task_flag_is_false():
    from uep.vlm import VLMJudgment

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def __init__(self):
            self.calls = 0

        def analyze(self, task):
            self.calls += 1
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
            )

    provider = Provider()
    router = VLMTaskRouter(provider=provider, cloud_authorized=False)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
        requires_cloud=False,
    )

    judgment = router.analyze(task)

    assert judgment.status == "BLOCKED"
    assert judgment.cloud_used is False
    assert provider.calls == 0


def test_provider_without_execution_location_defaults_to_cloud():
    class Provider:
        name = "undeclared-provider"

        def analyze(self, task):
            raise AssertionError("undeclared provider location must fail closed")

    router = VLMTaskRouter(provider=Provider(), cloud_authorized=False)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
    )

    assert router.analyze(task).status == "BLOCKED"


def test_local_provider_does_not_claim_cloud_when_task_flag_is_true():
    from uep.vlm import VLMJudgment

    class Provider:
        name = "local-fixture"
        execution_location = "local"

        def analyze(self, task):
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
            )

    router = VLMTaskRouter(provider=Provider(), cloud_authorized=False)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
        requires_cloud=True,
    )

    judgment = router.analyze(task)

    assert judgment.status == "UNVERIFIED"
    assert judgment.cloud_used is False


def test_unconfigured_provider_does_not_consume_zero_call_budget():
    from uep.vlm import ModelCallBudget

    budget = ModelCallBudget(0)
    router = VLMTaskRouter(model_call_budget=budget)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
        requires_cloud=True,
    )

    judgment = router.analyze(task)

    assert judgment.status == "UNAVAILABLE"
    assert judgment.cloud_used is False
    assert budget.calls == 0


def test_provider_exception_does_not_release_acquired_call():
    from uep.vlm import ModelCallBudget

    class Provider:
        name = "local-fixture"
        execution_location = "local"

        def __init__(self):
            self.calls = 0

        def analyze(self, task):
            self.calls += 1
            raise RuntimeError("provider transport failed")

    import pytest

    provider = Provider()
    budget = ModelCallBudget(1)
    router = VLMTaskRouter(provider=provider, model_call_budget=budget)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
    )

    with pytest.raises(RuntimeError, match="transport"):
        router.analyze(task)
    assert router.analyze(task).status == "BLOCKED"
    assert provider.calls == 1
    assert budget.calls == 1


def test_cloud_audit_hashes_evidence_and_records_authorization_and_cost(tmp_path):
    import hashlib
    import json

    from uep.vlm import CloudConsent, VLMJudgment

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"
        model = "fixture-v1"

        def analyze(self, task):
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                model=self.model,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
                cost_usd=0.125,
            )

    evidence = tmp_path / "private-frame.jpg"
    evidence.write_bytes(b"raw media bytes must not be logged")
    audit_path = tmp_path / "nested" / "audit" / "cloud.jsonl"
    consent = CloudConsent(
        allowed_assets=["asset_001"],
        allow_frames=True,
        retention_policy="delete_after_task",
    )
    router = VLMTaskRouter(
        provider=Provider(),
        cloud_authorized=True,
        cloud_consent=consent,
        audit_path=audit_path,
    )
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=[str(evidence)],
        evidence_kind="frames",
    )

    judgment = router.analyze(task)

    assert judgment.status == "UNVERIFIED"
    assert judgment.cloud_used is True
    event = json.loads(audit_path.read_text(encoding="utf-8"))
    assert event["provider"] == "cloud-fixture"
    assert event["model"] == "fixture-v1"
    assert event["execution_location"] == "cloud"
    assert event["asset_id"] == "asset_001"
    assert event["candidate_id"] == "candidate_001"
    assert event["evidence_kind"] == "frames"
    assert event["evidence_sha256"] == [hashlib.sha256(evidence.read_bytes()).hexdigest()]
    assert event["authorization_scope"]["allowed_assets"] == ["asset_001"]
    assert event["authorization_scope"]["allow_frames"] is True
    assert event["calls"] == 1
    assert event["cost_usd"] == 0.125
    assert router.audit_events == [event]
    serialized = audit_path.read_text(encoding="utf-8")
    assert str(evidence) not in serialized
    assert "raw media bytes" not in serialized


def test_router_rejects_conflicting_explicit_and_shared_call_limits():
    from uep.vlm import ModelCallBudget

    import pytest

    with pytest.raises(ValueError, match="conflicts"):
        VLMTaskRouter(max_calls=0, model_call_budget=ModelCallBudget(5))


def test_failed_cloud_call_is_audited_and_budget_stays_consumed(tmp_path):
    import json

    import pytest

    from uep.vlm import CloudConsent, ModelCallBudget

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def analyze(self, task):
            raise RuntimeError("provider transport failed")

    audit_path = tmp_path / "audit.jsonl"
    budget = ModelCallBudget(1)
    router = VLMTaskRouter(
        provider=Provider(),
        cloud_authorized=True,
        cloud_consent=CloudConsent(
            allowed_assets=["asset_001"],
            allow_frames=True,
            retention_policy="delete_after_task",
        ),
        model_call_budget=budget,
        audit_path=audit_path,
    )
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
    )

    with pytest.raises(RuntimeError, match="transport"):
        router.analyze(task)

    event = json.loads(audit_path.read_text(encoding="utf-8"))
    assert event["status"] == "FAILED"
    assert event["error_type"] == "RuntimeError"
    assert "provider transport failed" not in json.dumps(event)
    assert event["calls"] == 1
    assert budget.calls == 1
    assert router.analyze(task).status == "BLOCKED"


def test_failed_cloud_judgment_still_reports_cloud_used(tmp_path):
    import json

    from uep.vlm import CloudConsent, VLMJudgment

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def analyze(self, task):
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="FAILED",
                evidence_refs=task.evidence_refs,
                error=f"failed to read {task.evidence_refs[0]}",
            )

    audit_path = tmp_path / "audit.jsonl"
    router = VLMTaskRouter(
        provider=Provider(),
        cloud_authorized=True,
        cloud_consent=CloudConsent(
            allowed_assets=["asset_001"],
            allow_frames=True,
            retention_policy="delete_after_task",
        ),
        audit_path=audit_path,
    )
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=[str(tmp_path / "private-frame.jpg")],
    )

    judgment = router.analyze(task)

    assert judgment.status == "FAILED"
    assert judgment.cloud_used is True
    event = json.loads(audit_path.read_text(encoding="utf-8"))
    assert event["status"] == "FAILED"
    assert event["error_type"] == "PROVIDER_REPORTED_FAILURE"
    assert str(tmp_path) not in json.dumps(event)


def test_declared_metadata_cannot_disguise_image_evidence():
    from uep.vlm import CloudConsent

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def analyze(self, task):
            raise AssertionError("mismatched evidence must not reach provider")

    router = VLMTaskRouter(
        provider=Provider(),
        cloud_authorized=True,
        cloud_consent=CloudConsent(
            allowed_assets=["asset_001"],
            allow_frames=False,
            retention_policy="delete_after_task",
        ),
    )
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["frame.jpg"],
        evidence_kind="metadata",
    )

    judgment = router.analyze(task)

    assert judgment.status == "BLOCKED"
    assert "declared evidence kind" in judgment.error


def test_shared_router_budget_is_not_deducted_twice():
    from uep.vlm import ModelCallBudget, VLMJudgment

    class Provider:
        name = "local-fixture"
        execution_location = "local"

        def __init__(self):
            self.calls = 0

        def analyze(self, task):
            self.calls += 1
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
            )

    provider = Provider()
    budget = ModelCallBudget(1)
    router = VLMTaskRouter(provider=provider, max_calls=1, model_call_budget=budget)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
    )

    assert router.analyze(task).status == "UNVERIFIED"
    assert router.analyze(task).status == "BLOCKED"
    assert provider.calls == 1
    assert router.calls == 1
    assert budget.calls == 1


def test_legacy_vlm_judgment_defaults_to_no_submission_attempt():
    from uep.vlm import VLMJudgment

    judgment = VLMJudgment.model_validate({
        "candidate_id": "candidate_001",
        "provider": "legacy-provider",
        "status": "FAILED",
        "evidence_refs": ["proxy.jpg"],
        "cloud_used": False,
    })

    assert judgment.cloud_submission == "NOT_ATTEMPTED"
    assert VLMJudgment.model_validate_json(
        judgment.model_dump_json(by_alias=True)
    ).cloud_submission == "NOT_ATTEMPTED"


def test_router_preserves_failed_provider_submission_state():
    from uep.vlm import VLMJudgment

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def analyze(self, task):
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="FAILED",
                evidence_refs=task.evidence_refs,
                cloud_used=False,
                cloud_submission="ATTEMPTED",
            )

    router = VLMTaskRouter(provider=Provider(), cloud_authorized=True)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
        requires_cloud=True,
    )

    judgment = router.analyze(task)

    assert judgment.status == "FAILED"
    assert judgment.cloud_submission == "ATTEMPTED"
    assert judgment.cloud_used is True


def test_router_marks_unreported_cloud_submission_as_unknown():
    from uep.vlm import VLMJudgment

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def analyze(self, task):
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="UNVERIFIED",
                evidence_refs=task.evidence_refs,
            )

    router = VLMTaskRouter(provider=Provider(), cloud_authorized=True)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
        requires_cloud=True,
    )

    judgment = router.analyze(task)

    assert judgment.cloud_submission == "UNKNOWN"
    assert judgment.cloud_used is True


def test_router_does_not_treat_provider_block_as_cloud_submission():
    from uep.vlm import VLMJudgment

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def analyze(self, task):
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                status="BLOCKED",
                evidence_refs=task.evidence_refs,
            )

    router = VLMTaskRouter(provider=Provider(), cloud_authorized=True)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1],
        evidence_refs=["proxy.jpg"],
    )

    judgment = router.analyze(task)

    assert judgment.cloud_submission == "NOT_ATTEMPTED"
    assert judgment.cloud_used is False
