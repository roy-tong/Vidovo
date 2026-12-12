"""L1 project forensics scanner.

The scanner never assumes an extension implies a format.  It fingerprints the
source, inspects the outer container, recursively decodes bounded compression
layers and reports exactly what it could and could not establish.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from uep.interchange.errors import ProjectIntakeError, ResourceLimitError
from uep.interchange.forensics.container import (
    ContainerInspection,
    inspect_container,
    text_from_inspection,
)
from uep.interchange.forensics.entropy import decode_text, probe_encoding
from uep.interchange.forensics.report import (
    Capabilities,
    Detection,
    Evidence,
    FileFingerprint,
    ProjectIntakeReport,
    SourceFingerprint,
)
from uep.interchange.forensics.signatures import (
    application_from_filename,
    application_from_suffix,
    match_signature,
)
from uep.interchange.limits import ScanLimits
from uep.interchange.model.enums import EvidenceLevel, ProtectionStatus

_KNOWN_PROJECT_SUFFIXES = (
    ".prproj",
    ".drp",
    ".drt",
    ".fcpxml",
    ".fcpxmld",
    ".otio",
    ".otioz",
    ".otiod",
    ".insprj",
    ".insproj",
    ".aaf",
    ".dji",
    ".mimo",
    ".xml",
    ".json",
)

_VERSION_PATTERNS = (
    re.compile(r'"version"\s*:\s*"?([^",}\s]+)'),
    re.compile(r'"draft_version"\s*:\s*"?([^",}\s]+)'),
    re.compile(r'"app_version"\s*:\s*"?([^",}\s]+)'),
    re.compile(r'"format_version"\s*:\s*"?([^",}\s]+)'),
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fingerprint_file(path: Path, relative: Optional[str] = None) -> FileFingerprint:
    return FileFingerprint(
        relative_path=relative or path.name,
        sha256=_sha256_file(path),
        size_bytes=path.stat().st_size,
    )


def _directory_hash(files: List[FileFingerprint]) -> str:
    payload = "\n".join(f"{item.relative_path}:{item.sha256}" for item in files)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _is_primary_candidate(path: Path) -> bool:
    name = path.name.lower()
    if name in ("draft_content.json", "draft_info.json", "project.json", "project.xml", "manifest.json"):
        return True
    return path.suffix.lower() in _KNOWN_PROJECT_SUFFIXES


def _primary_sort_key(path: Path) -> tuple:
    name = path.name.lower()
    if name == "draft_content.json":
        return (0, 0, -path.stat().st_size)
    if name == "draft_info.json":
        return (1, 0, -path.stat().st_size)
    suffix_priority = {
        ".prproj": 2,
        ".drp": 3,
        ".drt": 4,
        ".fcpxml": 5,
        ".otio": 6,
        ".otioz": 6,
        ".insprj": 7,
        ".insproj": 8,
        ".aaf": 9,
        ".xml": 10,
        ".json": 11,
    }.get(path.suffix.lower(), 20)
    return (suffix_priority, 0, -path.stat().st_size)


def _select_primary(files: List[Path]) -> Optional[Path]:
    candidates = [path for path in files if _is_primary_candidate(path)]
    if not candidates:
        return None
    return sorted(candidates, key=_primary_sort_key)[0]


def _detect_application(name: str, text: Optional[str], container: str) -> Tuple[str, float, List[Evidence]]:
    evidence: List[Evidence] = []
    application = application_from_suffix(name) or application_from_filename(name)
    if application:
        evidence.append(
            Evidence(
                finding="filename",
                value=application,
                evidence=EvidenceLevel.OBSERVED,
                detail=f"matched project filename {name}",
            )
        )
        if name.lower().endswith((".json", ".xml")) and application != "jianying":
            # Suffix hints are weak; content must confirm.
            application = None

    lowered = (text or "").lower()
    if text:
        markers = (
            ("<premieredata", "premiere"),
            ("<xmeml", "fcp7-xml"),
            ("<fcpxml", "final-cut"),
            ("<resolve", "resolve"),
            ("<davinciresolve", "resolve"),
            ("otio_schema", "otio"),
        )
        for marker, detected in markers:
            if marker in lowered:
                evidence.append(
                    Evidence(
                        finding="content-marker",
                        value=detected,
                        evidence=EvidenceLevel.OBSERVED,
                        detail=f"marker {marker!r}",
                    )
                )
                return detected, 0.95, evidence
        payload = _parse_json(text)
        if payload is not None:
            detected = _application_from_json(payload, name, evidence)
            if detected:
                return detected, 0.9, evidence
        if "insta360" in lowered and not lowered.lstrip("\ufeff \t\r\n").startswith("{"):
            evidence.append(
                Evidence(
                    finding="content-marker",
                    value="insta360",
                    evidence=EvidenceLevel.OBSERVED,
                    detail="marker 'insta360'",
                )
            )
            return "insta360", 0.85, evidence
    if application:
        return application, 0.7, evidence
    return "unknown", 0.0, evidence


def _parse_json(text: str) -> Optional[dict]:
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def _application_from_json(payload: dict, name: str, evidence: List[Evidence]) -> Optional[str]:
    lowered_name = name.lower()
    if payload.get("schema") == "uep.dji-panorama/1" or (
        payload.get("panorama") is True and "view" in payload and "media" in payload
    ):
        evidence.append(
            Evidence(
                finding="json-dji-handoff",
                value="dji",
                evidence=EvidenceLevel.OBSERVED,
                detail="uep.dji-panorama/1 handoff document",
            )
        )
        return "dji"
    if lowered_name.endswith((".insprj", ".insproj")):
        return "insta360"
    if lowered_name.endswith((".dji", ".mimo")):
        return "dji"
    if "materials" in payload and "tracks" in payload:
        app_source = str(payload.get("app_source", "")).lower()
        platform_value = payload.get("platform")
        platform = str(platform_value).lower()
        if isinstance(platform_value, dict):
            app_source = str(platform_value.get("app_source", app_source)).lower()
            platform = str(platform_value.get("os", platform)).lower()
        last_platform = payload.get("last_modified_platform")
        if isinstance(last_platform, dict):
            app_source = str(last_platform.get("app_source", app_source)).lower()
            platform = str(last_platform.get("os", platform)).lower()
        draft_name = str(payload.get("draft_name", "")).lower()
        if app_source in ("cc", "capcut") or "capcut" in platform or "capcut" in draft_name:
            evidence.append(
                Evidence(
                    finding="json-draft",
                    value="capcut",
                    evidence=EvidenceLevel.OBSERVED,
                    detail="CapCut markers in draft JSON",
                )
            )
            return "capcut"
        evidence.append(
            Evidence(
                finding="json-draft",
                value="jianying",
                evidence=EvidenceLevel.OBSERVED,
                detail="draft materials/tracks structure",
            )
        )
        return "jianying"
    if "draft" in payload and isinstance(payload.get("draft"), dict):
        return _application_from_json(payload["draft"], name, evidence)
    if "draft_content" in payload:
        # draft_info.json wrapper: inspect the nested document when it is a dict.
        nested = payload.get("draft_content")
        if isinstance(nested, dict):
            return _application_from_json(nested, name, evidence)
        return "jianying"
    if "view" in payload and ("media" in payload or "keyframes" in payload):
        evidence.append(
            Evidence(
                finding="json-spatial-project",
                value="insta360",
                evidence=EvidenceLevel.OBSERVED,
                detail="view/media keyframe structure",
            )
        )
        return "insta360"
    if "timeline" in payload and "davinci" in str(payload.get("application", "")).lower():
        return "resolve"
    if "premiere" in lowered_name:
        return "premiere"
    return None


def _detect_version(text: Optional[str], application: str) -> Tuple[Optional[str], List[Evidence]]:
    evidence: List[Evidence] = []
    if not text:
        return None, evidence
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("<"):
        try:
            import xml.etree.ElementTree as ET

            root = ET.fromstring(stripped)
            for attribute in ("Version", "version", "format"):
                value = root.attrib.get(attribute)
                if value:
                    evidence.append(
                        Evidence(
                            finding="xml-version",
                            value=str(value),
                            evidence=EvidenceLevel.OBSERVED,
                            detail=f"root attribute {attribute}",
                        )
                    )
                    return str(value), evidence
            for child_name in ("Version", "version"):
                child = root.find(child_name)
                if child is not None and child.text:
                    return child.text.strip(), evidence
        except ET.ParseError:
            pass
    payload = _parse_json(stripped)
    if payload:
        for key in ("version", "draft_version", "app_version", "format_version", "project_version"):
            value = payload.get(key)
            if isinstance(value, (str, int, float)) and str(value).strip():
                evidence.append(
                    Evidence(
                        finding="json-version",
                        value=str(value),
                        evidence=EvidenceLevel.OBSERVED,
                        detail=f"key {key}",
                    )
                )
                return str(value), evidence
    for pattern in _VERSION_PATTERNS:
        match = pattern.search(stripped)
        if match:
            return match.group(1), evidence
    return None, evidence


def _detect_platform(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    payload = _parse_json(text.lstrip("\ufeff \t\r\n"))
    if payload:
        for key in ("platform", "os", "last_modified_platform", "app_platform"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if isinstance(value, dict):
                for nested_key in ("os", "platform", "name"):
                    nested = value.get(nested_key)
                    if isinstance(nested, str) and nested.strip():
                        return nested.strip()
    return None


def _build_detection(
    name: str,
    data: bytes,
    inspection: ContainerInspection,
    text: Optional[str],
    *,
    depth: int = 0,
) -> Tuple[Detection, List[Evidence]]:
    application, confidence, evidence = _detect_application(name, text, inspection.container)
    version, version_evidence = _detect_version(text, application)
    evidence.extend(version_evidence)
    platform = _detect_platform(text)
    detection = Detection(
        application=application,
        format=inspection.format,
        container=inspection.container,
        compression=inspection.compression,
        encoding=inspection.encoding,
        protection_status=inspection.protection_status,
        version=version,
        platform=platform,
        confidence=confidence,
    )
    if inspection.container in {"zip", "gzip", "bzip2", "xz"}:
        evidence.append(
            Evidence(
                finding="container",
                value=inspection.container,
                evidence=EvidenceLevel.CONFIRMED,
                detail=f"magic bytes at depth {depth}",
            )
        )
    return detection, evidence


def _can_parse(detection: Detection) -> bool:
    if detection.protection_status in (
        ProtectionStatus.ENCRYPTED_CONFIRMED,
        ProtectionStatus.PROTECTED_CONTAINER,
    ):
        return False
    return detection.application != "unknown"


def _can_decode(detection: Detection) -> bool:
    if detection.protection_status in (
        ProtectionStatus.ENCRYPTED_CONFIRMED,
        ProtectionStatus.PROTECTED_CONTAINER,
    ):
        return False
    return detection.container in {"text", "zip", "gzip", "bzip2", "xz", "sqlite", "ole"}


class ProjectScanner:
    """Fingerprint and classify an arbitrary project file or directory."""

    def __init__(self, limits: Optional[ScanLimits] = None):
        self.limits = limits or ScanLimits()

    def scan(self, path: Path) -> ProjectIntakeReport:
        path = path.resolve()
        if not path.exists():
            raise ProjectIntakeError(f"project path does not exist: {path}")
        warnings: List[str] = []
        sample_files: List[str] = []

        if path.is_dir():
            files = sorted(item for item in path.rglob("*") if item.is_file())
            if not files:
                raise ProjectIntakeError(f"project directory contains no files: {path}")
            if len(files) > self.limits.max_archive_entries:
                raise ResourceLimitError(
                    f"project directory contains {len(files)} files, limit is {self.limits.max_archive_entries}"
                )
            fingerprints = [
                _fingerprint_file(item, relative=str(item.relative_to(path)).replace("\\", "/"))
                for item in files
            ]
            sample_files = [item.relative_path for item in fingerprints[:100]]
            source = SourceFingerprint(
                path=str(path),
                sha256=_directory_hash(fingerprints),
                size_bytes=sum(item.size_bytes for item in fingerprints),
                is_directory=True,
                files=fingerprints,
            )
            primary = _select_primary(files)
            if primary is None:
                raise ProjectIntakeError(
                    "project directory contains no recognized project file; inspect the sample manifest"
                )
            candidates = [item for item in files if _is_primary_candidate(item)]
            if len(candidates) > 1:
                warnings.append(
                    "multiple project files found; using "
                    f"{primary.relative_to(path)} as the primary payload"
                )
            data = self._read_bounded(primary)
            name = primary.name
        else:
            data = self._read_bounded(path)
            name = path.name
            fingerprint = _fingerprint_file(path)
            source = SourceFingerprint(
                path=str(path),
                sha256=fingerprint.sha256,
                size_bytes=fingerprint.size_bytes,
                is_directory=False,
                files=[fingerprint],
            )

        inspection = inspect_container(data, self.limits)
        warnings.extend(inspection.warnings)
        text = text_from_inspection(data, inspection)
        detection, evidence = _build_detection(name, data, inspection, text)

        inner_detection: Optional[Detection] = None
        if inspection.inner_bytes is not None and inspection.inner_bytes is not data:
            inner_inspection = inspect_container(inspection.inner_bytes, self.limits, depth=1)
            inner_text = text_from_inspection(inspection.inner_bytes, inner_inspection)
            inner_detection, inner_evidence = _build_detection(
                name, inspection.inner_bytes, inner_inspection, inner_text, depth=1
            )
            evidence.extend(inner_evidence)
            if inner_detection.application != "unknown":
                detection = detection.model_copy(
                    update={
                        "application": inner_detection.application,
                        "version": inner_detection.version,
                        "platform": inner_detection.platform,
                        "confidence": max(detection.confidence, inner_detection.confidence),
                    }
                )

        if detection.application == "unknown":
            warnings.append("application could not be identified from content or filename")
        if detection.protection_status == ProtectionStatus.UNKNOWN and detection.container == "binary":
            warnings.append("binary payload with no recognized container; parsing is blocked")

        capabilities = Capabilities(
            can_inspect=True,
            can_decode=_can_decode(detection),
            can_parse=_can_parse(detection),
            can_write=False,
        )
        if detection.protection_status == ProtectionStatus.ENCRYPTED_CONFIRMED:
            warnings.append(
                "encrypted project payload: use an official SDK, an authorized local codec, "
                "or export from the source application; do not bypass access controls"
            )
        elif detection.protection_status == ProtectionStatus.PROTECTED_CONTAINER:
            warnings.append(
                "protected container: a legal key or official export path is required"
            )

        return ProjectIntakeReport(
            source=source,
            detection=detection,
            capabilities=capabilities,
            warnings=warnings,
            evidence=evidence,
            sample_files=sample_files,
            inner=inner_detection,
            archive_entries=inspection.entries,
        )

    def _read_bounded(self, path: Path) -> bytes:
        size = path.stat().st_size
        if size > self.limits.max_file_bytes:
            raise ResourceLimitError(
                f"{path} is {size} bytes, limit is {self.limits.max_file_bytes}"
            )
        return path.read_bytes()


def scan_project(path: Path, limits: Optional[ScanLimits] = None) -> ProjectIntakeReport:
    return ProjectScanner(limits).scan(path)


def select_primary_file(path: Path) -> Optional[Path]:
    """Return the most likely project payload inside a directory."""

    path = path.resolve()
    if path.is_file():
        return path
    files = sorted(item for item in path.rglob("*") if item.is_file())
    return _select_primary(files)
