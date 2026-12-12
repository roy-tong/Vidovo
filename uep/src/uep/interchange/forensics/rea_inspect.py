"""L1 REA container inspector, object reference graph, schema extractor and watcher."""

from __future__ import annotations

import json
import sqlite3
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple

from pydantic import Field

from uep.interchange.forensics.rea_diff import (
    ReaDiffReport,
    diff_files,
    local_tag,
    maybe_decompress_gzip,
    sha256_bytes,
    sqlite_tables,
)
from uep.interchange.limits import ScanLimits
from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import EvidenceLevel

_XML_ID_ATTRS = ("ObjectID", "ObjectUID", "ID", "Id", "id", "DbId")
_XML_REF_ATTRS = ("ObjectRef", "ObjectURef", "ref", "Ref", "SourceRef", "MediaRef")
_JSON_REF_SUFFIXES = ("_id", "Id", "_ref", "Ref")


class ContainerInspection(InteropModel):
    schema_: Literal["uep.rea-container/1"] = Field(default="uep.rea-container/1", alias="schema")
    path: str
    sha256: str
    size_bytes: int
    container: str
    compression: str = "none"
    summary: Dict[str, Any] = Field(default_factory=dict)
    members: List[Dict[str, Any]] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class ObjectGraphNode(InteropModel):
    node_id: str
    node_type: str
    path: str = ""


class ObjectGraphEdge(InteropModel):
    source_id: str
    target_id: str
    relation: str
    dangling: bool = False


class ObjectReferenceGraph(InteropModel):
    schema_: Literal["uep.rea-graph/1"] = Field(default="uep.rea-graph/1", alias="schema")
    path: str
    format: str
    node_count: int = 0
    edge_count: int = 0
    dangling_references: List[str] = Field(default_factory=list)
    nodes: List[ObjectGraphNode] = Field(default_factory=list)
    edges: List[ObjectGraphEdge] = Field(default_factory=list)


class SchemaFieldSpec(InteropModel):
    path: str
    types: List[str] = Field(default_factory=list)
    seen_in_samples: int = 0
    total_samples: int = 0
    required: bool = False
    evidence: EvidenceLevel = EvidenceLevel.OBSERVED
    example: Optional[Any] = None


class ExtractedSchemaReport(InteropModel):
    schema_: Literal["uep.rea-schema/1"] = Field(default="uep.rea-schema/1", alias="schema")
    sample_count: int
    sample_paths: List[str] = Field(default_factory=list)
    evidence: EvidenceLevel = EvidenceLevel.OBSERVED
    fields: List[SchemaFieldSpec] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class DirectorySnapshot(InteropModel):
    schema_: Literal["uep.rea-snapshot/1"] = Field(default="uep.rea-snapshot/1", alias="schema")
    root: str
    captured_at: str
    files: Dict[str, Dict[str, Any]] = Field(default_factory=dict)


class SnapshotDelta(InteropModel):
    schema_: Literal["uep.rea-delta/1"] = Field(default="uep.rea-delta/1", alias="schema")
    root: str
    added: List[str] = Field(default_factory=list)
    removed: List[str] = Field(default_factory=list)
    modified: List[str] = Field(default_factory=list)
    file_diffs: List[ReaDiffReport] = Field(default_factory=list)


def inspect_container(path: Path, *, limits: Optional[ScanLimits] = None) -> ContainerInspection:
    lim = limits or ScanLimits()
    raw = path.read_bytes()
    digest = sha256_bytes(raw)
    if raw.startswith(b"PK\x03\x04"):
        members = []
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist()[: lim.max_archive_entries]:
                members.append(
                    {
                        "name": info.filename,
                        "compressed_size": info.compress_size,
                        "uncompressed_size": info.file_size,
                        "encrypted": bool(info.flag_bits & 0x1),
                    }
                )
        return ContainerInspection(
            path=str(path),
            sha256=digest,
            size_bytes=len(raw),
            container="zip",
            compression="zip",
            summary={"member_count": len(members)},
            members=members,
        )
    if raw.startswith(b"SQLite format 3\x00"):
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            tables = sqlite_tables(conn)
            members = []
            for name in tables:
                count = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                members.append({"table": name, "row_count": int(count)})
        return ContainerInspection(
            path=str(path),
            sha256=digest,
            size_bytes=len(raw),
            container="sqlite",
            summary={"table_count": len(members)},
            members=members,
        )
    data, was_gzip = maybe_decompress_gzip(raw, lim)
    compression = "gzip" if was_gzip else "none"
    stripped = data.lstrip()
    if stripped.startswith((b"{", b"[")):
        try:
            obj = json.loads(data.decode("utf-8"))
            summary: Dict[str, Any] = {
                "uncompressed_size": len(data),
                "root_type": type(obj).__name__,
                "top_level_keys": sorted(obj.keys())[:50] if isinstance(obj, dict) else [],
            }
            return ContainerInspection(
                path=str(path),
                sha256=digest,
                size_bytes=len(raw),
                container="json",
                compression=compression,
                summary=summary,
            )
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
    if stripped.startswith(b"<"):
        try:
            root = ET.fromstring(data)
            tag_counts: Dict[str, int] = {}
            for elem in root.iter():
                tag = local_tag(elem.tag)
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
            top_tags = sorted(tag_counts.items(), key=lambda item: -item[1])[:25]
            return ContainerInspection(
                path=str(path),
                sha256=digest,
                size_bytes=len(raw),
                container="xml",
                compression=compression,
                summary={
                    "uncompressed_size": len(data),
                    "root_tag": local_tag(root.tag),
                    "element_count": sum(tag_counts.values()),
                    "top_tags": dict(top_tags),
                },
            )
        except ET.ParseError:
            pass
    return ContainerInspection(
        path=str(path),
        sha256=digest,
        size_bytes=len(raw),
        container="binary",
        compression=compression,
        summary={"magic_hex": raw[:16].hex(), "uncompressed_size": len(data)},
    )


def extract_object_graph(path: Path, *, limits: Optional[ScanLimits] = None) -> ObjectReferenceGraph:
    lim = limits or ScanLimits()
    raw = path.read_bytes()
    data, _ = maybe_decompress_gzip(raw, lim)
    stripped = data.lstrip()
    nodes: Dict[str, ObjectGraphNode] = {}
    edges: List[ObjectGraphEdge] = []

    if stripped.startswith(b"<"):
        root = ET.fromstring(data)
        for elem in root.iter():
            tag = local_tag(elem.tag)
            for attr in _XML_ID_ATTRS:
                val = elem.attrib.get(attr)
                if val and val not in nodes:
                    nodes[val] = ObjectGraphNode(node_id=val, node_type=tag, path=f"/{tag}@{attr}")
        for elem in root.iter():
            tag = local_tag(elem.tag)
            src_id = next((elem.attrib[a] for a in _XML_ID_ATTRS if a in elem.attrib), tag)
            for attr in _XML_REF_ATTRS:
                target = elem.attrib.get(attr)
                if target:
                    edges.append(
                        ObjectGraphEdge(
                            source_id=src_id,
                            target_id=target,
                            relation=attr,
                            dangling=target not in nodes,
                        )
                    )
        dangling = sorted({edge.target_id for edge in edges if edge.dangling})
        return ObjectReferenceGraph(
            path=str(path),
            format="xml",
            node_count=len(nodes),
            edge_count=len(edges),
            dangling_references=dangling,
            nodes=list(nodes.values()),
            edges=edges,
        )

    if stripped.startswith((b"{", b"[")):
        obj = json.loads(data.decode("utf-8"))

        def _collect_nodes(val: Any, p: str) -> None:
            if isinstance(val, dict):
                obj_id = val.get("id") or val.get("draft_id") or val.get("clip_id")
                if isinstance(obj_id, str) and obj_id:
                    nodes.setdefault(
                        obj_id,
                        ObjectGraphNode(
                            node_id=obj_id,
                            node_type=str(val.get("type") or p.rsplit(".", 1)[-1] or "object"),
                            path=p,
                        ),
                    )
                for k, v in val.items():
                    _collect_nodes(v, f"{p}.{k}" if p else k)
            elif isinstance(val, list):
                for idx, item in enumerate(val):
                    _collect_nodes(item, f"{p}[{idx}]")

        def _collect_edges(val: Any, p: str) -> None:
            if isinstance(val, dict):
                src = str(val.get("id") or val.get("draft_id") or p or "root")
                for k, v in val.items():
                    if k != "id" and any(k.endswith(s) for s in _JSON_REF_SUFFIXES) and isinstance(v, str) and v:
                        edges.append(
                            ObjectGraphEdge(
                                source_id=src,
                                target_id=v,
                                relation=k,
                                dangling=v not in nodes,
                            )
                        )
                    else:
                        _collect_edges(v, f"{p}.{k}" if p else k)
            elif isinstance(val, list):
                for idx, item in enumerate(val):
                    _collect_edges(item, f"{p}[{idx}]")

        _collect_nodes(obj, "$")
        _collect_edges(obj, "$")
        dangling = sorted({edge.target_id for edge in edges if edge.dangling})
        return ObjectReferenceGraph(
            path=str(path),
            format="json",
            node_count=len(nodes),
            edge_count=len(edges),
            dangling_references=dangling,
            nodes=list(nodes.values()),
            edges=edges,
        )

    return ObjectReferenceGraph(path=str(path), format="binary")


def _extract_json_field_types(obj: Any, prefix: str, seen: Dict[str, Tuple[set[str], Any]]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else k
            t_name = "null" if v is None else type(v).__name__
            types, ex = seen.setdefault(p, (set(), v if not isinstance(v, (dict, list)) else None))
            types.add(t_name)
            if ex is None and not isinstance(v, (dict, list)):
                seen[p] = (types, v)
            _extract_json_field_types(v, p, seen)
    elif isinstance(obj, list):
        for item in obj[:25]:
            _extract_json_field_types(item, f"{prefix}[]", seen)


def extract_schema(
    paths: List[Path],
    *,
    host_confirmed: bool = False,
    limits: Optional[ScanLimits] = None,
) -> ExtractedSchemaReport:
    """Infer a field-level schema across one or more JSON/XML samples with evidence levels."""

    lim = limits or ScanLimits()
    total = len(paths)
    per_path_types: Dict[str, set[str]] = {}
    per_path_counts: Dict[str, int] = {}
    per_path_examples: Dict[str, Any] = {}
    warnings: List[str] = []

    for path in paths:
        raw = path.read_bytes()
        data, _ = maybe_decompress_gzip(raw, lim)
        sample_seen: Dict[str, Tuple[set[str], Any]] = {}
        stripped = data.lstrip()
        if stripped.startswith((b"{", b"[")):
            _extract_json_field_types(json.loads(data.decode("utf-8")), "", sample_seen)
        elif stripped.startswith(b"<"):
            root = ET.fromstring(data)

            def _walk_xml(elem: ET.Element, p: str) -> None:
                tag = local_tag(elem.tag)
                cur = f"{p}/{tag}" if p else tag
                sample_seen.setdefault(cur, ({"element"}, None))
                for attr, val in elem.attrib.items():
                    sample_seen.setdefault(f"{cur}/@{attr}", ({"str"}, val))
                for child in list(elem)[:50]:
                    _walk_xml(child, cur)

            _walk_xml(root, "")
        else:
            warnings.append(f"skipped non-structured binary sample: {path}")
            continue
        for field_path, (types, example) in sample_seen.items():
            per_path_types.setdefault(field_path, set()).update(types)
            per_path_counts[field_path] = per_path_counts.get(field_path, 0) + 1
            if field_path not in per_path_examples and example is not None:
                per_path_examples[field_path] = example

    overall_evidence = (
        EvidenceLevel.CONFIRMED
        if host_confirmed and total >= 2
        else (EvidenceLevel.OBSERVED if total >= 1 else EvidenceLevel.UNKNOWN)
    )
    if total < 2:
        warnings.append(
            "single-sample schema extraction stays OBSERVED; multi-sample and host verification are required for CONFIRMED"
        )
    fields = [
        SchemaFieldSpec(
            path=field_path,
            types=sorted(per_path_types[field_path]),
            seen_in_samples=per_path_counts[field_path],
            total_samples=total,
            required=(per_path_counts[field_path] == total and total > 0),
            evidence=overall_evidence,
            example=per_path_examples.get(field_path),
        )
        for field_path in sorted(per_path_types)
    ]
    return ExtractedSchemaReport(
        sample_count=total,
        sample_paths=[str(p) for p in paths],
        evidence=overall_evidence,
        fields=fields,
        warnings=warnings,
    )


def capture_snapshot(root: Path) -> DirectorySnapshot:
    root = root.resolve()
    files: Dict[str, Dict[str, Any]] = {}
    targets = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
    for item in targets:
        rel = item.name if root.is_file() else item.relative_to(root).as_posix()
        data = item.read_bytes()
        files[rel] = {
            "sha256": sha256_bytes(data),
            "size_bytes": len(data),
            "mtime_ns": item.stat().st_mtime_ns,
        }
    return DirectorySnapshot(
        root=str(root),
        captured_at=datetime.now(timezone.utc).isoformat(),
        files=files,
    )


def diff_snapshots(
    before: DirectorySnapshot,
    after: DirectorySnapshot,
    *,
    before_root: Optional[Path] = None,
    after_root: Optional[Path] = None,
    ignore_volatile: bool = True,
) -> SnapshotDelta:
    b_keys = set(before.files)
    a_keys = set(after.files)
    added = sorted(a_keys - b_keys)
    removed = sorted(b_keys - a_keys)
    modified = sorted(
        key for key in (b_keys & a_keys) if before.files[key]["sha256"] != after.files[key]["sha256"]
    )
    diffs: List[ReaDiffReport] = []
    if before_root is not None and after_root is not None:
        for rel in modified:
            b_file = before_root if before_root.is_file() else before_root / rel
            a_file = after_root if after_root.is_file() else after_root / rel
            if b_file.is_file() and a_file.is_file():
                diffs.append(diff_files(b_file, a_file, ignore_volatile=ignore_volatile))
    return SnapshotDelta(
        root=after.root,
        added=added,
        removed=removed,
        modified=modified,
        file_diffs=diffs,
    )


def watch_project_changes(
    root: Path,
    *,
    duration_seconds: float = 5.0,
    poll_interval_seconds: float = 0.2,
    max_events: int = 10,
    on_change: Optional[Callable[[SnapshotDelta], None]] = None,
) -> List[SnapshotDelta]:
    """Poll a project file or directory for changes and emit ``SnapshotDelta`` events."""

    baseline = capture_snapshot(root)
    events: List[SnapshotDelta] = []
    deadline = time.monotonic() + max(0.0, duration_seconds)
    while time.monotonic() < deadline and len(events) < max_events:
        time.sleep(max(0.01, poll_interval_seconds))
        current = capture_snapshot(root)
        delta = diff_snapshots(baseline, current)
        if delta.added or delta.removed or delta.modified:
            events.append(delta)
            if on_change is not None:
                on_change(delta)
            baseline = current
    return events
