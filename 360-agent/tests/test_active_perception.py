from agent360.spatial.active import ActivePerceptionTask, run_active_perception


def test_active_perception_requests_more_then_stops():
    from agent360.spatial.active import ActivePerceptionDecision

    class Provider:
        name = "fixture_vlm"
        execution_location = "local"

        def __init__(self):
            self.calls = 0

        def analyze(self, task, evidence):
            self.calls += 1
            if self.calls == 1:
                return ActivePerceptionDecision(
                    action="request_more",
                    confidence=0.4,
                    viewport_request={"direction_xyz": [1, 0, 0], "media_times_ns": [0]},
                )
            return ActivePerceptionDecision(action="stop", confidence=0.9, judgment="subject_visible")

    task = ActivePerceptionTask(candidate_id="candidate_001", asset_id="asset_001", evidence_refs=["first.jpg"])
    result = run_active_perception(
        Provider(),
        task,
        viewport_builder=lambda request: ["second.jpg"],
        max_iterations=3,
    )

    assert result.status == "INFERRED"
    assert result.iterations == 2
    assert result.evidence_refs == ["first.jpg", "second.jpg"]
    assert result.judgment == "subject_visible"


def test_active_perception_abstains_when_additional_views_do_not_improve():
    from agent360.spatial.active import ActivePerceptionDecision

    class Provider:
        name = "fixture_vlm"
        execution_location = "local"

        def analyze(self, task, evidence):
            return ActivePerceptionDecision(
                action="request_more",
                confidence=0.4,
                viewport_request={"direction_xyz": [1, 0, 0], "media_times_ns": [0]},
            )

    task = ActivePerceptionTask(candidate_id="candidate_001", asset_id="asset_001", evidence_refs=["first.jpg"])
    result = run_active_perception(
        Provider(),
        task,
        viewport_builder=lambda request: ["second.jpg"],
        max_iterations=3,
    )

    assert result.status == "UNKNOWN"
    assert result.action == "abstain"
    assert result.iterations == 2


def test_unconfigured_active_perception_is_unavailable():
    task = ActivePerceptionTask(candidate_id="candidate_001", asset_id="asset_001", evidence_refs=["first.jpg"])

    result = run_active_perception(None, task, viewport_builder=lambda request: [])

    assert result.status == "UNAVAILABLE"


def test_additional_evidence_is_deduplicated_and_truncated_to_remaining_capacity():
    from agent360.spatial.active import ActivePerceptionDecision

    class Provider:
        name = "fixture_vlm"
        execution_location = "local"

        def __init__(self):
            self.calls = 0

        def analyze(self, task, evidence):
            self.calls += 1
            return ActivePerceptionDecision(
                action="request_more",
                confidence=0.4 + self.calls * 0.1,
                viewport_request={"direction_xyz": [1, 0, 0]},
            )

    builder_calls = []
    provider = Provider()
    task = ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=["first.jpg", "second.jpg"],
        max_evidence_items=3,
    )

    def build_viewport(request):
        builder_calls.append(request)
        return ["second.jpg", "third.jpg", "fourth.jpg", "third.jpg"]

    result = run_active_perception(provider, task, build_viewport, max_iterations=3)

    assert result.evidence_refs == ["first.jpg", "second.jpg", "third.jpg"]
    assert len(builder_calls) == 1
    assert result.action == "abstain"
    assert "budget" in result.rationale.lower()


def test_reaching_evidence_limit_does_not_request_more_evidence():
    from agent360.spatial.active import ActivePerceptionDecision

    class Provider:
        name = "fixture_vlm"
        execution_location = "local"

        def analyze(self, task, evidence):
            return ActivePerceptionDecision(action="request_more", confidence=0.4)

    def unexpected_builder(request):
        raise AssertionError("viewport builder must not be called at the evidence limit")

    task = ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=["first.jpg"],
        max_evidence_items=1,
    )
    result = run_active_perception(Provider(), task, unexpected_builder)

    assert result.status == "UNKNOWN"
    assert result.action == "abstain"
    assert "budget" in result.rationale.lower()


def test_provider_sees_sanitized_snapshot_and_cannot_mutate_evidence():
    from agent360.spatial.active import ActivePerceptionDecision

    class Provider:
        name = "fixture_vlm"
        execution_location = "local"

        def __init__(self):
            self.seen_task_refs = None

        def analyze(self, task, evidence):
            self.seen_task_refs = list(task.evidence_refs)
            task.evidence_refs.append("/private/hidden.jpg")
            try:
                evidence.append("/private/injected.jpg")
            except AttributeError:
                pass
            return ActivePerceptionDecision(action="stop", confidence=1)

    provider = Provider()
    task = ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=["first.jpg", "second.jpg", "over-limit.jpg"],
        max_evidence_items=2,
    )

    result = run_active_perception(provider, task, lambda request: [])

    assert provider.seen_task_refs == ["first.jpg", "second.jpg"]
    assert task.evidence_refs == ["first.jpg", "second.jpg", "over-limit.jpg"]
    assert result.evidence_refs == ["first.jpg", "second.jpg"]


def test_provider_task_snapshot_refreshes_and_resists_mutation_each_iteration():
    from agent360.spatial.active import ActivePerceptionDecision

    class Provider:
        name = "fixture_vlm"
        execution_location = "local"

        def __init__(self):
            self.seen = []
            self.calls = 0

        def analyze(self, task, evidence):
            self.calls += 1
            self.seen.append(list(task.evidence_refs))
            task.evidence_refs.append("/private/hidden.jpg")
            if self.calls == 1:
                return ActivePerceptionDecision(
                    action="request_more",
                    confidence=0.4,
                    viewport_request={"direction_xyz": [1, 0, 0]},
                )
            return ActivePerceptionDecision(action="stop", confidence=1)

    provider = Provider()
    task = ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=["first.jpg"],
        max_evidence_items=2,
    )

    result = run_active_perception(provider, task, lambda request: ["second.jpg"])

    assert provider.seen == [["first.jpg"], ["first.jpg", "second.jpg"]]
    assert result.evidence_refs == ["first.jpg", "second.jpg"]
    assert task.evidence_refs == ["first.jpg"]


def test_cloud_active_provider_fails_closed_without_consent():
    from agent360.spatial.active import ActivePerceptionDecision

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def __init__(self):
            self.calls = 0

        def analyze(self, task, evidence):
            self.calls += 1
            return ActivePerceptionDecision(action="stop", confidence=1)

    provider = Provider()
    task = ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=["first.jpg"],
    )

    result = run_active_perception(provider, task, lambda request: [])

    assert result.status == "BLOCKED"
    assert result.action == "abstain"
    assert provider.calls == 0


def test_active_consent_cannot_bypass_global_cloud_kill_switch():
    from agent360.spatial.active import ActivePerceptionDecision
    from uep.vlm import CloudConsent

    class Provider:
        name = "cloud-fixture"
        execution_location = "cloud"

        def __init__(self):
            self.calls = 0

        def analyze(self, task, evidence):
            self.calls += 1
            return ActivePerceptionDecision(action="stop", confidence=1)

    provider = Provider()
    task = ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=["first.jpg"],
    )
    consent = CloudConsent(
        allowed_assets=["asset_001"],
        allow_frames=True,
        retention_policy="delete_after_task",
    )

    result = run_active_perception(
        provider,
        task,
        lambda request: [],
        cloud_authorized=False,
        cloud_consent=consent,
    )

    assert result.status == "BLOCKED"
    assert provider.calls == 0


def test_local_active_provider_does_not_require_cloud_consent():
    from agent360.spatial.active import ActivePerceptionDecision

    class Provider:
        name = "local-fixture"
        execution_location = "local"

        def analyze(self, task, evidence):
            return ActivePerceptionDecision(action="stop", confidence=1)

    task = ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=["first.jpg"],
        requires_cloud=True,
    )

    result = run_active_perception(Provider(), task, lambda request: [])

    assert result.status == "INFERRED"


def test_zero_model_call_budget_blocks_before_provider_call():
    from agent360.spatial.active import ActivePerceptionDecision
    from uep.vlm import ModelCallBudget

    class Provider:
        name = "fixture_vlm"
        execution_location = "local"

        def __init__(self):
            self.calls = 0

        def analyze(self, task, evidence):
            self.calls += 1
            return ActivePerceptionDecision(action="stop", confidence=1)

    provider = Provider()
    budget = ModelCallBudget(0)
    task = ActivePerceptionTask(candidate_id="candidate_001", asset_id="asset_001", evidence_refs=["first.jpg"])

    result = run_active_perception(provider, task, lambda request: [], model_call_budget=budget)

    assert result.status == "BLOCKED"
    assert result.action == "abstain"
    assert result.iterations == 0
    assert provider.calls == 0
    assert budget.calls == 0


def test_model_call_budget_is_shared_across_active_perception_iterations():
    from agent360.spatial.active import ActivePerceptionDecision
    from uep.vlm import ModelCallBudget

    class Provider:
        name = "fixture_vlm"
        execution_location = "local"

        def __init__(self):
            self.calls = 0

        def analyze(self, task, evidence):
            self.calls += 1
            return ActivePerceptionDecision(action="request_more", confidence=0.5)

    provider = Provider()
    budget = ModelCallBudget(1)
    task = ActivePerceptionTask(candidate_id="candidate_001", asset_id="asset_001", evidence_refs=["first.jpg"])

    result = run_active_perception(
        provider,
        task,
        lambda request: ["second.jpg"],
        model_call_budget=budget,
    )

    assert result.status == "BLOCKED"
    assert result.iterations == 1
    assert result.evidence_refs == ["first.jpg", "second.jpg"]
    assert provider.calls == 1
    assert budget.calls == 1


def test_unconfigured_active_perception_does_not_consume_model_call_budget():
    from uep.vlm import ModelCallBudget

    budget = ModelCallBudget(0)
    task = ActivePerceptionTask(candidate_id="candidate_001", asset_id="asset_001", evidence_refs=["first.jpg"])

    result = run_active_perception(None, task, lambda request: [], model_call_budget=budget)

    assert result.status == "UNAVAILABLE"
    assert budget.calls == 0
