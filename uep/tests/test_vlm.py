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
    router = VLMTaskRouter(cloud_authorized=False)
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


def test_call_and_evidence_budgets_are_enforced():
    router = VLMTaskRouter(max_calls=0)
    task = VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1_000_000_000],
        evidence_refs=["proxy.jpg"],
    )

    assert router.analyze(task).status == "BLOCKED"

    router = VLMTaskRouter(max_evidence_items=1)
    task.evidence_refs = ["one.jpg", "two.jpg"]
    assert router.analyze(task).status == "BLOCKED"


def test_cloud_consent_scopes_content_and_revocation():
    from uep.vlm import CloudConsent, VLMJudgment

    class Provider:
        name = "cloud-fixture"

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
    router = VLMTaskRouter(provider=Provider(), cloud_consent=consent)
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
