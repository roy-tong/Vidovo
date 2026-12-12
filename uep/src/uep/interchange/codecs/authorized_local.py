"""Authorized local codec provider.

Some applications expose a local codec on the user's machine (for example a
vendor DLL or a signed helper).  The engine supports such providers only
through an explicit, accountable authorization record and a plugin that never
ships with this repository.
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
from uep.interchange.errors import CodecBlocked, CodecUnavailable


class AuthorizedCodecPlugin(ABC):
    """A user- or vendor-supplied codec plugin.

    Plugins are never imported from an untrusted project file.  The caller
    registers a plugin object explicitly, together with an authorization record.
    """

    name: str = "authorized-local"
    application: str = "unknown"
    versions: List[str] = []
    platforms: List[str] = []

    @abstractmethod
    def probe(self, source: SourceData, context: CodecContext) -> bool:
        raise NotImplementedError

    @abstractmethod
    def decode(self, source: SourceData, context: CodecContext) -> bytes:
        raise NotImplementedError

    def encode(self, data: bytes, context: CodecContext) -> bytes:
        raise CodecUnavailable(f"{self.name} does not support encoding")


class AuthorizedLocalCodecProvider(ProjectCodecProvider):
    name = "authorized-local"
    display_name = "Authorized Local Codec"

    def __init__(self, plugins: Optional[List[AuthorizedCodecPlugin]] = None):
        self._plugins: Dict[str, AuthorizedCodecPlugin] = {}
        for plugin in plugins or []:
            self.register(plugin)

    def register(self, plugin: AuthorizedCodecPlugin) -> None:
        if not plugin.name or plugin.name == "authorized-local":
            raise ValueError("authorized codec plugin must declare a unique name")
        self._plugins[plugin.name] = plugin

    def plugins(self) -> List[AuthorizedCodecPlugin]:
        return list(self._plugins.values())

    def _match(self, source: SourceData, context: CodecContext) -> Optional[AuthorizedCodecPlugin]:
        for plugin in self._plugins.values():
            try:
                if plugin.probe(source, context):
                    return plugin
            except Exception:  # noqa: BLE001 - plugin boundary
                continue
        return None

    def probe(self, source: SourceData, context: CodecContext) -> ProviderProbe:
        plugin = self._match(source, context)
        if plugin is None:
            return ProviderProbe(
                provider=self.name,
                supported=False,
                score=0.0,
                reason="no authorized codec plugin matches this source",
                authorization_required=True,
            )
        authorized = bool(
            context.authorization
            and context.authorization.granted
            and context.authorization.provider in (self.name, plugin.name)
        )
        return ProviderProbe(
            provider=self.name,
            supported=True,
            score=95.0,
            reason=f"authorized codec plugin {plugin.name} for {plugin.application}",
            authorization_required=True,
            authorized=authorized,
        )

    def decode(self, source: SourceData, context: CodecContext) -> DecodedPayload:
        plugin = self._match(source, context)
        if plugin is None:
            raise CodecUnavailable("no authorized codec plugin matches this source")
        self._require_authorization(context, plugin)
        data = plugin.decode(source, context)
        if not isinstance(data, (bytes, bytearray)):
            raise CodecUnavailable("authorized codec plugin must return bytes")
        return DecodedPayload.from_source(
            plugin.name,
            source,
            bytes(data),
            container="authorized-local",
            compression="none",
            media_type="application/octet-stream",
            application_hint=plugin.application,
            warnings=["decoded through a user-authorized local codec"],
        )

    def encode(self, payload: DecodedPayload, context: CodecContext) -> bytes:
        plugin = self._plugins.get(str(context.options.get("plugin", "")))
        if plugin is None and len(self._plugins) == 1:
            plugin = next(iter(self._plugins.values()))
        if plugin is None:
            raise CodecUnavailable("no authorized codec plugin selected for encoding")
        self._require_authorization(context, plugin)
        encoded = plugin.encode(payload.data, context)
        if not isinstance(encoded, (bytes, bytearray)):
            raise CodecUnavailable("authorized codec plugin must return bytes")
        return bytes(encoded)

    def _require_authorization(self, context: CodecContext, plugin: AuthorizedCodecPlugin) -> None:
        authorization = context.authorization
        if (
            authorization is None
            or not authorization.granted
            or authorization.provider not in (self.name, plugin.name)
        ):
            raise CodecBlocked(
                f"codec plugin {plugin.name} requires an explicit, matching authorization record",
                details={"plugin": plugin.name, "application": plugin.application},
            )

    def capabilities(self) -> CodecCapabilities:
        plugins = self.plugins()
        return CodecCapabilities(
            name=self.name,
            display_name=self.display_name,
            reads=bool(plugins),
            writes=any(plugin.application for plugin in plugins),
            containers=["authorized-local"],
            versions=sorted({version for plugin in plugins for version in plugin.versions}),
            platforms=sorted({platform for plugin in plugins for platform in plugin.platforms}),
            authorization_required=True,
            status="EXPERIMENTAL" if plugins else "UNAVAILABLE",
            warnings=[
                "plugins are user-supplied, version-specific and must pass real host verification; "
                "no decryption or licence bypass is provided"
            ],
        )
