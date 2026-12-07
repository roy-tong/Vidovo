import math
from collections import Counter
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CandidateReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_id: str
    candidate_id: str
    reviewer: str
    relevance: int = Field(ge=0, le=3)
    reason: Optional[Literal[
        "duplicate", "technical_defect", "poor_composition",
        "poor_motion", "not_relevant", "other",
    ]] = None
    reviewer_note: Optional[str] = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_rejection_reason(self):
        if self.relevance == 0 and self.reason is None:
            raise ValueError("explicit rejection requires a reason")
        if self.relevance > 0 and self.reason is not None:
            raise ValueError("relevant candidate cannot have a rejection reason")
        return self


def _validate_reviews(reviews):
    if not reviews:
        raise ValueError("candidate quality requires explicit reviews")
    ids = [(review.query_id, review.candidate_id) for review in reviews]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate candidate review requires adjudication")


def summarize_candidate_reviews(reviews: list[CandidateReview]) -> dict:
    _validate_reviews(reviews)
    rejected = [review for review in reviews if review.relevance == 0]
    counts = Counter(review.reason for review in rejected)
    return {
        "schema": "org.ovolab.vidovo.candidate-quality/1",
        "reviewed_count": len(reviews),
        "acceptance_rate": (len(reviews) - len(rejected)) / len(reviews),
        "rejection_reason_counts": dict(sorted(counts.items())),
        "rejection_reason_rates": {
            reason: count / len(rejected) for reason, count in sorted(counts.items())
        } if rejected else {},
    }


def ndcg_at_k(
    ranked_candidate_ids: list[str], reviews: list[CandidateReview], k: int = 10
) -> float | None:
    _validate_reviews(reviews)
    if k <= 0 or len(ranked_candidate_ids) != len(set(ranked_candidate_ids)):
        raise ValueError("ranking must be unique and k must be positive")
    if len({review.query_id for review in reviews}) != 1:
        raise ValueError("nDCG requires reviews for one query")
    relevance = {review.candidate_id: review.relevance for review in reviews}
    top = ranked_candidate_ids[:k]
    if any(candidate_id not in relevance for candidate_id in top):
        raise ValueError("ranked candidates require explicit relevance review")

    def dcg(values):
        return sum((2 ** value - 1) / math.log2(index + 2) for index, value in enumerate(values))

    ideal = sorted(relevance.values(), reverse=True)[:k]
    ideal_dcg = dcg(ideal)
    return dcg([relevance[candidate_id] for candidate_id in top]) / ideal_dcg if ideal_dcg else None
