"""Build a native object graph from a decoded project payload.

This is a lossless-enough structural view for forensics and future adapters.
It does not replace the canonical parser and it does not claim to understand
the native semantics.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional

from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.model.enums import EvidenceLevel
from uep.interchange.model.native import (
    NativeObject,
    NativeProjectDocument,
    NativeReference,
)

_NAMESPACE = re.compile(r"\{[^}]+\}")
_OBJECT_ID_KEYS = ("ObjectID", "ObjectUID", "DbId", "ID", "id")
_REFERENCE_KEYS = ("ObjectRef", "ObjectURef", "MediaRef", "MediaPoolItem", "FileRef", "Source")


def _local(tag: str) -> str:
    return _NAMESPACE.sub("", tag)


def _object_id(element: ET.Element) -> Optional[str]:
    for key in _OBJECT_ID_KEYS:
        value = element.attrib.get(key)
        if value:
            return str(value)
    return None


def _references(element: ET.Element) -> List[str]:
    references: List[str] = []
    for key in _REFERENCE_KEYS:
        value = element.attrib.get(key)
        if value:
            references.append(str(value))
    for child in element:
        for key in _REFERENCE_KEYS:
            value = child.attrib.get(key)
            if value:
                references.append(str(value))
        if _local(child.tag) in _REFERENCE_KEYS and child.text and child.text.strip():
            references.append(child.text.strip())
    return sorted(set(references))


def _from_xml(root: ET.Element, application: str, version: Optional[str], platform: Optional[str], native_format: str) -> NativeProjectDocument:
    objects: List[NativeObject] = []
    references: List[NativeReference] = []
    index: Dict[int, str] = {}

    def visit(element: ET.Element, parent_id: Optional[str]) -> Optional[str]:
        object_id = _object_id(element)
        if object_id is None:
            object_id = f"{_local(element.tag)}_{len(objects) + 1}"
        index[id(element)] = object_id
        refs = _references(element)
        child_ids: List[str] = []
        objects.append(
            NativeObject(
                object_id=object_id,
                object_type=_local(element.tag),
                tag=element.tag,
                attributes={str(key): str(value) for key, value in element.attrib.items()},
                text=(element.text or "").strip() or None,
                references=refs,
            )
        )
        for reference in refs:
            references.append(
                NativeReference(source_id=object_id, target_id=reference, relation="references")
            )
        for child in element:
            child_id = visit(child, object_id)
            if child_id:
                child_ids.append(child_id)
        # Update after children are known.
        for index_value, value in enumerate(objects):
            if value.object_id == object_id:
                objects[index_value] = value.model_copy(update={"child_ids": child_ids})
                break
        return object_id

    root_id = visit(root, None)
    return NativeProjectDocument(
        application=application,
        version=version,
        platform=platform,
        native_format=native_format,
        root_id=root_id,
        objects=objects,
        references=references,
        metadata={"source": "xml"},
        evidence=EvidenceLevel.OBSERVED,
    )


def _from_json(document: dict, application: str, version: Optional[str], platform: Optional[str], native_format: str) -> NativeProjectDocument:
    objects: List[NativeObject] = []
    references: List[NativeReference] = []

    def visit(value, path: str, parent_id: Optional[str]) -> Optional[str]:
        if isinstance(value, dict):
            object_id = str(value.get("id") or value.get("draft_id") or path)
            objects.append(
                NativeObject(
                    object_id=object_id,
                    object_type="json_object",
                    attributes={str(key): str(child) for key, child in value.items() if not isinstance(child, (dict, list))},
                    references=[],
                )
            )
            for key, child in value.items():
                child_id = visit(child, f"{path}.{key}", object_id)
                if child_id and child_id != object_id:
                    references.append(
                        NativeReference(source_id=object_id, target_id=child_id, relation="contains")
                    )
            return object_id
        if isinstance(value, list):
            for index, child in enumerate(value):
                visit(child, f"{path}[{index}]", parent_id)
            return None
        return None

    root_id = visit(document, "$", None)
    return NativeProjectDocument(
        application=application,
        version=version,
        platform=platform,
        native_format=native_format,
        root_id=root_id,
        objects=objects,
        references=references,
        metadata={"source": "json"},
        evidence=EvidenceLevel.OBSERVED,
    )


def build_native_document(
    payload: DecodedPayload,
    *,
    application: str,
    version: Optional[str] = None,
    platform: Optional[str] = None,
    native_format: str = "unknown",
) -> NativeProjectDocument:
    data = payload.data
    text = data.decode("utf-8-sig", errors="replace")
    stripped = text.lstrip()
    if stripped.startswith("<"):
        try:
            root = ET.fromstring(data)
        except ET.ParseError as error:
            return NativeProjectDocument(
                application=application,
                version=version,
                platform=platform,
                native_format=native_format,
                warnings=[f"native XML graph unavailable: {error}"],
            )
        return _from_xml(root, application, version, platform, native_format)
    if stripped.startswith(("{", "[")):
        try:
            document = json.loads(text)
        except json.JSONDecodeError as error:
            return NativeProjectDocument(
                application=application,
                version=version,
                platform=platform,
                native_format=native_format,
                warnings=[f"native JSON graph unavailable: {error}"],
            )
        if isinstance(document, dict):
            return _from_json(document, application, version, platform, native_format)
    if payload.entries:
        objects = [
            NativeObject(
                object_id=entry.name,
                object_type="archive_entry",
                attributes={"size_bytes": str(entry.size_bytes)},
            )
            for entry in payload.entries
        ]
        return NativeProjectDocument(
            application=application,
            version=version,
            platform=platform,
            native_format=native_format,
            root_id=objects[0].object_id if objects else None,
            objects=objects,
            metadata={"source": "archive"},
            evidence=EvidenceLevel.OBSERVED,
        )
    return NativeProjectDocument(
        application=application,
        version=version,
        platform=platform,
        native_format=native_format,
        warnings=["native document graph is unavailable for this binary payload"],
    )
