"""Adapter registry and capability matrix."""

from __future__ import annotations

from typing import Dict, List, Optional

from uep.interchange.adapters.aaf_alias import AAFAdapter
from uep.interchange.adapters.base import (
    AdapterCapabilities,
    AdapterContext,
    AdapterProbe,
    GeneratedProject,
    NativeProjectAdapter,
)
from uep.interchange.adapters.capcut import CapCutAdapter
from uep.interchange.adapters.dji import DJIAdapter
from uep.interchange.adapters.insta360 import Insta360Adapter
from uep.interchange.adapters.jianying import JianyingAdapter
from uep.interchange.adapters.premiere import PremiereAdapter
from uep.interchange.adapters.resolve import ResolveAdapter
from uep.interchange.adapters.standard import (
    FCP7XMLAdapter,
    FCPXMLAdapter,
    OTIOAdapter,
)
from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.errors import AdapterUnavailable
from uep.interchange.model.project import CanonicalProject

_APPLICATION_ALIASES = {
    "finalcut": "final-cut",
    "final_cut": "final-cut",
    "final-cut-pro": "final-cut",
    "fcp": "final-cut",
    "fcpxml": "final-cut",
    "fcp7": "fcp7-xml",
    "fcp7_xml": "fcp7-xml",
    "fcp7-xml": "fcp7-xml",
    "premiere-pro": "premiere",
    "pr": "premiere",
    "davinci": "resolve",
    "davinci-resolve": "resolve",
    "drp": "resolve",
    "drt": "resolve",
    "jianying": "jianying",
    "jy": "jianying",
    "capcut": "capcut",
    "insta360": "insta360",
    "insv": "insta360",
    "insprj": "insta360",
    "insproj": "insta360",
    "dji": "dji",
    "mimo": "dji",
    "otio": "otio",
    "aaf": "aaf",
}


def normalize_application(application: Optional[str]) -> Optional[str]:
    if application is None:
        return None
    value = application.strip().lower()
    return _APPLICATION_ALIASES.get(value, value)


class AdapterRegistry:
    def __init__(self, adapters: Optional[List[NativeProjectAdapter]] = None):
        self._adapters: List[NativeProjectAdapter] = list(adapters or [])
        if adapters is None:
            self._adapters = [
                OTIOAdapter(),
                FCP7XMLAdapter(),
                FCPXMLAdapter(),
                AAFAdapter(),
                PremiereAdapter(),
                ResolveAdapter(),
                JianyingAdapter(),
                CapCutAdapter(),
                Insta360Adapter(),
                DJIAdapter(),
            ]

    def adapters(self) -> List[NativeProjectAdapter]:
        return list(self._adapters)

    def get(self, application: str) -> Optional[NativeProjectAdapter]:
        normalized = normalize_application(application)
        for adapter in self._adapters:
            if adapter.application == normalized:
                return adapter
        return None

    def probes(self, payload: DecodedPayload) -> List[AdapterProbe]:
        probes: List[AdapterProbe] = []
        for adapter in self._adapters:
            try:
                probe = adapter.probe(payload)
            except Exception as error:  # noqa: BLE001 - adapter boundary
                probe = AdapterProbe(
                    adapter=adapter.application,
                    application=adapter.application,
                    format=adapter.default_format,
                    confidence=0.0,
                    read_support=False,
                    write_support=False,
                    warnings=[f"probe failed: {error}"],
                )
            if probe is not None:
                probes.append(probe)
        return sorted(probes, key=lambda value: value.confidence, reverse=True)

    def select(
        self, payload: DecodedPayload, application: Optional[str] = None
    ) -> NativeProjectAdapter:
        if application:
            adapter = self.get(application)
            if adapter is None:
                raise AdapterUnavailable(
                    f"no adapter for application: {application}",
                    details={"application": application},
                )
            return adapter
        probes = [value for value in self.probes(payload) if value.read_support and value.confidence > 0]
        if not probes:
            research = [value for value in self.probes(payload) if value.confidence > 0]
            if research:
                adapter = self.get(research[0].application)
                if adapter is not None:
                    return adapter
            raise AdapterUnavailable(
                "no native adapter recognizes this project payload",
                details={"probes": [value.model_dump(mode="json") for value in self.probes(payload)]},
            )
        adapter = self.get(probes[0].application)
        if adapter is None:
            raise AdapterUnavailable(f"adapter disappeared during selection: {probes[0].application}")
        return adapter

    def parse(
        self,
        payload: DecodedPayload,
        context: Optional[AdapterContext] = None,
        application: Optional[str] = None,
    ) -> CanonicalProject:
        adapter = self.select(payload, application)
        context = context or AdapterContext()
        return adapter.parse(payload, context)

    def capabilities(self, application: Optional[str] = None) -> List[AdapterCapabilities]:
        if application:
            adapter = self.get(application)
            if adapter is None:
                raise AdapterUnavailable(f"no adapter for application: {application}")
            return [adapter.capabilities()]
        return [adapter.capabilities() for adapter in self._adapters]

    def matrix(self) -> Dict[str, Dict[str, str]]:
        return {
            capability.application: dict(capability.feature_support)
            for capability in self.capabilities()
        }

    def describe(self) -> List[dict]:
        return [
            capability.model_dump(mode="json", by_alias=True)
            for capability in self.capabilities()
        ]


def default_adapter_registry() -> AdapterRegistry:
    return AdapterRegistry()
