"""L0-L4 media projection detection, device adapters, conflict handling and overrides.

Projection is an asset-level fact, never a runtime aspect-ratio guess.
"""

from __future__ import annotations

import hashlib
import math
import re
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

import av
import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

ProjectionType = Literal[
    "RECTILINEAR",
    "EQUIRECTANGULAR",
    "CUBEMAP",
    "DUAL_FISHEYE",
    "FISHEYE",
    "HEMISPHERICAL",
    "MESH",
    "UNDETERMINED",
]

StereoLayout = Literal["MONO", "TOP_BOTTOM", "LEFT_RIGHT", "UNKNOWN"]

ClassificationStatus = Literal[
    "CONFIRMED",
    "PROBABLE",
    "CONFLICTED",
    "AMBIGUOUS",
    "UNDETERMINED",
    "HUMAN_OVERRIDDEN",
]

ProcessingState = Literal[
    "RAW",
    "UNSTITCHED",
    "STITCHED",
    "REFRAMED",
    "NORMALIZED",
    "UNKNOWN",
]

EvidenceLayer = Literal["L0_PROBE", "L1_METADATA", "L2_GEOMETRY", "L3_CONTENT", "L4_OVERRIDE"]

DETECTOR_VERSION = "2.0"

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".osv", ".insv", ".360"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


class ProjectionModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class MediaProbeSummary(ProjectionModel):
    container: str = "unknown"
    video_codec: Optional[str] = None
    width: int = 0
    height: int = 0
    display_width: int = 0
    display_height: int = 0
    rotation_deg: int = 0
    frame_rate_num: int = 0
    frame_rate_den: int = 1
    duration_ns: int = 0
    stream_count: int = 0
    video_stream_count: int = 0
    video_stream_id: int = 0
    audio_stream_count: int = 0
    has_audio: bool = False
    is_vfr: bool = False
    color_space: Optional[str] = None
    pixel_format: Optional[str] = None
    is_image: bool = False
    probe_error: Optional[str] = None
    container_tags: dict[str, str] = Field(default_factory=dict)
    stream_tags: dict[str, str] = Field(default_factory=dict)
    side_data_types: list[str] = Field(default_factory=list)


class EvidenceItem(ProjectionModel):
    evidence_id: str
    layer: EvidenceLayer
    kind: str
    supports: Optional[ProjectionType] = None
    score: float = Field(default=0.0, ge=-1.0, le=1.0)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    weight: float = Field(default=0.0, ge=0.0, le=1.0)
    detail: str = ""
    raw_value: Any = None


class ProjectionInfo(ProjectionModel):
    type: ProjectionType = "UNDETERMINED"
    stereo_layout: StereoLayout = "UNKNOWN"
    horizontal_coverage_deg: Optional[float] = Field(default=None, ge=0.0, le=360.0)
    vertical_coverage_deg: Optional[float] = Field(default=None, ge=0.0, le=180.0)


class ClassificationInfo(ProjectionModel):
    status: ClassificationStatus = "UNDETERMINED"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    detector_version: str = DETECTOR_VERSION
    evidence_refs: list[str] = Field(default_factory=list)
    conflict_refs: list[str] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class CaptureOrigin(ProjectionModel):
    device: str = "unknown"
    brand: str = "unknown"
    capture_mode: str = "unknown"
    original_asset_id: Optional[str] = None
    companion_files: dict[str, str] = Field(default_factory=dict)


class MediaCapabilities(ProjectionModel):
    can_decode: bool = False
    can_reproject: bool = False
    has_imu: bool = False
    has_calibration: bool = False
    has_audio: bool = False
    needs_stitching: bool = False
    needs_undistort: bool = False


class ProjectionOverride(ProjectionModel):
    operator: str
    reason: str
    overridden_at: str
    original_projection: ProjectionInfo
    original_status: ClassificationStatus
    original_confidence: float


class TimeRangeProjection(ProjectionModel):
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)
    projection: ProjectionInfo
    classification_status: ClassificationStatus = "PROBABLE"


class ProjectionDescriptorV2(ProjectionModel):
    schema_: Literal["uep.projection-descriptor/2"] = Field(
        default="uep.projection-descriptor/2", alias="schema"
    )
    schema_version: Literal["2.0"] = "2.0"
    asset_id: str
    stream_id: int = 0
    source_uri: Optional[str] = None
    content_fingerprint: str
    projection: ProjectionInfo
    classification: ClassificationInfo
    processing_state: ProcessingState = "UNKNOWN"
    capture_origin: CaptureOrigin = Field(default_factory=CaptureOrigin)
    capabilities: MediaCapabilities = Field(default_factory=MediaCapabilities)
    media_probe: MediaProbeSummary = Field(default_factory=MediaProbeSummary)
    coordinate_frame_id: str = "frame_001"
    override: Optional[ProjectionOverride] = None
    time_ranges: list[TimeRangeProjection] = Field(default_factory=list)

    def content_sha256(self) -> str:
        canonical = self.model_dump_json(by_alias=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @property
    def is_panoramic(self) -> bool:
        return self.projection.type in ("EQUIRECTANGULAR", "CUBEMAP", "HEMISPHERICAL", "MESH")

    @property
    def is_planar(self) -> bool:
        return self.projection.type in ("RECTILINEAR", "FISHEYE")

    @property
    def is_raw_dual_fisheye(self) -> bool:
        return self.projection.type == "DUAL_FISHEYE"

    @property
    def is_actionable(self) -> bool:
        return self.classification.status in ("CONFIRMED", "PROBABLE", "HUMAN_OVERRIDDEN") and (
            self.projection.type != "UNDETERMINED"
        )

import types as _types
import importlib as _importlib
from dataclasses import MISSING as _LAZY_DEFAULT
_part_0 = _importlib.import_module('uep.projection_layers.content')
_part_1 = _importlib.import_module('uep.projection_layers.fusion')
_part_2 = _importlib.import_module('uep.projection_layers.geometry')
_part_3 = _importlib.import_module('uep.projection_layers.metadata')
_part_4 = _importlib.import_module('uep.projection_layers.probe')
def _rebind(value, g):
    if not isinstance(value, _types.FunctionType): return value
    fn = _types.FunctionType(value.__code__, g, value.__name__, value.__defaults__, value.__closure__)
    fn.__kwdefaults__ = value.__kwdefaults__; fn.__annotations__ = dict(getattr(value, "__annotations__", {})); fn.__dict__.update(getattr(value, "__dict__", {}))
    return fn
_g = globals()
for _n in ['detect_content_evidence']:
    _v = getattr(_part_0, _n, None)
    if _v is not None:
        _v = _rebind(_v, _g); setattr(_part_0, _n, _v); _g[_n] = _v
for _n in ['_coverage_for_projection', 'fuse_projection_evidence', 'detect_projection', 'apply_projection_override']:
    _v = getattr(_part_1, _n, None)
    if _v is not None:
        _v = _rebind(_v, _g); setattr(_part_1, _n, _v); _g[_n] = _v
for _n in ['_sample_frames', 'detect_geometry_evidence']:
    _v = getattr(_part_2, _n, None)
    if _v is not None:
        _v = _rebind(_v, _g); setattr(_part_2, _n, _v); _g[_n] = _v
for _n in ['_scan_container_boxes', '_detect_companions', 'detect_metadata_and_device_evidence']:
    _v = getattr(_part_3, _n, None)
    if _v is not None:
        _v = _rebind(_v, _g); setattr(_part_3, _n, _v); _g[_n] = _v
for _n in ['_file_fingerprint', '_parse_rotation', 'probe_media_stream']:
    _v = getattr(_part_4, _n, None)
    if _v is not None:
        _v = _rebind(_v, _g); setattr(_part_4, _n, _v); _g[_n] = _v
del _n, _v
