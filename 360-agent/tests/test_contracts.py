import pytest

from agent360.contracts import ShotCandidate


def test_shot_candidate_defaults_to_unverified():
    candidate = ShotCandidate(
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=(42_000_000_000, 49_000_000_000),
        event={"type": "ski_jump", "description": "滑雪者完成腾空动作"},
        viewpoint={"type": "subject_follow", "reference_frame": "stabilized_sphere"},
        motion={"intent": "follow_then_reveal", "trajectory_ref": "candidate_path_001"},
    )

    assert candidate.status == "UNVERIFIED"
    assert candidate.scores.highlight is None
    assert candidate.narrative_role is None


def test_shot_candidate_rejects_empty_range():
    with pytest.raises(ValueError, match="non-empty"):
        ShotCandidate(
            candidate_id="candidate_001",
            asset_id="asset_001",
            source_range_ns=(49_000_000_000, 49_000_000_000),
            event={"type": "unknown", "description": "unknown"},
            viewpoint={"type": "static", "reference_frame": "stabilized_sphere"},
            motion={"intent": "static"},
        )
