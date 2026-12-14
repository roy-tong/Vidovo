from __future__ import annotations

from agent360.highlight.critic_calibration import calibrate_critic
from agent360.highlight.engine import synthetic_demo_document


def test_critic_calibration_stays_unchecked_for_synthetic_mos():
    document = synthetic_demo_document()
    shot = document.shots[0]
    rows = [{"shot_id": shot.shot_id, "mos": 4.0}]
    report = calibrate_critic(document, rows, source_kind="SYNTHETIC_FIXTURE")
    assert report["status"] == "UNCHECKED"
    assert report["matched_samples"] == 1
    assert report["mean_absolute_error"] is not None


def test_critic_calibration_requires_real_review_and_min_samples():
    document = synthetic_demo_document()
    rows = [{"shot_id": shot.shot_id, "mos": 4.0} for shot in document.shots[:2]]
    report = calibrate_critic(document, rows, source_kind="REAL_REVIEW", min_samples=5)
    assert report["status"] == "UNCHECKED"
    assert report["minimum_samples"] == 5
