"""Safe container inspection.

ZIP/GZIP/BZIP2/XZ payloads are decoded with hard bounds.  Path traversal,
encrypted members, compression bombs and oversized members are rejected before
any parser sees the payload.
"""

from __future__ import annotations

import base64
import binascii
import bz2
import gzip
import io
import json
import lzma
import re
import zipfile
from dataclasses import dataclass, field
from typing import List, Optional

from uep.interchange.errors import ResourceLimitError
from uep.interchange.forensics.entropy import decode_text, probe_encoding, shannon_entropy
from uep.interchange.forensics.signatures import (
    ENCRYPTION_MARKERS,
    PROTECTED_CONTAINER_MARKERS,
    match_signature,
)
from uep.interchange.limits import ScanLimits
from uep.interchange.model.enums import ProtectionStatus

_BASE64_PATTERN = re.compile(r"^[A-Za-z0-9+/=\r\n]+$")


@dataclass
class ContainerInspection:
    container: str = "unknown"
    compression: str = "none"
    encoding: str = "unknown"
    format: str = "unknown"
    protection_status: ProtectionStatus = ProtectionStatus.UNKNOWN
    inner_bytes: Optional[bytes] = None
    entries: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    depth: int = 0


def _looks_like_base64(data: bytes) -> bool:
    if len(data) < 64 or len(data) % 4 != 0:
        return False
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        return False
    return bool(_BASE64_PATTERN.match(text))


def _detect_text_format(text: str) -> str:
    stripped = text.lstrip("\ufeff \t\r\n")
    if not stripped:
        return "text"
    if stripped.startswith("<"):
        return "xml"
    if stripped.startswith("{") or stripped.startswith("["):
        return "json"
    return "text"


def _protection_for(
    data: bytes,
    container: str,
    encoding: str,
    *,
    is_text: bool,
    entropy: float,
    warnings: List[str],
) -> ProtectionStatus:
    lowered = data[:65536].lower()
    if any(marker.lower() in lowered for marker in ENCRYPTION_MARKERS):
        return ProtectionStatus.ENCRYPTED_CONFIRMED
    if any(marker.lower() in lowered for marker in PROTECTED_CONTAINER_MARKERS):
        return ProtectionStatus.PROTECTED_CONTAINER
    if container == "openssl":
        return ProtectionStatus.ENCRYPTED_CONFIRMED
    if container in {"zip", "gzip", "bzip2", "xz", "zstd", "7z", "rar"}:
        return ProtectionStatus.COMPRESSED
    if is_text and _looks_like_base64(data):
        return ProtectionStatus.ENCODED
    if encoding.startswith(("utf-16", "utf-32")):
        return ProtectionStatus.ENCODED
    if is_text:
        return ProtectionStatus.PLAIN
    if entropy >= 7.5 and len(data) >= 256:
        warnings.append(
            "high entropy on an unknown payload; this is a clue, not proof of encryption"
        )
        return ProtectionStatus.UNKNOWN
    return ProtectionStatus.UNKNOWN


def _bounded_read(stream, limit: int) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ResourceLimitError(f"decoded payload exceeds {limit} bytes")
    return data


def _inspect_zip(data: bytes, limits: ScanLimits, depth: int) -> ContainerInspection:
    warnings: List[str] = []
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        return ContainerInspection(
            container="zip",
            compression="deflate",
            format="archive",
            warnings=[f"invalid zip archive: {error}"],
            depth=depth,
        )
    infos = archive.infolist()
    if len(infos) > limits.max_archive_entries:
        raise ResourceLimitError(
            f"archive contains {len(infos)} entries, limit is {limits.max_archive_entries}"
        )
    total_uncompressed = 0
    for info in infos:
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ".." in name.split("/") or (len(name) > 1 and name[1] == ":"):
            raise ResourceLimitError(f"archive entry escapes extraction root: {name}")
        if info.flag_bits & 0x1:
            return ContainerInspection(
                container="zip",
                compression="deflate",
                format="archive",
                protection_status=ProtectionStatus.ENCRYPTED_CONFIRMED,
                entries=[item.filename for item in infos],
                warnings=[f"encrypted archive member: {name}"],
                depth=depth,
            )
        total_uncompressed += info.file_size
        if info.file_size > limits.max_member_bytes:
            raise ResourceLimitError(f"archive member too large: {name}")
    if total_uncompressed > limits.max_uncompressed_bytes:
        raise ResourceLimitError(
            f"archive expands to {total_uncompressed} bytes, limit is {limits.max_uncompressed_bytes}"
        )
    if data:
        ratio = total_uncompressed / max(len(data), 1)
        if ratio > limits.max_compression_ratio and total_uncompressed > 64 * 1024:
            raise ResourceLimitError(f"archive compression ratio {ratio:.1f} exceeds limit")

    candidates = [
        info
        for info in infos
        if not info.is_dir() and not info.filename.startswith("__MACOSX")
    ]
    candidates = [info for info in candidates if not info.filename.rsplit("/", 1)[-1] == ".DS_Store"]
    if not candidates:
        return ContainerInspection(
            container="zip",
            compression="deflate",
            format="archive",
            entries=[info.filename for info in infos],
            warnings=warnings + ["archive contains no files"],
            depth=depth,
        )

    def priority(info: zipfile.ZipInfo) -> tuple[int, int]:
        name = info.filename.lower()
        basename = name.rsplit("/", 1)[-1]
        if basename in ("draft_content.json", "draft_info.json"):
            return (0, -info.file_size)
        if "/seqcontainer/" in f"/{name}":
            return (1, -info.file_size)
        if name.endswith((".xml", ".json", ".fcpxml", ".otio", ".insprj", ".insproj")):
            return (2, -info.file_size)
        return (3, -info.file_size)

    primary = sorted(candidates, key=priority)[0]
    if primary.file_size > limits.max_member_bytes:
        raise ResourceLimitError(f"primary archive member too large: {primary.filename}")
    with archive.open(primary) as stream:
        primary_bytes = _bounded_read(stream, limits.max_member_bytes)
    inner = inspect_container(primary_bytes, limits, depth + 1)
    warnings.extend(inner.warnings)
    protection = inner.protection_status
    if protection not in (
        ProtectionStatus.ENCRYPTED_CONFIRMED,
        ProtectionStatus.PROTECTED_CONTAINER,
    ):
        protection = ProtectionStatus.COMPRESSED
    return ContainerInspection(
        container="zip",
        compression="deflate",
        encoding=inner.encoding,
        format=inner.format,
        protection_status=protection,
        inner_bytes=primary_bytes,
        entries=[info.filename for info in infos],
        warnings=warnings,
        depth=depth,
    )


def _inspect_compressed(
    data: bytes,
    limits: ScanLimits,
    depth: int,
    container: str,
    decompressor,
) -> ContainerInspection:
    try:
        decoded = _bounded_read(decompressor(io.BytesIO(data)), limits.max_uncompressed_bytes)
    except (OSError, EOFError, lzma.LZMAError) as error:
        return ContainerInspection(
            container=container,
            compression=container,
            format="archive",
            warnings=[f"cannot decompress {container} payload: {error}"],
            depth=depth,
        )
    if data and len(decoded) > 64 * 1024:
        ratio = len(decoded) / max(len(data), 1)
        if ratio > limits.max_compression_ratio:
            raise ResourceLimitError(
                f"{container} compression ratio {ratio:.1f} exceeds limit"
            )
    inner = inspect_container(decoded, limits, depth + 1)
    protection = inner.protection_status
    if protection not in (
        ProtectionStatus.ENCRYPTED_CONFIRMED,
        ProtectionStatus.PROTECTED_CONTAINER,
    ):
        protection = ProtectionStatus.COMPRESSED
    return ContainerInspection(
        container=container,
        compression=container,
        encoding=inner.encoding,
        format=inner.format,
        protection_status=protection,
        inner_bytes=decoded,
        entries=inner.entries,
        warnings=inner.warnings,
        depth=depth,
    )


def inspect_container(data: bytes, limits: Optional[ScanLimits] = None, depth: int = 0) -> ContainerInspection:
    limits = limits or ScanLimits()
    if depth > limits.max_depth:
        return ContainerInspection(
            container="unknown",
            format="unknown",
            warnings=[f"container nesting exceeds {limits.max_depth} levels"],
            depth=depth,
        )
    if len(data) > limits.max_file_bytes:
        raise ResourceLimitError(f"project payload exceeds {limits.max_file_bytes} bytes")

    signature = match_signature(data)
    container = signature.container if signature else "unknown"
    compression = signature.compression if signature else "none"

    if container == "zip":
        return _inspect_zip(data, limits, depth)
    if container == "gzip":
        return _inspect_compressed(
            data, limits, depth, "gzip", lambda stream: gzip.GzipFile(fileobj=stream)
        )
    if container == "bzip2":
        return _inspect_compressed(
            data, limits, depth, "bzip2", lambda stream: bz2.BZ2File(stream)
        )
    if container == "xz":
        return _inspect_compressed(
            data, limits, depth, "xz", lambda stream: lzma.LZMAFile(stream)
        )
    if container == "zstd":
        return ContainerInspection(
            container="zstd",
            compression="zstd",
            format="archive",
            warnings=["zstd payloads require an external provider; no parser was run"],
            depth=depth,
        )
    if container in {"7z", "rar"}:
        return ContainerInspection(
            container=container,
            compression=compression,
            format="archive",
            warnings=[f"{container} payloads require an external provider; no parser was run"],
            depth=depth,
        )
    if container == "sqlite":
        return ContainerInspection(
            container="sqlite",
            compression="none",
            encoding="binary",
            format="sqlite",
            protection_status=ProtectionStatus.PLAIN,
            depth=depth,
        )
    if container == "ole":
        return ContainerInspection(
            container="ole",
            compression="none",
            encoding="binary",
            format="ole",
            protection_status=ProtectionStatus.UNKNOWN,
            depth=depth,
        )
    if container == "openssl":
        return ContainerInspection(
            container="openssl",
            compression="unknown",
            encoding="binary",
            format="encrypted",
            protection_status=ProtectionStatus.ENCRYPTED_CONFIRMED,
            warnings=["OpenSSL salted payload; a legal key/provider is required"],
            depth=depth,
        )

    encoding = probe_encoding(data)
    text = decode_text(data, encoding.encoding)
    is_text = text is not None
    text_format = _detect_text_format(text) if text is not None else "binary"
    entropy = shannon_entropy(data[: limits.entropy_sample_bytes])
    warnings: List[str] = []
    protection = _protection_for(
        data,
        container,
        encoding.encoding,
        is_text=is_text,
        entropy=entropy,
        warnings=warnings,
    )
    return ContainerInspection(
        container="text" if is_text else "binary",
        compression="none",
        encoding=encoding.encoding,
        format=text_format,
        protection_status=protection,
        inner_bytes=data if is_text else None,
        warnings=warnings,
        depth=depth,
    )


def text_from_inspection(data: bytes, inspection: ContainerInspection) -> Optional[str]:
    payload = inspection.inner_bytes if inspection.inner_bytes is not None else data
    encoding = probe_encoding(payload)
    return decode_text(payload, encoding.encoding)


def json_from_inspection(data: bytes, inspection: ContainerInspection) -> Optional[dict]:
    text = text_from_inspection(data, inspection)
    if text is None:
        return None
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def base64_decode_if_encoded(data: bytes) -> Optional[bytes]:
    if not _looks_like_base64(data):
        return None
    try:
        return base64.b64decode(data, validate=False)
    except (ValueError, binascii.Error):
        return None
