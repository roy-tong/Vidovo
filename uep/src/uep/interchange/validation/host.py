"""Real host-software verification evidence.

A generated project is not a host verification.  This module only reports
``PASS`` when an accountable host receipt covers import, open, save, reopen and
export, and every receipt is a pass.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Literal, Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import GateStatus


class HostEvidence(InteropModel):
    schema_: str = Field(default="uep.host-evidence/1", alias="schema")
    application: str
    version: Optional[str] = None
    platform: Optional[str] = None
    operation: Literal[
        "import",
        "open",
        "save",
        "reopen",
        "export",
        "roundtrip",
        "visual",
        "audio",
    ]
    status: GateStatus = GateStatus.UNCHECKED
    artifacts: List[str] = Field(default_factory=list)
    notes: Optional[str] = None
    observed_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class HostReport(InteropModel):
    schema_: str = Field(default="uep.host-report/1", alias="schema")
    application: Optional[str] = None
    version: Optional[str] = None
    platform: Optional[str] = None
    status: GateStatus = GateStatus.UNCHECKED
    required_operations: List[str] = Field(default_factory=list)
    covered_operations: List[str] = Field(default_factory=list)
    missing_operations: List[str] = Field(default_factory=list)
    evidence: List[HostEvidence] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class HostValidator:
    REQUIRED_OPERATIONS = ("import", "open", "save", "reopen", "export")

    def __init__(self, evidence: Optional[List[HostEvidence]] = None):
        self._evidence: List[HostEvidence] = list(evidence or [])

    def record(self, evidence: HostEvidence) -> None:
        self._evidence.append(evidence)

    def report(self, *, expected_application: Optional[str] = None) -> HostReport:
        if not self._evidence:
            return HostReport(
                status=GateStatus.UNCHECKED,
                required_operations=list(self.REQUIRED_OPERATIONS),
                warnings=["no host evidence recorded; host verification is UNCHECKED"],
            )
        applications = {evidence.application.strip().lower() for evidence in self._evidence}
        if len(applications) > 1:
            return HostReport(
                status=GateStatus.FAIL,
                required_operations=list(self.REQUIRED_OPERATIONS),
                evidence=list(self._evidence),
                warnings=["host evidence covers multiple applications; a per-application receipt is required"],
            )
        application = next(iter(applications))
        if expected_application and application != expected_application.strip().lower():
            return HostReport(
                application=application,
                status=GateStatus.FAIL,
                required_operations=list(self.REQUIRED_OPERATIONS),
                evidence=list(self._evidence),
                warnings=[
                    f"host evidence application {application!r} does not match expected target {expected_application!r}"
                ],
            )
        covered = [evidence.operation for evidence in self._evidence]
        missing = [
            operation
            for operation in self.REQUIRED_OPERATIONS
            if operation not in covered
        ]
        if any(evidence.status == GateStatus.FAIL for evidence in self._evidence):
            status = GateStatus.FAIL
        elif any(evidence.status == GateStatus.EXPIRED for evidence in self._evidence):
            status = GateStatus.EXPIRED
        elif not missing and all(
            evidence.status == GateStatus.PASS for evidence in self._evidence
        ):
            status = GateStatus.PASS
        else:
            status = GateStatus.UNCHECKED
        return HostReport(
            application=application,
            version=next(
                (evidence.version for evidence in self._evidence if evidence.version), None
            ),
            platform=next(
                (evidence.platform for evidence in self._evidence if evidence.platform), None
            ),
            status=status,
            required_operations=list(self.REQUIRED_OPERATIONS),
            covered_operations=sorted(set(covered)),
            missing_operations=missing,
            evidence=list(self._evidence),
        )

    def gate(self, *, expected_application: Optional[str] = None) -> GateStatus:
        return self.report(expected_application=expected_application).status

    def artifacts(self) -> List[str]:
        return [
            artifact
            for evidence in self._evidence
            for artifact in evidence.artifacts
        ]
