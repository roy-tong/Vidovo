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

ProvenanceTier = Literal["owner_declared", "host_observed", "independently_verified"]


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
    file_path: Optional[str] = None
    before_sha256: Optional[str] = None
    after_sha256: Optional[str] = None
    source_project_sha256: Optional[str] = None
    target_project_sha256: Optional[str] = None
    run_id: Optional[str] = None
    provenance: ProvenanceTier = "owner_declared"
    host_signature: Optional[str] = None
    artifacts: List[str] = Field(default_factory=list)
    notes: Optional[str] = None
    observed_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def has_execution_receipt(self) -> bool:
        """Return True when this receipt carries accountable host execution metadata."""
        has_file = bool(str(self.file_path or "").strip() or self.artifacts)
        has_hashes = bool(
            str(self.after_sha256 or "").strip()
            or str(self.before_sha256 or "").strip()
            or str(self.target_project_sha256 or "").strip()
        )
        has_version = bool(str(self.version or "").strip())
        has_run = bool(str(self.run_id or "").strip())
        return has_file and has_hashes and has_version and has_run


class HostReport(InteropModel):
    schema_: str = Field(default="uep.host-report/1", alias="schema")
    application: Optional[str] = None
    version: Optional[str] = None
    platform: Optional[str] = None
    status: GateStatus = GateStatus.UNCHECKED
    provenance: ProvenanceTier = "owner_declared"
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

    @staticmethod
    def _aggregate_provenance(items: List[HostEvidence]) -> ProvenanceTier:
        order = {"owner_declared": 0, "host_observed": 1, "independently_verified": 2}
        tiers = [item.provenance for item in items]
        if not tiers:
            return "owner_declared"
        return min(tiers, key=lambda tier: order.get(tier, 0))

    def report(
        self,
        *,
        expected_application: Optional[str] = None,
        require_verifiable_receipts: bool = True,
    ) -> HostReport:
        if not self._evidence:
            return HostReport(
                status=GateStatus.UNCHECKED,
                provenance="owner_declared",
                required_operations=list(self.REQUIRED_OPERATIONS),
                warnings=["no host evidence recorded; host verification is UNCHECKED"],
            )
        applications = {evidence.application.strip().lower() for evidence in self._evidence}
        if len(applications) > 1:
            return HostReport(
                status=GateStatus.FAIL,
                provenance=self._aggregate_provenance(self._evidence),
                required_operations=list(self.REQUIRED_OPERATIONS),
                evidence=list(self._evidence),
                warnings=["host evidence covers multiple applications; a per-application receipt is required"],
            )
        application = next(iter(applications))
        if expected_application and application != expected_application.strip().lower():
            return HostReport(
                application=application,
                status=GateStatus.FAIL,
                provenance=self._aggregate_provenance(self._evidence),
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
        warnings: List[str] = []
        provenance = self._aggregate_provenance(self._evidence)
        unverifiable = [
            ev.operation
            for ev in self._evidence
            if ev.operation in self.REQUIRED_OPERATIONS and not ev.has_execution_receipt()
        ]
        if any(evidence.status == GateStatus.FAIL for evidence in self._evidence):
            status = GateStatus.FAIL
        elif any(evidence.status == GateStatus.EXPIRED for evidence in self._evidence):
            status = GateStatus.EXPIRED
        elif not missing and all(
            evidence.status == GateStatus.PASS for evidence in self._evidence
        ):
            if require_verifiable_receipts and unverifiable:
                status = GateStatus.UNCHECKED
                warnings.append(
                    "host evidence lacks accountable receipt fields (file_path/artifacts, sha256, version, run_id) "
                    f"for operations: {', '.join(sorted(set(unverifiable)))}; keeping status UNCHECKED"
                )
            elif require_verifiable_receipts and provenance == "owner_declared":
                status = GateStatus.UNCHECKED
                warnings.append(
                    "owner_declared host evidence alone cannot pass the host gate without host_observed or "
                    "independently_verified provenance"
                )
            else:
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
            provenance=provenance,
            required_operations=list(self.REQUIRED_OPERATIONS),
            covered_operations=sorted(set(covered)),
            missing_operations=missing,
            evidence=list(self._evidence),
            warnings=warnings,
        )

    def gate(self, *, expected_application: Optional[str] = None) -> GateStatus:
        return self.report(expected_application=expected_application).status

    def artifacts(self) -> List[str]:
        return [
            artifact
            for evidence in self._evidence
            for artifact in evidence.artifacts
        ]
