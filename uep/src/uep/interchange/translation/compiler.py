"""Translation compiler: canonical project -> target native/interchange project."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import List, Optional

from pydantic import Field

from uep.interchange.adapters.base import AdapterContext, GeneratedProject, NativeProjectAdapter
from uep.interchange.adapters.registry import AdapterRegistry, default_adapter_registry
from uep.interchange.codecs.base import DecodedPayload, SourceData
from uep.interchange.errors import TranslationBlocked
from uep.interchange.model.base import InteropModel
from uep.interchange.model.project import CanonicalProject
from uep.interchange.translation.plan import TranslationPlan


class CompilationResult(InteropModel):
    schema_: str = Field(default="uep.compilation-result/1", alias="schema")
    generated: GeneratedProject
    plan: TranslationPlan
    source_project: Optional[CanonicalProject] = None
    target_project: Optional[CanonicalProject] = None
    warnings: List[str] = Field(default_factory=list)


class TranslationCompiler:
    def __init__(self, adapters: Optional[AdapterRegistry] = None):
        self.adapters = adapters or default_adapter_registry()

    def compile(
        self,
        project: CanonicalProject,
        plan: TranslationPlan,
        target_adapter: NativeProjectAdapter,
        context: Optional[AdapterContext] = None,
    ) -> CompilationResult:
        if not plan.can_proceed:
            blocking = [conflict.message for conflict in plan.conflicts if conflict.severity == "BLOCKER"]
            raise TranslationBlocked(
                "translation blocked by loss policy: " + "; ".join(blocking),
                details={
                    "conflicts": [conflict.model_dump(mode="json") for conflict in plan.conflicts]
                },
            )
        context = context or AdapterContext()
        context = context.model_copy(
            update={
                "target_application": target_adapter.application,
                "target_format": plan.target.format,
            }
        )
        generated = target_adapter.serialize(project, context)
        warnings = list(generated.warnings)
        target_project: Optional[CanonicalProject] = None
        try:
            digest = hashlib.sha256(generated.data).hexdigest()
            source = SourceData(
                path=Path(generated.filename),
                data=generated.data,
                filename=generated.filename,
                sha256=digest,
                size_bytes=len(generated.data),
            )
            payload = DecodedPayload.from_source(
                "compiler",
                source,
                generated.data,
                container="generated",
                media_type=generated.media_type,
            )
            reparse_adapter = self.adapters.get(generated.application) or target_adapter
            reparse_context = context.model_copy(
                update={
                    "target_application": generated.application,
                    "target_format": generated.format,
                }
            )
            target_project = reparse_adapter.parse(payload, reparse_context)
        except Exception as error:  # noqa: BLE001 - generated project may be host-only
            warnings.append(f"generated project could not be reparsed: {error}")
        return CompilationResult(
            generated=generated,
            plan=plan,
            source_project=project,
            target_project=target_project,
            warnings=warnings,
        )
