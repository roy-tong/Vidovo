"""L3 native project adapter contract."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from pydantic import Field

from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.errors import AdapterWriteUnavailable
from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import EvidenceLevel
from uep.interchange.model.project import CanonicalProject


class AdapterContext(InteropModel):
    source_path: Optional[str] = None
    source_application: Optional[str] = None
    source_version: Optional[str] = None
    platform: Optional[str] = None
    target_application: Optional[str] = None
    target_version: Optional[str] = None
    target_format: Optional[str] = None
    media_root: Optional[str] = None
    options: Dict[str, Any] = Field(default_factory=dict)


class AdapterProbe(InteropModel):
    adapter: str
    application: str
    format: str
    version: Optional[str] = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    read_support: bool = True
    write_support: bool = False
    warnings: List[str] = Field(default_factory=list)


class AdapterCapabilities(InteropModel):
    schema_: Literal["uep.adapter-capabilities/1"] = Field(
        default="uep.adapter-capabilities/1", alias="schema"
    )
    application: str
    display_name: str
    formats: List[str] = Field(default_factory=list)
    read_formats: List[str] = Field(default_factory=list)
    exchange_write_formats: List[str] = Field(default_factory=list)
    native_write_formats: List[str] = Field(default_factory=list)
    versions: List[str] = Field(default_factory=list)
    reads: bool = False
    writes: bool = False
    native_read: bool = False
    native_write: bool = False
    host_bridge: Optional[str] = None
    host_bridge_available: bool = False
    feature_support: Dict[str, str] = Field(default_factory=dict)
    evidence: EvidenceLevel = EvidenceLevel.UNKNOWN
    platforms: List[str] = Field(default_factory=list)
    status: Literal["AVAILABLE", "EXPERIMENTAL", "UNAVAILABLE", "BLOCKED", "RESEARCH_ONLY"] = (
        "UNAVAILABLE"
    )
    warnings: List[str] = Field(default_factory=list)


class GeneratedProject(InteropModel):
    application: str
    format: str
    version: Optional[str] = None
    filename: str
    media_type: str = "application/octet-stream"
    data: bytes = b""
    package_files: Dict[str, bytes] = Field(default_factory=dict)
    warnings: List[str] = Field(default_factory=list)
    host_verification: Literal["UNCHECKED", "PASS", "FAIL"] = "UNCHECKED"

    def write(self, directory: Path) -> Path:
        """Write the generated project atomically."""

        directory = directory.resolve()
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / self.filename
        temporary = destination.with_name(f".{destination.name}.tmp")
        temporary.write_bytes(self.data)
        os.replace(temporary, destination)
        for name, content in self.package_files.items():
            relative = Path(name)
            if relative.is_absolute() or ".." in relative.parts:
                raise AdapterWriteUnavailable(f"package file escapes output directory: {name}")
            target = directory / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            package_temporary = target.with_name(f".{target.name}.tmp")
            package_temporary.write_bytes(content)
            os.replace(package_temporary, target)
        return destination


class NativeProjectAdapter(ABC):
    application: str = "unknown"
    display_name: str = "Unknown Adapter"
    default_format: str = "unknown"

    @abstractmethod
    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        raise NotImplementedError

    @abstractmethod
    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        raise NotImplementedError

    def serialize(self, project: CanonicalProject, context: AdapterContext) -> GeneratedProject:
        raise AdapterWriteUnavailable(
            f"{self.application} native project writing is not verified",
            details={"application": self.application, "format": context.target_format},
        )

    def validate(self, project: CanonicalProject) -> List[str]:
        return project.validate_references()

    def native_document(self, payload: DecodedPayload, context: Optional[AdapterContext] = None):
        """Expose a structural native object graph for forensics and future parsers."""

        from uep.interchange.adapters.native_document import build_native_document

        context = context or AdapterContext()
        return build_native_document(
            payload,
            application=self.application,
            version=context.source_version,
            platform=context.platform,
            native_format=self.default_format,
        )

    @abstractmethod
    def capabilities(self) -> AdapterCapabilities:
        raise NotImplementedError

    def supports_format(self, target_format: Optional[str]) -> bool:
        if target_format is None:
            return self.capabilities().writes
        return target_format in self.capabilities().formats and self.capabilities().writes
