"""Translation task contract (``uep.translation-task/1``)."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.translation.loss_policy import TranslationOptions


class TaskSource(InteropModel):
    path: str
    application: str = "unknown"
    version: Optional[str] = None


class TaskTarget(InteropModel):
    application: str
    version: Optional[str] = None
    format: Optional[str] = None


class TaskValidation(InteropModel):
    structural_roundtrip: bool = True
    host_open: bool = True
    host_reopen: bool = True
    visual_parity: bool = True


class TranslationTask(InteropModel):
    schema_: Literal["uep.translation-task/1"] = Field(
        default="uep.translation-task/1", alias="schema"
    )
    source: TaskSource
    target: TaskTarget
    options: TranslationOptions = Field(default_factory=TranslationOptions)
    validation: TaskValidation = Field(default_factory=TaskValidation)
