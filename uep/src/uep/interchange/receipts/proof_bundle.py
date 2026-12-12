"""Proof bundle (``uep.interop-proof-bundle/1``)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Dict, List, Literal, Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.receipts.translation import InteropTranslationReceipt


class ProofArtifact(InteropModel):
    name: str
    path: str
    sha256: str
    media_type: str = "application/octet-stream"
    size_bytes: int = Field(ge=0)
    artifact_type: str = "project"


class ProofBundle(InteropModel):
    schema_: Literal["uep.interop-proof-bundle/1"] = Field(
        default="uep.interop-proof-bundle/1", alias="schema"
    )
    bundle_id: str
    receipt_id: str
    created_at: str
    source_sha256: Optional[str] = None
    target_sha256: Optional[str] = None
    artifacts: List[ProofArtifact] = Field(default_factory=list)
    gates: Dict[str, str] = Field(default_factory=dict)
    warnings: List[str] = Field(default_factory=list)
    bundle_sha256: Optional[str] = None

    def sha256(self) -> str:
        payload = self.model_dump(mode="json", by_alias=True, exclude={"bundle_sha256"})
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def with_hash(self) -> "ProofBundle":
        return self.model_copy(update={"bundle_sha256": self.sha256()})


def build_proof_bundle(
    receipt: InteropTranslationReceipt,
    artifacts: Optional[List[ProofArtifact]] = None,
    warnings: Optional[List[str]] = None,
) -> ProofBundle:
    bundle = ProofBundle(
        bundle_id="pending",
        receipt_id=receipt.receipt_id,
        created_at=datetime.now(timezone.utc).isoformat(),
        source_sha256=receipt.source.sha256,
        target_sha256=receipt.target.sha256,
        artifacts=artifacts or [],
        gates={
            "media_relink": receipt.media_relink.value,
            "structural_validation": receipt.structural_validation.value,
            "semantic_validation": receipt.semantic_validation.value,
            "host_validation": receipt.host_validation.value,
            "visual_parity": receipt.visual_parity.value,
            "audio_parity": receipt.audio_parity.value,
        },
        warnings=warnings or [],
    )
    digest = bundle.sha256()[:16]
    return bundle.model_copy(update={"bundle_id": f"bundle_{digest}"}).with_hash()
