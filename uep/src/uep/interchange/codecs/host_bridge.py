"""Host bridge provider.

A host bridge delegates import/export to a real editing application through an
official scripting interface (Premiere UXP, Resolve Scripting API) or a signed
local helper.  The bridge is an interface, not a bundled vendor runtime.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, List, Optional

from uep.interchange.codecs.base import (
    CodecCapabilities,
    CodecContext,
    DecodedPayload,
    ProjectCodecProvider,
    ProviderProbe,
    SourceData,
)
from uep.interchange.errors import CodecUnavailable


class HostBridge(ABC):
    application: str = "unknown"
    display_name: str = "Host Bridge"

    @abstractmethod
    def probe(self, context: CodecContext) -> bool:
        raise NotImplementedError

    @abstractmethod
    def import_project(self, source: SourceData, context: CodecContext) -> bytes:
        raise NotImplementedError

    @abstractmethod
    def export_project(self, data: bytes, context: CodecContext) -> bytes:
        raise NotImplementedError


class HostBridgeProvider(ProjectCodecProvider):
    name = "host-bridge"
    display_name = "Host Application Bridge"

    def __init__(self, bridges: Optional[List[HostBridge]] = None):
        self._bridges: Dict[str, HostBridge] = {}
        for bridge in bridges or []:
            self.register(bridge)

    def register(self, bridge: HostBridge) -> None:
        self._bridges[bridge.application] = bridge

    def bridges(self) -> List[HostBridge]:
        return list(self._bridges.values())

    def _bridge(self, context: CodecContext) -> Optional[HostBridge]:
        application = context.application_hint
        if application and application in self._bridges:
            return self._bridges[application]
        for bridge in self._bridges.values():
            try:
                if bridge.probe(context):
                    return bridge
            except Exception:  # noqa: BLE001 - bridge boundary
                continue
        return None

    def probe(self, source: SourceData, context: CodecContext) -> ProviderProbe:
        bridge = self._bridge(context)
        if bridge is None:
            return ProviderProbe(
                provider=self.name,
                supported=False,
                score=0.0,
                reason="no host bridge registered",
            )
        return ProviderProbe(
            provider=self.name,
            supported=True,
            score=90.0,
            reason=f"host bridge for {bridge.application}",
        )

    def decode(self, source: SourceData, context: CodecContext) -> DecodedPayload:
        bridge = self._bridge(context)
        if bridge is None:
            raise CodecUnavailable("no host bridge registered for this application")
        data = bridge.import_project(source, context)
        if not isinstance(data, (bytes, bytearray)):
            raise CodecUnavailable("host bridge import must return bytes")
        return DecodedPayload.from_source(
            self.name,
            source,
            bytes(data),
            container="host-bridge",
            compression="none",
            media_type="application/octet-stream",
            application_hint=bridge.application,
        )

    def encode(self, payload: DecodedPayload, context: CodecContext) -> bytes:
        bridge = self._bridge(context)
        if bridge is None:
            raise CodecUnavailable("no host bridge registered for this application")
        data = bridge.export_project(payload.data, context)
        if not isinstance(data, (bytes, bytearray)):
            raise CodecUnavailable("host bridge export must return bytes")
        return bytes(data)

    def capabilities(self) -> CodecCapabilities:
        bridges = self.bridges()
        return CodecCapabilities(
            name=self.name,
            display_name=self.display_name,
            reads=bool(bridges),
            writes=bool(bridges),
            containers=["host-bridge"],
            versions=["*"],
            platforms=["host"],
            authorization_required=False,
            status="AVAILABLE" if bridges else "UNAVAILABLE",
            warnings=[] if bridges else ["no Premiere UXP or Resolve scripting bridge registered"],
        )
