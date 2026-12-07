from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, Optional

from uep.vlm import ModelCallBudget

_current_model_call_budget: ContextVar[Optional[ModelCallBudget]] = ContextVar(
    "agent360_model_call_budget",
    default=None,
)


DEFAULT_MAX_MODEL_CALLS = 10


def model_call_budget_for_job(job) -> ModelCallBudget:
    limit = job.budget.max_model_calls
    return ModelCallBudget(DEFAULT_MAX_MODEL_CALLS if limit is None else limit)


def current_model_call_budget() -> ModelCallBudget:
    budget = _current_model_call_budget.get()
    if budget is None:
        return ModelCallBudget(0)
    return budget


@contextmanager
def bind_model_call_budget(budget: ModelCallBudget) -> Iterator[None]:
    token = _current_model_call_budget.set(budget)
    try:
        yield
    finally:
        _current_model_call_budget.reset(token)
