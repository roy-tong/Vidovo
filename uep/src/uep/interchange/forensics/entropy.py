"""Entropy and encoding probes.

High entropy is a clue, never proof of encryption.  A compressed project is
also high entropy; only cryptographic markers justify ``ENCRYPTED_CONFIRMED``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


def shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for byte in data:
        counts[byte] += 1
    length = len(data)
    entropy = 0.0
    for count in counts:
        if count:
            probability = count / length
            entropy -= probability * math.log2(probability)
    return entropy


@dataclass(frozen=True)
class EncodingProbe:
    encoding: str
    confidence: float
    bom: Optional[str] = None


def probe_encoding(data: bytes) -> EncodingProbe:
    """Identify text encoding without treating binary as text."""

    if data.startswith(b"\xef\xbb\xbf"):
        return EncodingProbe("utf-8", 1.0, "utf-8")
    if data.startswith(b"\xff\xfe\x00\x00"):
        return EncodingProbe("utf-32-le", 1.0, "utf-32-le")
    if data.startswith(b"\x00\x00\xfe\xff"):
        return EncodingProbe("utf-32-be", 1.0, "utf-32-be")
    if data.startswith(b"\xff\xfe"):
        return EncodingProbe("utf-16-le", 1.0, "utf-16-le")
    if data.startswith(b"\xfe\xff"):
        return EncodingProbe("utf-16-be", 1.0, "utf-16-be")
    if not data:
        return EncodingProbe("unknown", 0.0)
    try:
        data.decode("utf-8")
        return EncodingProbe("utf-8", 0.99)
    except UnicodeDecodeError as error:
        # A single invalid byte late in a large payload is still binary.
        if error.start < 4096 and len(data) < 4096:
            return EncodingProbe("binary", 0.9)
    if b"\x00" in data[:1024]:
        try:
            data.decode("utf-16")
            return EncodingProbe("utf-16", 0.7)
        except UnicodeDecodeError:
            pass
    return EncodingProbe("binary", 0.8)


def decode_text(data: bytes, encoding: str) -> Optional[str]:
    if encoding.startswith("utf-16"):
        codec = "utf-16-le" if encoding.endswith("le") else "utf-16-be"
        try:
            return data.decode(codec)
        except UnicodeDecodeError:
            return None
    if encoding.startswith("utf-32"):
        codec = "utf-32-le" if encoding.endswith("le") else "utf-32-be"
        try:
            return data.decode(codec)
        except UnicodeDecodeError:
            return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
