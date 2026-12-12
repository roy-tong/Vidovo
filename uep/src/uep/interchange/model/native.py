"""Native project document.

Adapters may expose the raw native object graph before it is reduced to the
canonical project.  This is deliberately separate from OTIO: it keeps native
object IDs, references, tags and opaque payload hashes so a future parser can
improve without reparsing the source.
"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import EvidenceLevel


class NativeObject(InteropModel):
    object_id: Optional[str] = None
    object_type: str
    tag: Optional[str] = None
    attributes: Dict[str, str] = Field(default_factory=dict)
    text: Optional[str] = None
    child_ids: List[str] = Field(default_factory=list)
    references: List[str] = Field(default_factory=list)
    opaque_payload_ref: Optional[str] = None


class NativeReference(InteropModel):
    source_id: str
    target_id: str
    relation: str = "references"


class NativeProjectDocument(InteropModel):
    schema_: Literal["uep.native-project-document/1"] = Field(
        default="uep.native-project-document/1", alias="schema"
    )
    application: str
    version: Optional[str] = None
    platform: Optional[str] = None
    native_format: str
    root_id: Optional[str] = None
    objects: List[NativeObject] = Field(default_factory=list)
    references: List[NativeReference] = Field(default_factory=list)
    metadata: Dict[str, str] = Field(default_factory=dict)
    evidence: EvidenceLevel = EvidenceLevel.OBSERVED
    warnings: List[str] = Field(default_factory=list)
