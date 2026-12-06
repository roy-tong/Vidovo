from agent360.spatial.active import ActivePerceptionTask, run_active_perception


def test_active_perception_requests_more_then_stops():
    from agent360.spatial.active import ActivePerceptionDecision

    class Provider:
        name = "fixture_vlm"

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
