"""Compression provider: ZIP, GZIP, BZIP2 and XZ.

Decompression is bounded and path traversal is rejected.  Encrypted archive
members are never extracted; they surface as ``CodecBlocked``.
"""

from __future__ import annotations

import bz2
import gzip
import io
import lzma
import zipfile
from pathlib import Path
from typing import List

from uep.interchange.codecs.base import (
    ArchiveEntry,
    CodecCapabilities,
    CodecContext,
    DecodedPayload,
    ProjectCodecProvider,
    ProviderProbe,
    SourceData,
)
from uep.interchange.errors import CodecBlocked, ResourceLimitError
from uep.interchange.forensics.container import inspect_container
from uep.interchange.forensics.signatures import match_signature


class CompressionCodecProvider(ProjectCodecProvider):
    name = "compression"
    display_name = "Compression (ZIP/GZIP/BZIP2/XZ)"

    def probe(self, source: SourceData, context: CodecContext) -> ProviderProbe:
        signature = match_signature(source.data)
        if signature and signature.container in {"zip", "gzip", "bzip2", "xz"}:
            return ProviderProbe(
                provider=self.name,
                supported=True,
                score=80.0,
                reason=f"{signature.container} container",
            )
        return ProviderProbe(
            provider=self.name,
            supported=False,
            score=0.0,
            reason="not a supported compressed container",
        )

    def decode(self, source: SourceData, context: CodecContext) -> DecodedPayload:
        signature = match_signature(source.data)
        if signature is None or signature.container not in {"zip", "gzip", "bzip2", "xz"}:
            raise CodecBlocked("compression provider received an unsupported container")
        entries: List[ArchiveEntry] = []
        if signature.container == "zip":
            entries = self._read_zip_entries(source.data, context)
            inspection = inspect_container(source.data, context.limits)
        else:
            inspection = inspect_container(source.data, context.limits)
        payload = inspection.inner_bytes
        if payload is None:
            raise CodecBlocked(
                f"could not decode {signature.container} payload",
                details={"warnings": inspection.warnings},
            )
        media_type = {
            "json": "application/json",
            "xml": "application/xml",
            "sqlite": "application/vnd.sqlite3",
            "text": "text/plain",
            "binary": "application/octet-stream",
        }.get(inspection.format, "application/octet-stream")
        return DecodedPayload.from_source(
            self.name,
            source,
            payload,
            container=signature.container,
            compression=signature.compression,
            media_type=media_type,
            application_hint=context.application_hint,
            entries=entries,
            warnings=list(inspection.warnings),
        )

    def _read_zip_entries(self, data: bytes, context: CodecContext) -> List[ArchiveEntry]:
        entries: List[ArchiveEntry] = []
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as error:
            raise CodecBlocked(f"invalid zip archive: {error}") from error
        infos = archive.infolist()
        if len(infos) > context.limits.max_archive_entries:
            raise ResourceLimitError(
                f"archive contains {len(infos)} entries, limit is {context.limits.max_archive_entries}"
            )
        total = 0
        actual_total = 0
        for info in infos:
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/") or (len(name) > 1 and name[1] == ":"):
                raise ResourceLimitError(f"archive entry escapes extraction root: {name}")
            if info.flag_bits & 0x1:
                raise CodecBlocked(
                    f"archive member is encrypted: {name}",
                    details={"member": name, "provider": self.name},
                )
            if info.file_size > context.limits.max_member_bytes:
                raise ResourceLimitError(f"archive member too large: {name}")
            total += info.file_size
            if total > context.limits.max_uncompressed_bytes:
                raise ResourceLimitError("archive expands beyond the configured limit")
            entry_data = None
            if not info.is_dir():
                with archive.open(info) as stream:
                    entry_data = stream.read(context.limits.max_member_bytes + 1)
                if len(entry_data) > context.limits.max_member_bytes:
                    raise ResourceLimitError(f"archive member too large: {name}")
                actual_total += len(entry_data)
                if actual_total > context.limits.max_uncompressed_bytes:
                    raise ResourceLimitError("archive expands beyond the configured limit")
                if data and actual_total > 64 * 1024:
                    ratio = actual_total / max(len(data), 1)
                    if ratio > context.limits.max_compression_ratio:
                        raise ResourceLimitError(
                            f"archive compression ratio {ratio:.1f} exceeds limit"
                        )
            entries.append(
                ArchiveEntry(
                    name=name,
                    size_bytes=len(entry_data) if entry_data is not None else info.file_size,
                    compressed_size_bytes=info.compress_size,
                    is_directory=info.is_dir(),
                    data=entry_data,
                )
            )
        return entries

    def encode(self, payload: DecodedPayload, context: CodecContext) -> bytes:
        container = str(context.options.get("container", "zip")).lower()
        if container == "zip":
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                entries = payload.entries or [
                    ArchiveEntry(
                        name=Path(payload.source_path).name,
                        size_bytes=len(payload.data),
                        data=payload.data,
                    )
                ]
                for entry in entries:
                    if entry.is_directory or entry.data is None:
                        continue
                    archive.writestr(entry.name, entry.data)
            return buffer.getvalue()
        if container == "gzip":
            return gzip.compress(payload.data)
        if container == "bzip2":
            return bz2.compress(payload.data)
        if container == "xz":
            return lzma.compress(payload.data)
        raise CodecBlocked(f"unsupported encode container: {container}")

    def capabilities(self) -> CodecCapabilities:
        return CodecCapabilities(
            name=self.name,
            display_name=self.display_name,
            reads=True,
            writes=True,
            containers=["zip", "gzip", "bzip2", "xz"],
            versions=["*"],
            platforms=["any"],
            status="AVAILABLE",
            warnings=["encrypted archive members are never extracted"],
        )
