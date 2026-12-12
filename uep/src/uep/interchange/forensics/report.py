"""Project intake report contract (``uep.project-intake/1``)."""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import EvidenceLevel, ProtectionStatus


class FileFingerprint(InteropModel):
    relative_path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)


class SourceFingerprint(InteropModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)
    is_directory: bool = False
    files: List[FileFingerprint] = Field(default_factory=list)


class Detection(InteropModel):
    application: str = "unknown"
    format: str = "unknown"
    container: str = "unknown"
    compression: str = "unknown"
    encoding: str = "unknown"
    protection_status: ProtectionStatus = ProtectionStatus.UNKNOWN
    version: Optional[str] = None
    platform: Optional[str] = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class Capabilities(InteropModel):
    can_inspect: bool = True
    can_decode: bool = False
    can_parse: bool = False
    can_write: bool = False


class Evidence(InteropModel):
    finding: str
    value: str
    evidence: EvidenceLevel = EvidenceLevel.UNKNOWN
    detail: Optional[str] = None


class ProjectIntakeReport(InteropModel):
    """Standardized result of L1 project forensics.

    ``detection`` describes the outermost payload.  ``inner`` describes the
    first decoded payload when the outer container is compressed or archived.
    """

    schema_: Literal["uep.project-intake/1"] = Field(
        default="uep.project-intake/1", alias="schema"
    )
    source: SourceFingerprint
    detection: Detection
    capabilities: Capabilities = Field(default_factory=Capabilities)
    warnings: List[str] = Field(default_factory=list)
    evidence: List[Evidence] = Field(default_factory=list)
    sample_files: List[str] = Field(default_factory=list)
    inner: Optional[Detection] = None
    archive_entries: List[str] = Field(default_factory=list)
