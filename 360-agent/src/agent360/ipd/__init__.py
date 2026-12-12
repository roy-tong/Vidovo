"""IPD research operating system for Vidovo.

The package owns the machine-readable research repository, evidence gates,
traceability checks and decision metrics. It does not create research evidence.
"""

from agent360.ipd.repository import (
    build_gate_report,
    build_status,
    build_trace_report,
    load_repository,
    validate_repository,
)

__all__ = [
    "build_gate_report",
    "build_status",
    "build_trace_report",
    "load_repository",
    "validate_repository",
]
