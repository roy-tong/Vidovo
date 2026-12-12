"""CapCut draft adapter.

CapCut is a separate adapter with its own version matrix and signatures.  It
does not inherit Jianying's format claims.  Only low-level JSON draft traversal
is shared; a CapCut draft is never assumed to be a Jianying draft.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Optional

from uep.interchange.adapters.base import (
    AdapterCapabilities,
    AdapterContext,
    AdapterProbe,
    GeneratedProject,
    NativeProjectAdapter,
)
from uep.interchange.adapters.jianying import JianyingParser
from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.errors import AdapterWriteUnavailable
from uep.interchange.model.enums import EvidenceLevel
from uep.interchange.model.project import CanonicalProject

_APP = "capcut"
_VERSION = "5.0"


class CapCutParser(JianyingParser):
    """CapCut-specific parser; the version matrix is independent."""

    def __init__(self, fallback_loader: Optional[Callable[[Path], bytes]] = None):
        super().__init__(fallback_loader, application=_APP, version=_VERSION)

    def load_document(self, payload: DecodedPayload) -> Optional[dict]:
        document = super().load_document(payload)
        if document is None:
            return None
        # CapCut desktop wraps the editable document under ``draft`` or
        # ``draft_content``; both are handled by the base loader.  Some
        # versions add a ``draft_info`` envelope.
        if isinstance(document.get("draft_info"), dict):
            return document["draft_info"]
        return document


class CapCutAdapter(NativeProjectAdapter):
    application = _APP
    display_name = "CapCut"
    default_format = "draft_content"

    def __init__(self, fallback_loader: Optional[Callable[[Path], bytes]] = None):
        self.parser = CapCutParser(fallback_loader)

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        text = payload.data.decode("utf-8-sig", errors="replace")
        lowered = text.lower()
        capcut_marker = any(
            marker in lowered
            for marker in (
                '"app_source": "capcut"',
                '"app_source":"capcut"',
                '"app_source": "cc"',
                '"app_source":"cc"',
                '"platform": "capcut"',
                '"platform":"capcut"',
                '"capcut"',
            )
        )
        draft_shape = '"materials"' in lowered and '"tracks"' in lowered
        if capcut_marker and draft_shape:
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format="draft_content",
                version=_VERSION,
                confidence=0.95,
                read_support=True,
                write_support=True,
                warnings=["CapCut native draft writing is not host-verified"],
            )
        return None

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        return self.parser.parse(payload, context)

    def serialize(self, project: CanonicalProject, context: AdapterContext) -> GeneratedProject:
        target = (context.target_format or self.default_format).lower()
        if target in ("fcp7_xml", "xml"):
            from uep.interchange.adapters.standard import FCP7XMLAdapter

            return FCP7XMLAdapter().serialize(project, context.model_copy(update={"target_format": "fcp7_xml"}))
        if target == "fcpxml":
            from uep.interchange.adapters.standard import FCPXMLAdapter

            return FCPXMLAdapter().serialize(project, context)
        if target in ("otio", "otio_json", "otioz"):
            from uep.interchange.adapters.standard import OTIOAdapter

            otio_format = "otioz" if target == "otioz" else "otio_json"
            return OTIOAdapter().serialize(project, context.model_copy(update={"target_format": otio_format}))
        if target in ("draft_content", "draft_info", "native", "capcut"):
            from uep.interchange.adapters.jianying import JianyingAdapter

            bridge = context.options.get("capcut_bridge")
            if callable(bridge):
                data = bridge(project, context)
                return GeneratedProject(
                    application=self.application,
                    format="draft_content",
                    version=_VERSION,
                    filename="draft_content.json",
                    media_type="application/json",
                    data=bytes(data),
                    warnings=["CapCut draft was produced by a user-supplied bridge; host verification is UNCHECKED"],
                )
            document = JianyingAdapter()._document(project)
            document["platform"] = {
                "app_source": "cc",
                "app_version": _VERSION,
                "os": "windows",
            }
            draft_info = {
                "draft_id": document["draft_id"],
                "draft_name": document["draft_name"],
                "draft_version": document["version"],
                "draft_content": document,
            }
            return GeneratedProject(
                application=self.application,
                format="draft_content",
                version=_VERSION,
                filename="draft_content.json",
                media_type="application/json",
                data=json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8"),
                package_files={
                    "draft_info.json": json.dumps(
                        draft_info, ensure_ascii=False, indent=2
                    ).encode("utf-8")
                },
                warnings=[
                    "native CapCut draft generation is UNCHECKED by the host; open, save and reopen it in CapCut",
                    "media relink paths are written without a host receipt",
                ],
                host_verification="UNCHECKED",
            )
        raise AdapterWriteUnavailable(
            "CapCut cannot compile target format %s; use FCP7 XML, FCPXML or OTIO"
            % target,
            details={"application": self.application, "target": target},
        )

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            application=self.application,
            display_name=self.display_name,
            formats=["draft_content", "draft_info", "fcp7_xml", "fcpxml", "otio_json"],
            versions=["3.x", "4.x", "5.x", "experimental"],
            reads=True,
            writes=True,
            native_read=True,
            native_write=False,
            host_bridge="CapCut host import (UNCHECKED)",
            feature_support={
                "timeline.clips": "EXACT",
                "timeline.tracks": "EXACT",
                "timeline.transitions": "APPROXIMATED",
                "effect.speed": "APPROXIMATED",
                "effect.transform": "APPROXIMATED",
                "effect.keyframes": "APPROXIMATED",
                "effect.effects": "PRESERVED_OPAQUE",
                "effect.audio": "APPROXIMATED",
                "effect.color": "PRESERVED_OPAQUE",
                "effect.caption": "APPROXIMATED",
                "spatial.camera": "BAKED",
                "metadata.vendor": "PRESERVED_OPAQUE",
                "media.assets": "EXACT",
            },
            evidence=EvidenceLevel.OBSERVED,
            platforms=["Windows", "macOS", "iOS", "Android"],
            status="EXPERIMENTAL",
            warnings=[
                "CapCut is not assumed to share Jianying's draft format or encryption",
                "native draft writing is not verified",
            ],
        )
