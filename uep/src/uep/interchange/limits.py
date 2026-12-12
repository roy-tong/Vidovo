"""Resource limits shared by forensics, codecs and adapters."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ScanLimits(BaseModel):
    """Hard limits for untrusted project files.

    Project files are untrusted input.  Every archive operation must enforce
    these bounds so a malformed or hostile project cannot exhaust the host.
    """

    model_config = ConfigDict(populate_by_name=True)

    max_file_bytes: int = Field(default=512 * 1024 * 1024, gt=0)
    max_scan_bytes: int = Field(default=8 * 1024 * 1024, gt=0)
    max_archive_entries: int = Field(default=10_000, gt=0)
    max_uncompressed_bytes: int = Field(default=2 * 1024 * 1024 * 1024, gt=0)
    max_member_bytes: int = Field(default=512 * 1024 * 1024, gt=0)
    max_compression_ratio: float = Field(default=200.0, gt=0)
    max_depth: int = Field(default=4, ge=1)
    entropy_sample_bytes: int = Field(default=64 * 1024, gt=0)
