"""Multi-level media relink.

Resolution order is explicit and every binding records how it was made:

1. original absolute path with a matching SHA-256;
2. project-relative path;
3. user-authorized search roots by basename and media characteristics;
4. content fingerprint (SHA-256) across search roots;
5. proxy/original mapping.

A basename match is a candidate, never a silent binding.  Unresolved media
stays visible in the receipt.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from pydantic import Field

from uep.interchange.errors import MediaRelinkError
from uep.interchange.media.fingerprint import MediaFingerprint, fingerprint_media
from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import MediaRelinkStatus
from uep.interchange.model.project import CanonicalProject, MediaAsset


class RelinkRecord(InteropModel):
    asset_id: str
    original_path: Optional[str] = None
    resolved_path: Optional[str] = None
    method: str = "none"
    status: MediaRelinkStatus = MediaRelinkStatus.UNRESOLVED
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    sha256_match: bool = False
    candidate_count: int = Field(default=0, ge=0)
    warnings: List[str] = Field(default_factory=list)


class RelinkReport(InteropModel):
    schema_: str = Field(default="uep.media-relink/1", alias="schema")
    project_id: str
    project_root: Optional[str] = None
    search_roots: List[str] = Field(default_factory=list)
    records: List[RelinkRecord] = Field(default_factory=list)
    status: str = "UNRESOLVED"
    warnings: List[str] = Field(default_factory=list)

    def gate(self) -> str:
        return self.status


def _path_from_uri(uri: str) -> Optional[Path]:
    if not uri:
        return None
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        return Path(unquote(parsed.path))
    if parsed.scheme in ("", "relative"):
        return Path(uri)
    return None


class MediaRelinker:
    def __init__(self, search_roots: Optional[List[Path]] = None, *, max_candidates: int = 32):
        self.search_roots = [path.resolve() for path in (search_roots or []) if path.exists()]
        self.max_candidates = max_candidates
        self._fingerprints: Dict[str, MediaFingerprint] = {}

    def relink(
        self,
        project: CanonicalProject,
        *,
        project_root: Optional[Path] = None,
    ) -> RelinkReport:
        project_root = project_root.resolve() if project_root else None
        records: List[RelinkRecord] = []
        warnings: List[str] = []
        for asset in project.media_assets:
            record = self._relink_asset(asset, project_root)
            records.append(record)
            if record.status in (MediaRelinkStatus.CONFLICT, MediaRelinkStatus.MISSING):
                warnings.append(f"{asset.asset_id}: {record.status.value} ({record.method})")
            elif record.status == MediaRelinkStatus.CANDIDATE:
                warnings.append(
                    f"{asset.asset_id}: basename candidate requires confirmation ({record.resolved_path})"
                )
        status = "PASS"
        if any(record.status == MediaRelinkStatus.CONFLICT for record in records) or any(
            record.status == MediaRelinkStatus.MISSING for record in records
        ):
            status = "FAIL"
        elif any(
            record.status in (MediaRelinkStatus.CANDIDATE, MediaRelinkStatus.UNRESOLVED)
            for record in records
        ):
            status = "PARTIAL"
        return RelinkReport(
            project_id=project.project_id,
            project_root=str(project_root) if project_root else None,
            search_roots=[str(path) for path in self.search_roots],
            records=records,
            status=status,
            warnings=warnings,
        )

    def _relink_asset(self, asset: MediaAsset, project_root: Optional[Path]) -> RelinkRecord:
        original = asset.original_paths[0] if asset.original_paths else asset.uri
        candidate = _path_from_uri(original)
        record = RelinkRecord(asset_id=asset.asset_id, original_path=str(candidate) if candidate else original)
        if candidate is not None and candidate.is_file():
            fingerprint = self._fingerprint(candidate)
            if asset.sha256 is None or fingerprint.sha256 == asset.sha256:
                return record.model_copy(
                    update={
                        "resolved_path": str(candidate.resolve()),
                        "method": "absolute_path",
                        "status": MediaRelinkStatus.EXACT,
                        "confidence": 1.0,
                        "sha256_match": asset.sha256 is not None,
                        "candidate_count": 1,
                    }
                )
            record = record.model_copy(
                update={
                    "method": "absolute_path_hash_mismatch",
                    "status": MediaRelinkStatus.CONFLICT,
                    "confidence": 0.0,
                    "candidate_count": 1,
                    "warnings": ["absolute path exists but content hash does not match"],
                }
            )
        if project_root is not None and candidate is not None:
            relative_candidates: List[Path] = []
            if not candidate.is_absolute():
                rel_full = (project_root / candidate).resolve()
                if rel_full.is_relative_to(project_root):
                    relative_candidates.append(rel_full)
            relative_candidates.append(project_root / candidate.name)
            for relative in relative_candidates:
                if relative.is_file():
                    fingerprint = self._fingerprint(relative)
                    if asset.sha256 is None or fingerprint.sha256 == asset.sha256:
                        return record.model_copy(
                            update={
                                "resolved_path": str(relative.resolve()),
                                "method": "project_relative_path",
                                "status": MediaRelinkStatus.EXACT,
                                "confidence": 0.95,
                                "sha256_match": asset.sha256 is not None,
                                "candidate_count": 1,
                            }
                        )
        name = candidate.name if candidate is not None else Path(original).name
        basename_candidates = self._find_by_name(name)
        if len(basename_candidates) == 1:
            resolved = basename_candidates[0]
            fingerprint = self._fingerprint(resolved)
            hash_match = asset.sha256 is not None and fingerprint.sha256 == asset.sha256
            characteristic_match = self._characteristics_match(asset, fingerprint)
            if hash_match:
                return record.model_copy(
                    update={
                        "resolved_path": str(resolved.resolve()),
                        "method": "content_fingerprint",
                        "status": MediaRelinkStatus.HASH_MATCH,
                        "confidence": 1.0,
                        "sha256_match": True,
                        "candidate_count": 1,
                    }
                )
            if characteristic_match:
                return record.model_copy(
                    update={
                        "resolved_path": str(resolved.resolve()),
                        "method": "search_root_basename",
                        "status": MediaRelinkStatus.CANDIDATE,
                        "confidence": 0.6,
                        "sha256_match": False,
                        "candidate_count": 1,
                        "warnings": ["basename and media characteristics match; user confirmation required"],
                    }
                )
            return record.model_copy(
                update={
                    "resolved_path": str(resolved.resolve()),
                    "method": "search_root_basename_hash_mismatch",
                    "status": MediaRelinkStatus.CONFLICT,
                    "confidence": 0.0,
                    "candidate_count": 1,
                    "warnings": ["basename matches but content differs"],
                }
            )
        if len(basename_candidates) > 1:
            return record.model_copy(
                update={
                    "method": "search_root_basename",
                    "status": MediaRelinkStatus.CONFLICT,
                    "confidence": 0.0,
                    "candidate_count": len(basename_candidates),
                    "warnings": ["multiple same-named media files; manual choice required"],
                }
            )
        content_match = self._find_by_content(asset.sha256)
        if content_match is not None:
            return record.model_copy(
                update={
                    "resolved_path": str(content_match.resolve()),
                    "method": "content_fingerprint",
                    "status": MediaRelinkStatus.HASH_MATCH,
                    "confidence": 1.0,
                    "sha256_match": True,
                    "candidate_count": 1,
                }
            )
        if asset.proxy_of:
            return record.model_copy(
                update={
                    "method": "proxy_original_mapping",
                    "status": MediaRelinkStatus.PROXY,
                    "confidence": 0.5,
                    "warnings": ["asset is a proxy; original binding is unresolved"],
                }
            )
        if record.status == MediaRelinkStatus.CONFLICT:
            return record
        return record.model_copy(
            update={
                "method": "none",
                "status": MediaRelinkStatus.MISSING,
                "confidence": 0.0,
            }
        )

    def _fingerprint(self, path: Path) -> MediaFingerprint:
        key = str(path.resolve())
        if key not in self._fingerprints:
            self._fingerprints[key] = fingerprint_media(path)
        return self._fingerprints[key]

    def _find_by_name(self, name: str) -> List[Path]:
        found: List[Path] = []
        if not name:
            return found
        for root in self.search_roots:
            for dirpath, _, filenames in os.walk(root):
                if name in filenames:
                    candidate = Path(dirpath) / name
                    if candidate.is_file():
                        found.append(candidate)
                        if len(found) >= self.max_candidates:
                            return found
        return found

    def _find_by_content(self, sha256: Optional[str]) -> Optional[Path]:
        if not sha256:
            return None
        for root in self.search_roots:
            for candidate in root.rglob("*"):
                if not candidate.is_file():
                    continue
                try:
                    if self._fingerprint(candidate).sha256 == sha256:
                        return candidate
                except OSError:
                    continue
        return None

    def _characteristics_match(self, asset: MediaAsset, fingerprint: MediaFingerprint) -> bool:
        checks = []
        if asset.duration_ns and fingerprint.duration_ns:
            rate = asset.frame_rate or fingerprint.frame_rate
            tolerance_ns = 1_000_000
            if rate is not None:
                tolerance_ns = max(tolerance_ns, round(float(rate.frame_duration_ns)))
            checks.append(abs(asset.duration_ns - fingerprint.duration_ns) <= tolerance_ns)
        if asset.width and fingerprint.width:
            checks.append(asset.width == fingerprint.width)
        if asset.height and fingerprint.height:
            checks.append(asset.height == fingerprint.height)
        return all(checks) if checks else True


def apply_relink(
    project: CanonicalProject,
    report: RelinkReport,
    *,
    allow_candidates: bool = False,
) -> CanonicalProject:
    """Return a project with resolved media URIs.

    Candidate matches require ``allow_candidates=True``; conflicts or missing
    media always raise.  This function never silently binds media.
    """

    resolved = {record.asset_id: record for record in report.records}
    assets: List[MediaAsset] = []
    updated_uris: Dict[str, str] = {}
    for asset in project.media_assets:
        record = resolved.get(asset.asset_id)
        if record is None or record.resolved_path is None:
            if record and record.status not in (MediaRelinkStatus.MISSING, MediaRelinkStatus.UNRESOLVED):
                raise MediaRelinkError(f"media relink failed for {asset.asset_id}: {record.status.value}")
            assets.append(asset)
            continue
        if record.status in (MediaRelinkStatus.CONFLICT, MediaRelinkStatus.MISSING, MediaRelinkStatus.UNRESOLVED):
            raise MediaRelinkError(f"media relink failed for {asset.asset_id}: {record.status.value}")
        if record.status == MediaRelinkStatus.CANDIDATE and not allow_candidates:
            raise MediaRelinkError(
                f"media relink for {asset.asset_id} is a candidate; explicit confirmation is required"
            )
        new_uri = Path(record.resolved_path).as_uri()
        updated_uris[asset.asset_id] = new_uri
        assets.append(
            asset.model_copy(
                update={
                    "uri": new_uri,
                    "original_paths": [record.resolved_path],
                }
            )
        )
    representations = [
        representation.model_copy(update={"uri": updated_uris[representation.asset_id]})
        if representation.asset_id in updated_uris
        else representation
        for representation in project.media_representations
    ]
    return project.model_copy(
        update={"media_assets": assets, "media_representations": representations}
    )


def _safe_media_segment(value: str, fallback: str = "asset") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return cleaned or fallback


def apply_media_policy(
    project: CanonicalProject,
    report: RelinkReport,
    policy: str = "relink",
    *,
    final_package_root: Optional[Path] = None,
    allow_candidates: bool = False,
) -> Tuple[CanonicalProject, Dict[str, Path], List[str]]:
    """Apply ``relink``, ``copy`` or ``reference`` policy to verified media.

    Unlike ``apply_relink`` (which raises on any missing/conflict asset), this
    helper updates only verified (``EXACT`` / ``HASH_MATCH``) bindings and leaves
    unresolved/conflict assets untouched so ``media_relink`` remains faithfully
    reported as ``FAIL`` or ``PARTIAL`` without silent fallback.
    """

    normalized = (policy or "relink").strip().lower()
    if normalized not in ("relink", "copy", "reference"):
        raise MediaRelinkError(f"unsupported media policy: {policy}")
    if normalized == "reference":
        return project, {}, []

    resolved = {record.asset_id: record for record in report.records}
    assets: List[MediaAsset] = []
    updated_uris: Dict[str, str] = {}
    copied_files: Dict[str, Path] = {}
    used_rel_paths: set[str] = set()
    warnings: List[str] = []

    for asset in project.media_assets:
        record = resolved.get(asset.asset_id)
        acceptable = (
            record is not None
            and record.resolved_path is not None
            and (
                record.status in (MediaRelinkStatus.EXACT, MediaRelinkStatus.HASH_MATCH)
                or (allow_candidates and record.status == MediaRelinkStatus.CANDIDATE)
            )
        )
        if not acceptable:
            assets.append(asset)
            continue

        assert record is not None and record.resolved_path is not None
        source_file = Path(record.resolved_path).resolve()
        if normalized == "copy" and final_package_root is not None and source_file.is_file():
            safe_id = _safe_media_segment(asset.asset_id, "asset")
            safe_name = _safe_media_segment(source_file.name, "media.bin")
            rel_path = f"media/assets/{safe_id}_{safe_name}"
            counter = 1
            while rel_path in used_rel_paths:
                rel_path = f"media/assets/{safe_id}_{counter}_{safe_name}"
                counter += 1
            used_rel_paths.add(rel_path)
            copied_files[rel_path] = source_file
            destination_path = (final_package_root.resolve() / rel_path)
            new_uri = destination_path.as_uri()
            updated_uris[asset.asset_id] = new_uri
            meta = dict(asset.metadata)
            meta["copied_from"] = str(source_file)
            meta["package_relative_path"] = rel_path
            assets.append(
                asset.model_copy(
                    update={
                        "uri": new_uri,
                        "original_paths": [str(destination_path)],
                        "metadata": meta,
                    }
                )
            )
        else:
            if normalized == "copy" and not source_file.is_file():
                warnings.append(f"media copy skipped for {asset.asset_id}: source file disappeared")
            new_uri = source_file.as_uri()
            updated_uris[asset.asset_id] = new_uri
            assets.append(
                asset.model_copy(
                    update={
                        "uri": new_uri,
                        "original_paths": [str(source_file)],
                    }
                )
            )

    representations = [
        representation.model_copy(update={"uri": updated_uris[representation.asset_id]})
        if representation.asset_id in updated_uris
        else representation
        for representation in project.media_representations
    ]
    updated_project = project.model_copy(
        update={"media_assets": assets, "media_representations": representations}
    )
    return updated_project, copied_files, warnings
