"""Codec registry and selection policy."""

from __future__ import annotations

from typing import List, Optional

from uep.interchange.codecs.authorized_local import AuthorizedLocalCodecProvider
from uep.interchange.codecs.base import (
    CodecCapabilities,
    CodecContext,
    DecodedPayload,
    ProjectCodecProvider,
    ProviderProbe,
    SourceData,
)
from uep.interchange.codecs.compression import CompressionCodecProvider
from uep.interchange.codecs.host_bridge import HostBridgeProvider
from uep.interchange.codecs.official_sdk import OfficialSdkProvider
from uep.interchange.codecs.plain import PlainCodecProvider
from uep.interchange.errors import CodecUnavailable


class CodecRegistry:
    """Ordered provider registry.

    The first supported provider wins.  Authors who need a specific provider
    can pin it through ``context.options['provider']``; an unavailable pinned
    provider raises instead of silently falling back.
    """

    def __init__(self, providers: Optional[List[ProjectCodecProvider]] = None):
        self._providers: List[ProjectCodecProvider] = list(providers or [])
        if providers is None:
            self._providers = [
                OfficialSdkProvider(),
                AuthorizedLocalCodecProvider(),
                HostBridgeProvider(),
                CompressionCodecProvider(),
                PlainCodecProvider(),
            ]

    def providers(self) -> List[ProjectCodecProvider]:
        return list(self._providers)

    def register(self, provider: ProjectCodecProvider, *, prepend: bool = False) -> None:
        if prepend:
            self._providers.insert(0, provider)
        else:
            self._providers.append(provider)

    def probes(
        self, source: SourceData, context: Optional[CodecContext] = None
    ) -> List[ProviderProbe]:
        context = context or CodecContext()
        probes: List[ProviderProbe] = []
        for provider in self._providers:
            try:
                probes.append(provider.probe(source, context))
            except Exception as error:  # noqa: BLE001 - provider boundary
                probes.append(
                    ProviderProbe(
                        provider=provider.name,
                        supported=False,
                        score=0.0,
                        reason=f"probe failed: {error}",
                    )
                )
        return sorted(probes, key=lambda probe: probe.score, reverse=True)

    def select(
        self, source: SourceData, context: Optional[CodecContext] = None
    ) -> ProjectCodecProvider:
        context = context or CodecContext()
        pinned = context.options.get("provider")
        probes = self.probes(source, context)
        provider_by_name = {provider.name: provider for provider in self._providers}
        if pinned:
            provider = provider_by_name.get(pinned)
            if provider is None:
                raise CodecUnavailable(f"unknown codec provider: {pinned}")
            probe = next((value for value in probes if value.provider == pinned), None)
            if probe is None or not probe.supported:
                raise CodecUnavailable(
                    f"pinned codec provider {pinned} cannot decode this source",
                    details={"probes": [value.model_dump() for value in probes]},
                )
            return provider
        for probe in probes:
            if probe.supported and probe.provider in provider_by_name:
                return provider_by_name[probe.provider]
        raise CodecUnavailable(
            "no codec provider can decode this project source",
            details={"probes": [value.model_dump() for value in probes]},
        )

    def decode(
        self, source: SourceData, context: Optional[CodecContext] = None
    ) -> DecodedPayload:
        context = context or CodecContext()
        provider = self.select(source, context)
        return provider.decode(source, context)

    def capabilities(self) -> List[CodecCapabilities]:
        return [provider.capabilities() for provider in self._providers]

    def describe(self) -> List[dict]:
        return [value.model_dump(mode="json", by_alias=True) for value in self.capabilities()]


def default_codec_registry() -> CodecRegistry:
    return CodecRegistry()
