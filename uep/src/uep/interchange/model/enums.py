"""Shared enums for the canonical project model and receipts."""

from __future__ import annotations

from enum import Enum


class EvidenceLevel(str, Enum):
    """How strongly a format conclusion is supported by evidence."""

    CONFIRMED = "CONFIRMED"
    OBSERVED = "OBSERVED"
    INFERRED = "INFERRED"
    UNKNOWN = "UNKNOWN"


class ProtectionStatus(str, Enum):
    """Protection state of a project payload.

    Encoding and compression are not encryption.  ``ENCRYPTED_CONFIRMED`` is
    reserved for payloads with positive cryptographic evidence.
    """

    PLAIN = "PLAIN"
    ENCODED = "ENCODED"
    COMPRESSED = "COMPRESSED"
    ENCRYPTED_CONFIRMED = "ENCRYPTED_CONFIRMED"
    PROTECTED_CONTAINER = "PROTECTED_CONTAINER"
    UNKNOWN = "UNKNOWN"


class MappingStatus(str, Enum):
    """Outcome of translating one editing feature."""

    EXACT = "EXACT"
    APPROXIMATED = "APPROXIMATED"
    BAKED = "BAKED"
    PRESERVED_OPAQUE = "PRESERVED_OPAQUE"
    DROPPED = "DROPPED"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"


class GateStatus(str, Enum):
    """Validation gate result.

    ``UNCHECKED`` is a first-class result: an untested gate must never be
    reported as passing.
    """

    PASS = "PASS"
    FAIL = "FAIL"
    UNCHECKED = "UNCHECKED"
    EXPIRED = "EXPIRED"


class MediaRelinkStatus(str, Enum):
    """Media relink outcome.  No silent binding is permitted."""

    EXACT = "EXACT"
    HASH_MATCH = "HASH_MATCH"
    CANDIDATE = "CANDIDATE"
    PROXY = "PROXY"
    UNRESOLVED = "UNRESOLVED"
    MISSING = "MISSING"
    CONFLICT = "CONFLICT"
