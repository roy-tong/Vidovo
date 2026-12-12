"""L2 codec provider contracts.

A codec provider turns a project source into a parseable payload.  It never
claims to understand the payload, and it never bypasses encryption or
authorization: unavailable and blocked are explicit outcomes.
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from pydantic import Field

from uep.interchange.errors import CodecBlocked, CodecUnavailable, ResourceLimitError
from uep.interchange.forensics.entropy import probe_encoding
from uep.interchange.forensics.report import FileFingerprint
from uep.interchange.forensics.scanner import ProjectScanner, _fingerprint_file, select_primary_file
from uep.interchange.limits import ScanLimits
from uep.interchange.model.base import InteropModel


class Authorization(InteropModel):
    """Explicit authorization for a local or vendor codec.

    ``granted`` must be set by an accountable caller.  A provider cannot grant
    itself access to protected content.
    """

    provider: str
    granted: bool = False
    subject: Optional[str] = None
    evidence: Optional[str] = None
    expires_at: Optional[str] = None


class CodecContext(InteropModel):
    limits: ScanLimits = Field(default_factory=ScanLimits)
    authorization: Optional[Authorization] = None
    application_hint: Optional[str] = None
    options: Dict[str, Any] = Field(default_factory=dict)


class SourceData(InteropModel):
    path: Path
    data: bytes
    filename: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)
    is_directory: bool = False
    files: List[FileFingerprint] = Field(default_factory=list)

    @classmethod
    def from_path(cls, path: Path, limits: Optional[ScanLimits] = None) -> "SourceData":
        limits = limits or ScanLimits()
        path = path.resolve()
        if not path.exists():
            raise FileNotFoundError(path)
        if path.is_dir():
            primary = select_primary_file(path)
            if primary is None:
                raise CodecUnavailable(
                    f"no recognized project payload in directory: {path}",
                    details={"path": str(path)},
                )
            data = _read_bounded(primary, limits)
            files = [
                _fingerprint_file(item, relative=str(item.relative_to(path)).replace("\\", "/"))
                for item in sorted(item for item in path.rglob("*") if item.is_file())
            ]
            digest = hashlib.sha256(
                "\n".join(f"{item.relative_path}:{item.sha256}" for item in files).encode("utf-8")
            ).hexdigest()
            return cls(
                path=path,
                data=data,
                filename=primary.name,
                sha256=digest,
                size_bytes=sum(item.size_bytes for item in files),
                is_directory=True,
                files=files,
            )
        data = _read_bounded(path, limits)
        fingerprint = _fingerprint_file(path)
        return cls(
            path=path,
            data=data,
            filename=path.name,
            sha256=fingerprint.sha256,
            size_bytes=fingerprint.size_bytes,
            files=[fingerprint],
        )


def _read_bounded(path: Path, limits: ScanLimits) -> bytes:
    size = path.stat().st_size
    if size > limits.max_file_bytes:
        raise ResourceLimitError(f"{path} is {size} bytes, limit is {limits.max_file_bytes}")
    return path.read_bytes()


class ProviderProbe(InteropModel):
    provider: str
    supported: bool
    score: float = Field(ge=0.0, le=100.0)
    reason: str = ""
    authorization_required: bool = False
    authorized: bool = False


class CodecCapabilities(InteropModel):
    schema_: Literal["uep.codec-capabilities/1"] = Field(
        default="uep.codec-capabilities/1", alias="schema"
    )
    name: str
    display_name: str
    reads: bool
    writes: bool
    containers: List[str] = Field(default_factory=list)
    versions: List[str] = Field(default_factory=list)
    platforms: List[str] = Field(default_factory=list)
    authorization_required: bool = False
    status: Literal["AVAILABLE", "UNAVAILABLE", "BLOCKED", "EXPERIMENTAL"] = "AVAILABLE"
    warnings: List[str] = Field(default_factory=list)


class ArchiveEntry(InteropModel):
    name: str
    size_bytes: int = Field(ge=0)
    compressed_size_bytes: int = Field(default=0, ge=0)
    is_directory: bool = False
    data: Optional[bytes] = None


class DecodedPayload(InteropModel):
    provider: str
    source_path: str
    original_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    data: bytes
    container: str
    compression: str = "none"
    encoding: str = "unknown"
    media_type: str = "application/octet-stream"
    application_hint: Optional[str] = None
    entries: List[ArchiveEntry] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)

    @classmethod
    def from_source(
        cls,
        provider: str,
        source: SourceData,
        data: bytes,
        *,
        container: str = "text",
        compression: str = "none",
        media_type: str = "application/octet-stream",
        application_hint: Optional[str] = None,
        entries: Optional[List[ArchiveEntry]] = None,
        warnings: Optional[List[str]] = None,
    ) -> "DecodedPayload":
        return cls(
            provider=provider,
            source_path=str(source.path),
            original_sha256=source.sha256,
            sha256=hashlib.sha256(data).hexdigest(),
            data=data,
            container=container,
            compression=compression,
            encoding=probe_encoding(data).encoding,
            media_type=media_type,
            application_hint=application_hint,
            entries=entries or [],
            warnings=warnings or [],
        )


class ProjectCodecProvider(ABC):
    name: str = "provider"
    display_name: str = "Provider"

    @abstractmethod
    def probe(self, source: SourceData, context: CodecContext) -> ProviderProbe:
        raise NotImplementedError

    @abstractmethod
    def decode(self, source: SourceData, context: CodecContext) -> DecodedPayload:
        raise NotImplementedError

    def encode(self, payload: DecodedPayload, context: CodecContext) -> bytes:
        raise CodecUnavailable(
            f"{self.name} does not implement encoding",
            details={"provider": self.name},
        )

    @abstractmethod
    def capabilities(self) -> CodecCapabilities:
        raise NotImplementedError

    def require_authorization(self, context: CodecContext) -> None:
        authorization = context.authorization
        if authorization is None or not authorization.granted or authorization.provider != self.name:
            raise CodecBlocked(
                f"{self.name} requires an explicit, matching authorization record",
                details={"provider": self.name},
            )
