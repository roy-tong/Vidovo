"""L1 REA structured diffing (binary, JSON, XML/PRPROJ, SQLite, ZIP)."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import Field

from uep.interchange.limits import ScanLimits
from uep.interchange.model.base import InteropModel

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_VOLATILE_KEY_PARTS = (
    "timestamp",
    "modified",
    "updated_at",
    "last_saved",
    "tm_draft_modified",
    "tm_draft_create",
    "save_time",
    "mtime",
    "uuid",
    "guid",
    "session_id",
)
_NAMESPACE_RE = re.compile(r"\{[^}]+\}")


class ReaDiffChange(InteropModel):
    kind: Literal["added", "removed", "changed", "byte_range"]
    path: str
    before: Optional[Any] = None
    after: Optional[Any] = None


class ReaDiffReport(InteropModel):
    schema_: Literal["uep.rea-diff/1"] = Field(default="uep.rea-diff/1", alias="schema")
    mode: Literal["binary", "json", "xml", "sqlite", "zip"]
    before_path: str
    after_path: str
    before_sha256: str
    after_sha256: str
    before_size_bytes: int
    after_size_bytes: int
    identical: bool = False
    changes: List[ReaDiffChange] = Field(default_factory=list)
    filtered_volatile_paths: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_volatile_key(path: str, before: Any, after: Any) -> bool:
    leaf = path.rsplit(".", 1)[-1].rsplit("/", 1)[-1].lstrip("@").lower()
    if any(part in leaf for part in _VOLATILE_KEY_PARTS):
        return True
    if (
        isinstance(before, str)
        and isinstance(after, str)
        and _UUID_RE.match(before)
        and _UUID_RE.match(after)
    ):
        return True
    return False


def maybe_decompress_gzip(data: bytes, limits: ScanLimits) -> Tuple[bytes, bool]:
    if not data.startswith(b"\x1f\x8b"):
        return data, False
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
        out = gz.read(limits.max_uncompressed_bytes + 1)
    if len(out) > limits.max_uncompressed_bytes:
        raise ValueError("gzip payload exceeds ScanLimits.max_uncompressed_bytes")
    return out, True


def local_tag(tag: str) -> str:
    return _NAMESPACE_RE.sub("", tag)


def sqlite_tables(conn: sqlite3.Connection) -> Dict[str, str]:
    rows = conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return {str(name): str(sql or "") for name, sql in rows}


def diff_binary(
    before_path: Path,
    after_path: Path,
    *,
    max_ranges: int = 64,
    limits: Optional[ScanLimits] = None,
) -> ReaDiffReport:
    lim = limits or ScanLimits()
    b_data = before_path.read_bytes()[: lim.max_file_bytes]
    a_data = after_path.read_bytes()[: lim.max_file_bytes]
    b_hash, a_hash = sha256_bytes(b_data), sha256_bytes(a_data)
    if b_data == a_data:
        return ReaDiffReport(
            mode="binary",
            before_path=str(before_path),
            after_path=str(after_path),
            before_sha256=b_hash,
            after_sha256=a_hash,
            before_size_bytes=len(b_data),
            after_size_bytes=len(a_data),
            identical=True,
        )
    changes: List[ReaDiffChange] = []
    common = min(len(b_data), len(a_data))
    in_diff = False
    start = 0
    for idx in range(common):
        if b_data[idx] != a_data[idx]:
            if not in_diff:
                start = idx
                in_diff = True
        elif in_diff:
            changes.append(
                ReaDiffChange(
                    kind="byte_range",
                    path=f"0x{start:x}..0x{idx:x}",
                    before=b_data[start : min(idx, start + 16)].hex(),
                    after=a_data[start : min(idx, start + 16)].hex(),
                )
            )
            in_diff = False
            if len(changes) >= max_ranges:
                break
    if in_diff and len(changes) < max_ranges:
        changes.append(
            ReaDiffChange(
                kind="byte_range",
                path=f"0x{start:x}..0x{common:x}",
                before=b_data[start : min(common, start + 16)].hex(),
                after=a_data[start : min(common, start + 16)].hex(),
            )
        )
    if len(b_data) != len(a_data):
        changes.append(
            ReaDiffChange(
                kind="changed",
                path="size_bytes",
                before=len(b_data),
                after=len(a_data),
            )
        )
    return ReaDiffReport(
        mode="binary",
        before_path=str(before_path),
        after_path=str(after_path),
        before_sha256=b_hash,
        after_sha256=a_hash,
        before_size_bytes=len(b_data),
        after_size_bytes=len(a_data),
        identical=False,
        changes=changes,
    )


def _walk_json_diff(
    before: Any,
    after: Any,
    prefix: str,
    changes: List[ReaDiffChange],
    filtered: List[str],
    ignore_volatile: bool,
    max_changes: int,
) -> None:
    if len(changes) >= max_changes:
        return
    if type(before) is not type(after):
        if ignore_volatile and is_volatile_key(prefix, before, after):
            filtered.append(prefix)
            return
        changes.append(ReaDiffChange(kind="changed", path=prefix or "$", before=before, after=after))
        return
    if isinstance(before, dict):
        for key in sorted(set(before.keys()) | set(after.keys())):
            if len(changes) >= max_changes:
                return
            child_path = f"{prefix}.{key}" if prefix else key
            if key not in before:
                changes.append(ReaDiffChange(kind="added", path=child_path, after=after[key]))
            elif key not in after:
                changes.append(ReaDiffChange(kind="removed", path=child_path, before=before[key]))
            else:
                _walk_json_diff(
                    before[key], after[key], child_path, changes, filtered, ignore_volatile, max_changes
                )
        return
    if isinstance(before, list):
        common = min(len(before), len(after))
        for idx in range(common):
            if len(changes) >= max_changes:
                return
            _walk_json_diff(
                before[idx], after[idx], f"{prefix}[{idx}]", changes, filtered, ignore_volatile, max_changes
            )
        for idx in range(common, len(after)):
            if len(changes) >= max_changes:
                return
            changes.append(ReaDiffChange(kind="added", path=f"{prefix}[{idx}]", after=after[idx]))
        for idx in range(common, len(before)):
            if len(changes) >= max_changes:
                return
            changes.append(ReaDiffChange(kind="removed", path=f"{prefix}[{idx}]", before=before[idx]))
        return
    if before != after:
        if ignore_volatile and is_volatile_key(prefix, before, after):
            filtered.append(prefix)
            return
        changes.append(ReaDiffChange(kind="changed", path=prefix or "$", before=before, after=after))


def diff_json(
    before_path: Path,
    after_path: Path,
    *,
    ignore_volatile: bool = True,
    max_changes: int = 500,
) -> ReaDiffReport:
    b_raw = before_path.read_bytes()
    a_raw = after_path.read_bytes()
    b_obj = json.loads(b_raw.decode("utf-8"))
    a_obj = json.loads(a_raw.decode("utf-8"))
    changes: List[ReaDiffChange] = []
    filtered: List[str] = []
    _walk_json_diff(b_obj, a_obj, "", changes, filtered, ignore_volatile, max_changes)
    return ReaDiffReport(
        mode="json",
        before_path=str(before_path),
        after_path=str(after_path),
        before_sha256=sha256_bytes(b_raw),
        after_sha256=sha256_bytes(a_raw),
        before_size_bytes=len(b_raw),
        after_size_bytes=len(a_raw),
        identical=not changes,
        changes=changes,
        filtered_volatile_paths=filtered,
    )


def _walk_xml_diff(
    before: ET.Element,
    after: ET.Element,
    path: str,
    changes: List[ReaDiffChange],
    filtered: List[str],
    ignore_volatile: bool,
    max_changes: int,
) -> None:
    if len(changes) >= max_changes:
        return
    if local_tag(before.tag) != local_tag(after.tag):
        changes.append(
            ReaDiffChange(
                kind="changed",
                path=path,
                before=local_tag(before.tag),
                after=local_tag(after.tag),
            )
        )
        return
    for key in sorted(set(before.attrib) | set(after.attrib)):
        if len(changes) >= max_changes:
            return
        attr_path = f"{path}/@{key}"
        b_val = before.attrib.get(key)
        a_val = after.attrib.get(key)
        if b_val is None:
            changes.append(ReaDiffChange(kind="added", path=attr_path, after=a_val))
        elif a_val is None:
            changes.append(ReaDiffChange(kind="removed", path=attr_path, before=b_val))
        elif b_val != a_val:
            if ignore_volatile and is_volatile_key(attr_path, b_val, a_val):
                filtered.append(attr_path)
            else:
                changes.append(ReaDiffChange(kind="changed", path=attr_path, before=b_val, after=a_val))
    b_text = (before.text or "").strip()
    a_text = (after.text or "").strip()
    if b_text != a_text:
        if ignore_volatile and is_volatile_key(path, b_text, a_text):
            filtered.append(path)
        else:
            changes.append(ReaDiffChange(kind="changed", path=f"{path}/text()", before=b_text, after=a_text))
    b_children = list(before)
    a_children = list(after)
    common = min(len(b_children), len(a_children))
    for idx in range(common):
        child_tag = local_tag(b_children[idx].tag)
        _walk_xml_diff(
            b_children[idx],
            a_children[idx],
            f"{path}/{child_tag}[{idx}]",
            changes,
            filtered,
            ignore_volatile,
            max_changes,
        )
    for idx in range(common, len(a_children)):
        if len(changes) >= max_changes:
            return
        changes.append(
            ReaDiffChange(
                kind="added",
                path=f"{path}/{local_tag(a_children[idx].tag)}[{idx}]",
                after=local_tag(a_children[idx].tag),
            )
        )
    for idx in range(common, len(b_children)):
        if len(changes) >= max_changes:
            return
        changes.append(
            ReaDiffChange(
                kind="removed",
                path=f"{path}/{local_tag(b_children[idx].tag)}[{idx}]",
                before=local_tag(b_children[idx].tag),
            )
        )


def diff_xml(
    before_path: Path,
    after_path: Path,
    *,
    ignore_volatile: bool = True,
    max_changes: int = 500,
    limits: Optional[ScanLimits] = None,
) -> ReaDiffReport:
    lim = limits or ScanLimits()
    b_raw = before_path.read_bytes()
    a_raw = after_path.read_bytes()
    b_xml, _ = maybe_decompress_gzip(b_raw, lim)
    a_xml, _ = maybe_decompress_gzip(a_raw, lim)
    b_root = ET.fromstring(b_xml)
    a_root = ET.fromstring(a_xml)
    changes: List[ReaDiffChange] = []
    filtered: List[str] = []
    _walk_xml_diff(b_root, a_root, f"/{local_tag(b_root.tag)}", changes, filtered, ignore_volatile, max_changes)
    return ReaDiffReport(
        mode="xml",
        before_path=str(before_path),
        after_path=str(after_path),
        before_sha256=sha256_bytes(b_raw),
        after_sha256=sha256_bytes(a_raw),
        before_size_bytes=len(b_raw),
        after_size_bytes=len(a_raw),
        identical=not changes,
        changes=changes,
        filtered_volatile_paths=filtered,
    )


def diff_sqlite(
    before_path: Path,
    after_path: Path,
    *,
    max_rows_per_table: int = 500,
) -> ReaDiffReport:
    b_raw = before_path.read_bytes()
    a_raw = after_path.read_bytes()
    changes: List[ReaDiffChange] = []
    with (
        sqlite3.connect(f"file:{before_path}?mode=ro", uri=True) as b_conn,
        sqlite3.connect(f"file:{after_path}?mode=ro", uri=True) as a_conn,
    ):
        b_tables = sqlite_tables(b_conn)
        a_tables = sqlite_tables(a_conn)
        for table in sorted(set(b_tables) | set(a_tables)):
            if table not in b_tables:
                changes.append(ReaDiffChange(kind="added", path=f"table:{table}", after=a_tables[table]))
                continue
            if table not in a_tables:
                changes.append(ReaDiffChange(kind="removed", path=f"table:{table}", before=b_tables[table]))
                continue
            if b_tables[table] != a_tables[table]:
                changes.append(
                    ReaDiffChange(kind="changed", path=f"schema:{table}", before=b_tables[table], after=a_tables[table])
                )
            b_rows = b_conn.execute(f'SELECT * FROM "{table}" LIMIT ?', (max_rows_per_table,)).fetchall()
            a_rows = a_conn.execute(f'SELECT * FROM "{table}" LIMIT ?', (max_rows_per_table,)).fetchall()
            if len(b_rows) != len(a_rows):
                changes.append(
                    ReaDiffChange(kind="changed", path=f"table:{table}.row_count", before=len(b_rows), after=len(a_rows))
                )
            b_set = [json.dumps(list(r), default=str) for r in b_rows]
            a_set = [json.dumps(list(r), default=str) for r in a_rows]
            for row in a_set:
                if row not in b_set:
                    changes.append(ReaDiffChange(kind="added", path=f"table:{table}.row", after=row))
            for row in b_set:
                if row not in a_set:
                    changes.append(ReaDiffChange(kind="removed", path=f"table:{table}.row", before=row))
    return ReaDiffReport(
        mode="sqlite",
        before_path=str(before_path),
        after_path=str(after_path),
        before_sha256=sha256_bytes(b_raw),
        after_sha256=sha256_bytes(a_raw),
        before_size_bytes=len(b_raw),
        after_size_bytes=len(a_raw),
        identical=not changes,
        changes=changes,
    )


def diff_files(
    before_path: Path,
    after_path: Path,
    *,
    ignore_volatile: bool = True,
    limits: Optional[ScanLimits] = None,
) -> ReaDiffReport:
    """Auto-dispatch structured diff for JSON, XML/PRPROJ, SQLite, ZIP or binary."""

    lim = limits or ScanLimits()
    b_head = before_path.read_bytes()[:64]
    a_head = after_path.read_bytes()[:64]
    if b_head.startswith(b"SQLite format 3\x00") and a_head.startswith(b"SQLite format 3\x00"):
        return diff_sqlite(before_path, after_path)
    if b_head.startswith(b"PK\x03\x04") and a_head.startswith(b"PK\x03\x04"):
        b_raw, a_raw = before_path.read_bytes(), after_path.read_bytes()
        changes: List[ReaDiffChange] = []
        with zipfile.ZipFile(before_path) as bz, zipfile.ZipFile(after_path) as az:
            b_map = {info.filename: info for info in bz.infolist() if not info.is_dir()}
            a_map = {info.filename: info for info in az.infolist() if not info.is_dir()}
            for name in sorted(set(b_map) | set(a_map)):
                if name not in b_map:
                    changes.append(ReaDiffChange(kind="added", path=name, after=a_map[name].file_size))
                elif name not in a_map:
                    changes.append(ReaDiffChange(kind="removed", path=name, before=b_map[name].file_size))
                elif b_map[name].CRC != a_map[name].CRC or b_map[name].file_size != a_map[name].file_size:
                    changes.append(
                        ReaDiffChange(
                            kind="changed",
                            path=name,
                            before={"size": b_map[name].file_size, "crc": b_map[name].CRC},
                            after={"size": a_map[name].file_size, "crc": a_map[name].CRC},
                        )
                    )
        return ReaDiffReport(
            mode="zip",
            before_path=str(before_path),
            after_path=str(after_path),
            before_sha256=sha256_bytes(b_raw),
            after_sha256=sha256_bytes(a_raw),
            before_size_bytes=len(b_raw),
            after_size_bytes=len(a_raw),
            identical=not changes,
            changes=changes,
        )
    if b_head.startswith(b"\x1f\x8b") and a_head.startswith(b"\x1f\x8b"):
        try:
            return diff_xml(before_path, after_path, ignore_volatile=ignore_volatile, limits=lim)
        except (ET.ParseError, OSError, ValueError):
            return diff_binary(before_path, after_path, limits=lim)
    b_strip = b_head.lstrip()
    a_strip = a_head.lstrip()
    if b_strip.startswith((b"{", b"[")) and a_strip.startswith((b"{", b"[")):
        try:
            return diff_json(before_path, after_path, ignore_volatile=ignore_volatile)
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
    if b_strip.startswith(b"<") and a_strip.startswith(b"<"):
        try:
            return diff_xml(before_path, after_path, ignore_volatile=ignore_volatile, limits=lim)
        except (ET.ParseError, UnicodeDecodeError):
            pass
    return diff_binary(before_path, after_path, limits=lim)
