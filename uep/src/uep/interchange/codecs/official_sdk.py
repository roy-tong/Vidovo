"""Official SDK provider.

This provider only uses SDKs that are actually installed and legally
available.  It never bundles, extracts or reverse-engineers a vendor SDK.
"""

from __future__ import annotations

import importlib.util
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

_KNOWN_SDKS: Dict[str, tuple[str, ...]] = {
    "resolve": ("DaVinciResolveScript", "fusionscript"),
    "premiere": ("uxp",),
}


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def available_sdks() -> List[str]:
    return [
        application
        for application, modules in _KNOWN_SDKS.items()
        if any(_module_available(module) for module in modules)
    ]


def _application_hint(source: SourceData, context: CodecContext) -> Optional[str]:
    if context.application_hint:
        return context.application_hint
    lowered = source.filename.lower()
    for suffix, application in (
        (".drp", "resolve"),
        (".drt", "resolve"),
        (".aaf", "aaf"),
        (".prproj", "premiere"),
        (".otio", "otio"),
        (".otioz", "otio"),
    ):
        if lowered.endswith(suffix):
            return application
    return None


class OfficialSdkProvider(ProjectCodecProvider):
    name = "official-sdk"
    display_name = "Official Vendor SDK"

    def probe(self, source: SourceData, context: CodecContext) -> ProviderProbe:
        application = _application_hint(source, context)
        decoder = context.options.get("official_sdk_decoder")
        payload = context.options.get("official_sdk_payload")
        if callable(decoder) or isinstance(payload, (bytes, bytearray)):
            return ProviderProbe(
                provider=self.name,
                supported=True,
                score=70.0,
                reason="registered official SDK decoder",
            )
        return ProviderProbe(
            provider=self.name,
            supported=False,
            score=0.0,
            reason="no official SDK decoder registered for this source",
        )

    def decode(self, source: SourceData, context: CodecContext) -> DecodedPayload:
        decoder = context.options.get("official_sdk_decoder")
        payload = context.options.get("official_sdk_payload")
        if callable(decoder):
            try:
                decoded = decoder(source, context)
            except Exception as error:  # noqa: BLE001 - SDK boundary
                raise CodecUnavailable(
                    f"official SDK decoder failed: {error}",
                    details={"provider": self.name},
                ) from error
            if not isinstance(decoded, (bytes, bytearray)):
                raise CodecUnavailable("official SDK decoder must return bytes")
            data = bytes(decoded)
        elif isinstance(payload, (bytes, bytearray)):
            data = bytes(payload)
        else:
            raise CodecUnavailable(
                "official SDK is not available for this source; install the vendor SDK "
                "or export an interchange project from the host application",
                details={"provider": self.name},
            )
        return DecodedPayload.from_source(
            self.name,
            source,
            data,
            container="official-sdk",
            compression="none",
            media_type="application/octet-stream",
            application_hint=_application_hint(source, context),
        )

    def encode(self, payload: DecodedPayload, context: CodecContext) -> bytes:
        encoder = context.options.get("official_sdk_encoder")
        if not callable(encoder):
            raise CodecUnavailable(
                "official SDK encoding is not available; use an authorized host bridge",
                details={"provider": self.name},
            )
        encoded = encoder(payload, context)
        if not isinstance(encoded, (bytes, bytearray)):
            raise CodecUnavailable("official SDK encoder must return bytes")
        return bytes(encoded)

    def capabilities(self) -> CodecCapabilities:
        sdks = available_sdks()
        return CodecCapabilities(
            name=self.name,
            display_name=self.display_name,
            reads=bool(sdks),
            writes=bool(sdks),
            containers=["official-sdk"],
            versions=["*"],
            platforms=["any"],
            authorization_required=False,
            status="AVAILABLE" if sdks else "UNAVAILABLE",
            warnings=[] if sdks else ["no official vendor SDK detected on this machine"],
        )
