"""Plain payload provider: JSON, XML, text and SQLite."""

from __future__ import annotations

from typing import List

from uep.interchange.codecs.base import (
    CodecCapabilities,
    CodecContext,
    DecodedPayload,
    ProjectCodecProvider,
    ProviderProbe,
    SourceData,
)
from uep.interchange.forensics.container import inspect_container


class PlainCodecProvider(ProjectCodecProvider):
    name = "plain"
    display_name = "Plain JSON/XML/SQLite"

    def probe(self, source: SourceData, context: CodecContext) -> ProviderProbe:
        inspection = inspect_container(source.data, context.limits)
        if inspection.container == "text":
            return ProviderProbe(
                provider=self.name,
                supported=True,
                score=50.0,
                reason=f"plain {inspection.format} payload",
            )
        if inspection.container == "sqlite":
            return ProviderProbe(
                provider=self.name,
                supported=True,
                score=40.0,
                reason="SQLite database payload",
            )
        if inspection.container == "ole":
            return ProviderProbe(
                provider=self.name,
                supported=True,
                score=30.0,
                reason="OLE compound document (for example AAF)",
            )
        return ProviderProbe(
            provider=self.name,
            supported=False,
            score=0.0,
            reason=f"unsupported container: {inspection.container}",
        )

    def decode(self, source: SourceData, context: CodecContext) -> DecodedPayload:
        inspection = inspect_container(source.data, context.limits)
        media_type = {
            "json": "application/json",
            "xml": "application/xml",
            "sqlite": "application/vnd.sqlite3",
            "text": "text/plain",
        }.get(inspection.format, "application/octet-stream")
        return DecodedPayload.from_source(
            self.name,
            source,
            source.data,
            container=inspection.container,
            compression="none",
            media_type=media_type,
            application_hint=context.application_hint,
            warnings=list(inspection.warnings),
        )

    def encode(self, payload: DecodedPayload, context: CodecContext) -> bytes:
        return payload.data

    def capabilities(self) -> CodecCapabilities:
        return CodecCapabilities(
            name=self.name,
            display_name=self.display_name,
            reads=True,
            writes=True,
            containers=["text", "json", "xml", "sqlite"],
            versions=["*"],
            platforms=["any"],
            status="AVAILABLE",
        )
