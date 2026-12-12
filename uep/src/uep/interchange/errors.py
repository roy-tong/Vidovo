"""Exception hierarchy for the interoperability engine.

Every failure carries a machine-readable code so CLI and MCP callers never have
to match on prose.
"""

from __future__ import annotations


from typing import Optional


class InteropError(Exception):
    code = "INTEROP_ERROR"

    def __init__(self, message: str, *, code: str = "", details: Optional[dict] = None):
        super().__init__(message)
        if code:
            self.code = code
        self.details = details or {}


class ProjectIntakeError(InteropError):
    code = "PROJECT_INTAKE_ERROR"


class ResourceLimitError(ProjectIntakeError):
    code = "RESOURCE_LIMIT_EXCEEDED"


class CodecError(InteropError):
    code = "CODEC_ERROR"


class CodecUnavailable(CodecError):
    code = "CODEC_UNAVAILABLE"


class CodecBlocked(CodecError):
    code = "CODEC_BLOCKED"


class AdapterError(InteropError):
    code = "ADAPTER_ERROR"


class AdapterUnavailable(AdapterError):
    code = "ADAPTER_UNAVAILABLE"


class AdapterParseError(AdapterError):
    code = "ADAPTER_PARSE_ERROR"


class AdapterBlocked(AdapterError):
    code = "ADAPTER_BLOCKED"


class AdapterWriteUnavailable(AdapterBlocked):
    code = "ADAPTER_WRITE_UNAVAILABLE"


class TranslationError(InteropError):
    code = "TRANSLATION_ERROR"


class TranslationBlocked(TranslationError):
    code = "TRANSLATION_BLOCKED"


class ValidationError(InteropError):
    code = "VALIDATION_ERROR"


class MediaRelinkError(InteropError):
    code = "MEDIA_RELINK_ERROR"
