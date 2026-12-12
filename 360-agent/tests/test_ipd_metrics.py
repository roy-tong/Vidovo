from datetime import datetime, timezone

import pytest

from agent360.ipd.metrics import (
    customer_value,
    gross_margin,
    human_edit_distance,
    market_model,
    north_star,
    time_to_accepted_output,
    unit_economics,
)


def test_human_edit_distance_counts_removed_added_and_modified_duration():
    report = human_edit_distance(
        [("A", 10), ("B", 20), ("C", 30)],
        [("A", 10), ("C", 25), ("D", 5)],
        modified_shot_ids=["C"],
    )

    assert report["human_edit_distance"] == pytest.approx(55 / 60)
    assert report["removed_ns"] == 20
    assert report["added_ns"] == 5
    assert report["modified_ns"] == 30
    assert report["removed_shot_ids"] == ["B"]
    assert report["added_shot_ids"] == ["D"]
    assert report["proposed_retained_ratio"] == pytest.approx(10 / 60)
    assert report["accepted_ai_ratio"] == pytest.approx(10 / 40)


def test_human_edit_distance_is_zero_for_unchanged_acceptance():
    report = human_edit_distance([("A", 10), ("B", 20)], [("A", 10), ("B", 20)])

    assert report["human_edit_distance"] == 0
    assert report["proposed_retained_ratio"] == 1
    assert report["accepted_ai_ratio"] == 1


def test_human_edit_distance_rejects_invalid_timelines_and_ids():
    with pytest.raises(ValueError, match="duplicate shot ID"):
        human_edit_distance([("A", 10), ("A", 10)], [("A", 10)])
    with pytest.raises(ValueError, match="positive integers"):
        human_edit_distance([("A", 0)], [("A", 10)])
    with pytest.raises(ValueError, match="not in the proposed timeline"):
        human_edit_distance([("A", 10)], [("A", 10)], modified_shot_ids=["B"])


def test_time_to_accepted_output_uses_real_timestamps():
    submitted = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    accepted = datetime(2026, 12, 12, 10, 30, tzinfo=timezone.utc)
    preview = datetime(2026, 12, 12, 10, 5, tzinfo=timezone.utc)

    report = time_to_accepted_output(submitted, accepted, first_preview_at=preview)

    assert report["time_to_accepted_seconds"] == 1800
    assert report["time_to_first_preview_seconds"] == 300


def test_time_to_accepted_output_rejects_inverted_or_mixed_timestamps():
    with pytest.raises(ValueError, match="must not precede"):
        time_to_accepted_output(
            datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 12, 9, 59, tzinfo=timezone.utc),
        )
    with pytest.raises(ValueError, match="both be naive or both be timezone-aware"):
        time_to_accepted_output(datetime(2026, 12, 12, 10, 0), "2026-12-12T10:30:00+00:00")


def test_customer_value_and_margin_are_explicit():
    value = customer_value(1000, 500, 2000, currency="CNY")
    margin = gross_margin(100, 30, currency="CNY")

    assert value["customer_value"] == 3500
    assert value["currency"] == "CNY"
    assert margin["gross_margin"] == 70
    assert margin["gross_margin_ratio"] == pytest.approx(0.7)


def test_unit_economics_reports_break_even_or_not_viable():
    viable = unit_economics(100, 40, 6000)
    not_viable = unit_economics(40, 100, 6000)

    assert viable["contribution_per_task"] == 60
    assert viable["break_even_tasks"] == 100
    assert viable["status"] == "VIABLE"
    assert not_viable["break_even_tasks"] is None
    assert not_viable["status"] == "NOT_VIABLE"


def test_market_model_is_bottom_up_and_validates_fractions():
    report = market_model(
        [
            {
                "name": "Creators",
                "customers": 1000,
                "annual_arpu": 100,
                "serviceable_fraction": 0.5,
                "obtainable_fraction": 0.2,
            },
            {
                "name": "Teams",
                "customers": 100,
                "annual_arpu": 1000,
                "serviceable_fraction": 0.8,
                "obtainable_fraction": 0.25,
            },
        ],
        currency="USD",
    )

    assert report["tam"] == 200000
    assert report["sam"] == 130000
    assert report["som"] == 30000
    assert report["segments"][1]["som"] == 20000


def test_market_model_rejects_obtainable_above_serviceable():
    with pytest.raises(ValueError, match="obtainable_fraction"):
        market_model(
            [
                {
                    "name": "Creators",
                    "customers": 1000,
                    "annual_arpu": 100,
                    "serviceable_fraction": 0.5,
                    "obtainable_fraction": 0.6,
                }
            ]
        )


def test_north_star_is_effective_autonomous_delivery_rate():
    report = north_star(80, 100)

    assert report["effective_autonomous_delivery_rate"] == pytest.approx(0.8)
    with pytest.raises(ValueError, match="cannot exceed"):
        north_star(101, 100)
    with pytest.raises(ValueError, match="positive"):
        north_star(0, 0)
