"""Container signatures and application hints.

No extension is trusted on its own.  Detection combines magic bytes, container
structure, filenames and content markers, and records which evidence won.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional


@dataclass(frozen=True)
class Signature:
    name: str
    magic: bytes
    container: str
    compression: str = "none"


SIGNATURES: List[Signature] = [
    Signature("zip", b"PK\x03\x04", "zip", "deflate"),
    Signature("zip-empty", b"PK\x05\x06", "zip", "none"),
    Signature("zip-spanned", b"PK\x07\x08", "zip", "deflate"),
    Signature("gzip", b"\x1f\x8b", "gzip", "gzip"),
    Signature("bzip2", b"BZh", "bzip2", "bzip2"),
    Signature("xz", b"\xfd7zXZ\x00", "xz", "xz"),
    Signature("zstd", b"\x28\xb5\x2f\xfd", "zstd", "zstd"),
    Signature("7z", b"7z\xbc\xaf\x27\x1c", "7z", "lzma"),
    Signature("rar4", b"Rar!\x1a\x07\x00", "rar", "unknown"),
    Signature("rar5", b"Rar!\x1a\x07\x01\x00", "rar", "unknown"),
    Signature("sqlite", b"SQLite format 3\x00", "sqlite", "none"),
    Signature("ole", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "ole", "none"),
    Signature("openssl-salted", b"Salted__", "openssl", "unknown"),
    Signature("pdf", b"%PDF", "pdf", "none"),
    Signature("insv", b"INSV", "insv", "none"),
]

APPLICATION_SUFFIXES = {
    ".prproj": "premiere",
    ".drp": "resolve",
    ".drt": "resolve",
    ".fcpxml": "final-cut",
    ".fcpxmld": "final-cut",
    ".fcpcp": "final-cut",
    ".otio": "otio",
    ".otioz": "otio",
    ".otiod": "otio",
    ".insprj": "insta360",
    ".insproj": "insta360",
    ".aaf": "aaf",
    ".dji": "dji",
    ".mimo": "dji",
}

PRIMARY_FILENAMES = (
    "draft_content.json",
    "draft_info.json",
    "project.json",
    "project.xml",
    "manifest.json",
)

CONTENT_MARKERS = (
    ("<PremiereData", "premiere"),
    ("<xmeml", "fcp7-xml"),
    ("<fcpxml", "final-cut"),
    ("<Resolve", "resolve"),
    ("<DaVinciResolve", "resolve"),
    ("OTIO_SCHEMA", "otio"),
    ("\u526a\u6620", "jianying"),
)

ENCRYPTION_MARKERS = (
    b"widevine",
    b"fairplay",
    b"playready",
    b"encrypted_content_key",
)

PROTECTED_CONTAINER_MARKERS = (
    b"DRM",
    b"drm_protected",
    b"content_protection",
)


def match_signature(data: bytes) -> Optional[Signature]:
    for signature in SIGNATURES:
        if data.startswith(signature.magic):
            return signature
    return None


def application_from_suffix(name: str) -> Optional[str]:
    lowered = name.lower()
    for suffix, application in APPLICATION_SUFFIXES.items():
        if lowered.endswith(suffix):
            return application
    return None


def application_from_filename(name: str) -> Optional[str]:
    lowered = name.lower()
    if lowered.endswith(("draft_content.json", "draft_info.json")):
        if "capcut" in lowered:
            return "capcut"
        return "jianying"
    return None
