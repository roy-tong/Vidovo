"""Interop project package builder.

Writes the generated project, opaque sidecars, media relink report, translation
receipt, proof bundle and a manifest into one directory.  The directory is
built in a sibling temporary directory and renamed atomically.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from pydantic import Field

from uep.interchange.errors import ResourceLimitError
from uep.interchange.media.relink import RelinkReport
from uep.interchange.model.base import InteropModel
from uep.interchange.model.project import CanonicalProject, OpaquePayload
from uep.interchange.translation.compiler import CompilationResult

if TYPE_CHECKING:
    from uep.interchange.receipts.proof_bundle import ProofBundle
    from uep.interchange.receipts.translation import InteropTranslationReceipt


class PackageArtifact(InteropModel):
    name: str
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)
    media_type: str = "application/octet-stream"
    artifact_type: str = "project"


class PackageManifest(InteropModel):
    schema_: str = Field(default="uep.interop-package/1", alias="schema")
    package_id: str
    created_at: str
    source_application: str
    target_application: str
    target_format: str
    project_file: str
    plan_sha256: Optional[str] = None
    receipt_sha256: Optional[str] = None
    proof_bundle_sha256: Optional[str] = None
    artifacts: List[PackageArtifact] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


def _artifact(path: Path, root: Path, artifact_type: str, media_type: str = "application/octet-stream") -> PackageArtifact:
    data = path.read_bytes()
    return PackageArtifact(
        name=path.name,
        path=str(path.relative_to(root)).replace("\\", "/"),
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        media_type=media_type,
        artifact_type=artifact_type,
    )


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = value.model_dump(mode="json", by_alias=True) if hasattr(value, "model_dump") else value
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _safe_segment(value: str, fallback: str = "payload") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return cleaned or fallback


def _opaque_payloads(project: CanonicalProject) -> List[OpaquePayload]:
    payloads: List[OpaquePayload] = []
    seen: set[str] = set()
    for extension in project.vendor_extensions:
        for item in extension.opaque_payloads:
            if item.payload_id not in seen:
                seen.add(item.payload_id)
                payloads.append(item)
    for clip in project.all_clips():
        for effect in clip.effects:
            if effect.opaque_payload is not None and effect.opaque_payload.payload_id not in seen:
                seen.add(effect.opaque_payload.payload_id)
                payloads.append(effect.opaque_payload)
    return payloads


class ProjectPackageBuilder:
    def build(
        self,
        output_directory: Path,
        result: CompilationResult,
        receipt: InteropTranslationReceipt,
        proof_bundle: ProofBundle,
        *,
        media_report: Optional[RelinkReport] = None,
        extra_files: Optional[Dict[str, Path]] = None,
        extra_json: Optional[Dict[str, Any]] = None,
        force: bool = False,
    ) -> PackageManifest:
        output_directory = output_directory.resolve()
        parent = output_directory.parent
        parent.mkdir(parents=True, exist_ok=True)
        if output_directory.exists() and any(output_directory.iterdir()):
            if not force:
                raise FileExistsError(
                    f"output directory is not empty: {output_directory}; pass force=True to replace it"
                )
        temporary = Path(tempfile.mkdtemp(prefix=".interop-package-", dir=parent))
        resolved_temp = temporary.resolve()
        try:
            for rel_name in [result.generated.filename, *result.generated.package_files.keys()]:
                norm = rel_name.replace("\\", "/")
                if norm.startswith("/") or ".." in norm.split("/") or (len(norm) > 1 and norm[1] == ":"):
                    raise ResourceLimitError(f"generated file escapes package root: {rel_name}")
            generated_path = result.generated.write(temporary)
            if not generated_path.resolve().is_relative_to(resolved_temp):
                raise ResourceLimitError(f"generated project escaped package root: {generated_path}")
            artifacts = [
                _artifact(generated_path, temporary, "project", result.generated.media_type)
            ]
            for name in result.generated.package_files:
                package_path = (temporary / name).resolve()
                if not package_path.is_relative_to(resolved_temp):
                    raise ResourceLimitError(f"package file escaped package root: {name}")
                if package_path.is_file():
                    artifacts.append(
                        _artifact(package_path, temporary, "package_file", "application/octet-stream")
                    )
            opaque_directory = temporary / "opaque"
            project_for_opaque = result.source_project or result.target_project
            for payload in _opaque_payloads(project_for_opaque) if project_for_opaque else []:
                if payload.raw_data is None:
                    continue
                safe_id = _safe_segment(payload.payload_id, "opaque")
                opaque_path = (opaque_directory / f"{safe_id}.bin").resolve()
                if not opaque_path.is_relative_to(resolved_temp):
                    raise ResourceLimitError(f"opaque payload escaped package root: {payload.payload_id}")
                opaque_path.parent.mkdir(parents=True, exist_ok=True)
                opaque_path.write_bytes(payload.raw_data)
                artifacts.append(
                    _artifact(
                        opaque_path,
                        temporary,
                        "opaque_payload",
                        payload.media_type,
                    )
                )
            receipt_path = temporary / "receipts" / "translation.json"
            _write_json(receipt_path, receipt)
            artifacts.append(_artifact(receipt_path, temporary, "receipt", "application/json"))
            if media_report is not None:
                media_path = temporary / "media" / "relink.json"
                _write_json(media_path, media_report)
                artifacts.append(_artifact(media_path, temporary, "media_relink", "application/json"))
            for rel_name, source_file in (extra_files or {}).items():
                norm = rel_name.replace("\\", "/")
                if norm.startswith("/") or ".." in norm.split("/") or (len(norm) > 1 and norm[1] == ":"):
                    raise ResourceLimitError(f"extra file escapes package root: {rel_name}")
                dest = (temporary / norm).resolve()
                if not dest.is_relative_to(resolved_temp):
                    raise ResourceLimitError(f"extra file escaped package root: {rel_name}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_file, dest)
                artifact_kind = "baked_media" if norm.startswith("media/baked/") else "copied_media"
                media_type = "video/mp4" if dest.suffix.lower() == ".mp4" else "application/octet-stream"
                artifacts.append(_artifact(dest, temporary, artifact_kind, media_type))
            for rel_name, json_payload in (extra_json or {}).items():
                norm = rel_name.replace("\\", "/")
                if norm.startswith("/") or ".." in norm.split("/") or (len(norm) > 1 and norm[1] == ":"):
                    raise ResourceLimitError(f"extra json escapes package root: {rel_name}")
                dest = (temporary / norm).resolve()
                if not dest.is_relative_to(resolved_temp):
                    raise ResourceLimitError(f"extra json escaped package root: {rel_name}")
                _write_json(dest, json_payload)
                artifacts.append(_artifact(dest, temporary, "metadata", "application/json"))
            # Populate proof bundle with the actual package artifacts before writing.
            if not proof_bundle.artifacts:
                from uep.interchange.receipts.proof_bundle import ProofArtifact

                proof_artifacts = [
                    ProofArtifact(
                        name=item.name,
                        path=item.path,
                        sha256=item.sha256,
                        media_type=item.media_type,
                        size_bytes=item.size_bytes,
                        artifact_type=item.artifact_type,
                    )
                    for item in artifacts
                ]
                proof_bundle = proof_bundle.model_copy(
                    update={"artifacts": proof_artifacts}
                ).with_hash()
            proof_path = temporary / "receipts" / "proof_bundle.json"
            _write_json(proof_path, proof_bundle)
            artifacts.append(_artifact(proof_path, temporary, "proof_bundle", "application/json"))
            manifest = PackageManifest(
                package_id=f"package_{receipt.receipt_id}",
                created_at=datetime.now(timezone.utc).isoformat(),
                source_application=result.plan.source.source_application,
                target_application=result.plan.target.application,
                target_format=result.plan.target.format,
                project_file=generated_path.name,
                plan_sha256=result.plan.plan_sha256,
                receipt_sha256=receipt.receipt_sha256,
                proof_bundle_sha256=proof_bundle.bundle_sha256,
                artifacts=artifacts,
                warnings=result.warnings,
            )
            _write_json(temporary / "manifest.json", manifest)
            backup: Optional[Path] = None
            if output_directory.exists():
                backup = Path(tempfile.mkdtemp(prefix=".interop-backup-", dir=parent))
                shutil.rmtree(backup)
                os.replace(output_directory, backup)
            try:
                os.replace(temporary, output_directory)
            except BaseException:
                if backup is not None and backup.exists() and not output_directory.exists():
                    os.replace(backup, output_directory)
                raise
            if backup is not None and backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
            return manifest
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
