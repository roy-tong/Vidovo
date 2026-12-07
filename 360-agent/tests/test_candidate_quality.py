import math

import pytest


def _reviews():
    from agent360.candidate_quality import CandidateReview

    return [
        CandidateReview(query_id="find-jump", candidate_id="a", reviewer="r1", relevance=3),
        CandidateReview(query_id="find-jump", candidate_id="b", reviewer="r1", relevance=2),
        CandidateReview(query_id="find-jump", candidate_id="c", reviewer="r1", relevance=0, reason="duplicate"),
    ]


def test_candidate_quality_uses_only_explicit_reviews():
    from agent360.candidate_quality import summarize_candidate_reviews

    report = summarize_candidate_reviews(_reviews())

    assert report["schema"] == "org.ovolab.vidovo.candidate-quality/1"
    assert report["reviewed_count"] == 3
    assert report["acceptance_rate"] == pytest.approx(2 / 3)
    assert report["rejection_reason_counts"] == {"duplicate": 1}
    assert report["rejection_reason_rates"]["duplicate"] == 1.0


def test_ndcg_rewards_query_relevant_candidates_at_the_front():
    from agent360.candidate_quality import ndcg_at_k

    assert ndcg_at_k(["a", "b"], _reviews(), k=2) == 1.0
    assert 0 < ndcg_at_k(["b", "a"], _reviews(), k=2) < 1.0


def test_ndcg_rejects_unreviewed_ranked_candidates():
    from agent360.candidate_quality import ndcg_at_k

    with pytest.raises(ValueError, match="explicit relevance review"):
        ndcg_at_k(["unreviewed"], _reviews(), k=1)


def test_same_candidate_can_be_reviewed_for_another_query():
    from agent360.candidate_quality import CandidateReview, summarize_candidate_reviews

    reviews = _reviews() + [
        CandidateReview(query_id="find-scenery", candidate_id="a", reviewer="r1", relevance=0, reason="not_relevant")
    ]
    assert summarize_candidate_reviews(reviews)["reviewed_count"] == 4


def test_candidate_quality_rejects_unadjudicated_duplicate_query_candidate():
    from agent360.candidate_quality import CandidateReview, summarize_candidate_reviews

    with pytest.raises(ValueError, match="duplicate candidate review"):
        summarize_candidate_reviews(_reviews() + [
            CandidateReview(query_id="find-jump", candidate_id="a", reviewer="r2", relevance=1)
        ])


@pytest.mark.parametrize(
    "reason",
    ["duplicate", "technical_defect", "poor_composition", "poor_motion", "not_relevant", "other"],
)
def test_rejection_reason_enum_covers_discovery_defects(reason):
    from agent360.candidate_quality import CandidateReview, summarize_candidate_reviews

    review = CandidateReview(query_id="find-jump", candidate_id="a", reviewer="r1", relevance=0, reason=reason)
    report = summarize_candidate_reviews([review])

    assert report["rejection_reason_counts"] == {reason: 1}
    assert report["rejection_reason_rates"] == {reason: 1.0}


def test_rejection_reason_rates_use_rejected_reviews_as_denominator():
    from agent360.candidate_quality import CandidateReview, summarize_candidate_reviews

    reviews = [
        CandidateReview(query_id="find-jump", candidate_id="a", reviewer="r1", relevance=0, reason="duplicate"),
        CandidateReview(query_id="find-jump", candidate_id="b", reviewer="r1", relevance=0, reason="duplicate"),
        CandidateReview(query_id="find-jump", candidate_id="c", reviewer="r1", relevance=0, reason="not_relevant"),
        CandidateReview(query_id="find-jump", candidate_id="d", reviewer="r1", relevance=1),
    ]
    report = summarize_candidate_reviews(reviews)

    assert report["rejection_reason_counts"] == {"duplicate": 2, "not_relevant": 1}
    assert report["rejection_reason_rates"] == {
        "duplicate": pytest.approx(2 / 3),
        "not_relevant": pytest.approx(1 / 3),
    }


@pytest.mark.parametrize("relevance", [-1, 4])
def test_candidate_review_rejects_relevance_outside_zero_to_three(relevance):
    from agent360.candidate_quality import CandidateReview

    with pytest.raises(ValueError):
        CandidateReview(query_id="find-jump", candidate_id="a", reviewer="r1", relevance=relevance)


def test_candidate_review_rejects_unknown_rejection_reason():
    from agent360.candidate_quality import CandidateReview

    with pytest.raises(ValueError):
        CandidateReview(query_id="find-jump", candidate_id="a", reviewer="r1", relevance=0, reason="unknown")


def test_candidate_review_rejects_extra_fields():
    from agent360.candidate_quality import CandidateReview

    with pytest.raises(ValueError):
        CandidateReview(
            query_id="find-jump", candidate_id="a", reviewer="r1", relevance=1, selected=False
        )


def test_relevant_candidate_cannot_have_rejection_reason():
    from agent360.candidate_quality import CandidateReview

    with pytest.raises(ValueError, match="relevant candidate cannot have a rejection reason"):
        CandidateReview(
            query_id="find-jump", candidate_id="a", reviewer="r1", relevance=1, reason="not_relevant"
        )


def test_rejected_candidate_requires_explicit_reason():
    from agent360.candidate_quality import CandidateReview

    with pytest.raises(ValueError, match="explicit rejection requires a reason"):
        CandidateReview(query_id="find-jump", candidate_id="a", reviewer="r1", relevance=0)


def test_summary_rejects_empty_reviews():
    from agent360.candidate_quality import summarize_candidate_reviews

    with pytest.raises(ValueError, match="requires explicit reviews"):
        summarize_candidate_reviews([])


def test_ndcg_rejects_empty_reviews():
    from agent360.candidate_quality import ndcg_at_k

    with pytest.raises(ValueError, match="requires explicit reviews"):
        ndcg_at_k(["a"], [], k=1)


@pytest.mark.parametrize("k", [0, -1])
def test_ndcg_rejects_non_positive_k(k):
    from agent360.candidate_quality import ndcg_at_k

    with pytest.raises(ValueError, match="k must be positive"):
        ndcg_at_k(["a"], _reviews(), k=k)


def test_ndcg_rejects_duplicate_ranked_candidates():
    from agent360.candidate_quality import ndcg_at_k

    with pytest.raises(ValueError, match="ranking must be unique"):
        ndcg_at_k(["a", "a"], _reviews(), k=2)


def test_ndcg_rejects_reviews_from_multiple_queries():
    from agent360.candidate_quality import CandidateReview, ndcg_at_k

    reviews = _reviews() + [
        CandidateReview(query_id="find-scenery", candidate_id="d", reviewer="r1", relevance=1)
    ]
    with pytest.raises(ValueError, match="one query"):
        ndcg_at_k(["a"], reviews, k=1)


def test_ndcg_returns_none_when_ideal_ranking_has_no_relevant_results():
    from agent360.candidate_quality import CandidateReview, ndcg_at_k

    reviews = [
        CandidateReview(
            query_id="find-jump", candidate_id="a", reviewer="r1", relevance=0, reason="not_relevant"
        ),
        CandidateReview(query_id="find-jump", candidate_id="b", reviewer="r1", relevance=0, reason="duplicate"),
    ]

    assert ndcg_at_k(["a", "b"], reviews, k=2) is None


def test_ndcg_requires_reviews_only_for_ranked_top_k():
    from agent360.candidate_quality import ndcg_at_k

    assert ndcg_at_k(["a", "unreviewed"], _reviews(), k=1) == 1.0


def test_ndcg_ideal_ranking_uses_all_reviewed_candidates():
    from agent360.candidate_quality import ndcg_at_k

    assert 0 < ndcg_at_k(["b", "c"], _reviews(), k=2) < 1.0


def test_ndcg_matches_hand_calculated_non_ideal_value():
    from agent360.candidate_quality import ndcg_at_k

    expected = (3 + 7 / math.log2(3)) / (7 + 3 / math.log2(3))

    assert ndcg_at_k(["b", "a"], _reviews(), k=2) == expected


def test_candidate_review_serializes_optional_reviewer_note():
    from agent360.candidate_quality import CandidateReview

    review = CandidateReview(
        query_id="find-jump",
        candidate_id="a",
        reviewer="r1",
        relevance=3,
        reviewer_note="Clear subject; stable horizon and usable handles.",
    )

    assert review.model_dump()["reviewer_note"] == "Clear subject; stable horizon and usable handles."
    assert CandidateReview.model_validate(review.model_dump()) == review
    assert CandidateReview(
        query_id="find-jump", candidate_id="b", reviewer="r1", relevance=2
    ).reviewer_note is None


def test_candidate_review_rejects_overlong_reviewer_note():
    from agent360.candidate_quality import CandidateReview

    with pytest.raises(ValueError):
        CandidateReview(
            query_id="find-jump",
            candidate_id="a",
            reviewer="r1",
            relevance=3,
            reviewer_note="x" * 2001,
        )


def test_reviewer_note_does_not_change_structured_quality_metrics():
    from agent360.candidate_quality import summarize_candidate_reviews

    baseline = summarize_candidate_reviews(_reviews())
    noted = _reviews()
    noted[0].reviewer_note = "Best match because the subject enters at the cut."
    noted[2].reviewer_note = "Same subject and time range as candidate a."

    assert summarize_candidate_reviews(noted) == baseline
