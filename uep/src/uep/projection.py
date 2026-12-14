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


def _file_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _parse_rotation(video_stream) -> int:
    metadata = getattr(video_stream, "metadata", None) or {}
    for key in ("rotate", "rotation"):
        if key in metadata:
            try:
                return int(round(float(metadata[key]))) % 360
            except (TypeError, ValueError):
                pass
    for side in getattr(video_stream, "side_data", None) or ():
        name = str(getattr(side, "type", side)).upper()
        if "DISPLAYMATRIX" in name:
            rot = getattr(side, "rotation", None)
            if rot is not None:
                try:
                    return int(round(float(rot))) % 360
                except (TypeError, ValueError):
                    pass
    return 0


def probe_media_stream(path: Path) -> MediaProbeSummary:
    """L0: Probe container, codec, streams, dimensions, rotation, frame rate and duration."""
    path = path.resolve()
    if not path.is_file():
        return MediaProbeSummary(probe_error=f"file not found: {path}")

    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        try:
            with Image.open(path) as img:
                width, height = img.size
                tags = {str(k): str(v)[:200] for k, v in (img.info or {}).items() if isinstance(v, (str, int, float))}
                return MediaProbeSummary(
                    container=suffix.lstrip("."),
                    video_codec=str(img.format or suffix.lstrip(".")).lower(),
                    width=width,
                    height=height,
                    display_width=width,
                    display_height=height,
                    frame_rate_num=1,
                    frame_rate_den=1,
                    duration_ns=0,
                    stream_count=1,
                    video_stream_count=1,
                    video_stream_id=0,
                    audio_stream_count=0,
                    has_audio=False,
                    pixel_format=img.mode,
                    is_image=True,
                    container_tags=tags,
                )
        except Exception as exc:
            return MediaProbeSummary(container=suffix.lstrip("."), is_image=True, probe_error=str(exc))

    try:
        with av.open(str(path)) as container:
            video_streams = list(container.streams.video)
            audio_streams = list(container.streams.audio)
            container_tags = {str(k): str(v) for k, v in (container.metadata or {}).items()}
            if not video_streams:
                return MediaProbeSummary(
                    container=str(container.format.name if container.format else suffix.lstrip(".")),
                    stream_count=len(container.streams),
                    audio_stream_count=len(audio_streams),
                    has_audio=bool(audio_streams),
                    container_tags=container_tags,
                    probe_error="no video stream found",
                )
            video = video_streams[0]
            width = int(video.width or 0)
            height = int(video.height or 0)
            rotation = _parse_rotation(video)
            if rotation in (90, 270):
                display_width, display_height = height, width
            else:
                display_width, display_height = width, height

            avg_rate = video.average_rate or video.guessed_rate
            base_rate = getattr(video, "base_rate", None)
            if avg_rate:
                fps = Fraction(avg_rate)
            elif base_rate:
                fps = Fraction(base_rate)
            else:
                fps = Fraction(0, 1)
            is_vfr = bool(
                avg_rate
                and base_rate
                and abs(float(avg_rate) - float(base_rate)) / max(float(base_rate), 1e-6) > 0.05
            )
            if video.duration is not None and video.time_base is not None:
                duration_ns = max(0, round(Fraction(video.duration) * Fraction(video.time_base) * 1_000_000_000))
            elif container.duration is not None:
                duration_ns = max(0, int(container.duration * 1000))
            else:
                duration_ns = 0

            stream_tags = {str(k): str(v) for k, v in (video.metadata or {}).items()}
            side_data_types = [
                str(getattr(item, "type", item)) for item in (getattr(video, "side_data", None) or ())
            ]
            codec_ctx = getattr(video, "codec_context", None)
            color_space = str(getattr(codec_ctx, "colorspace", "") or "") or None
            pixel_format = str(getattr(codec_ctx, "pix_fmt", "") or "") or None

            return MediaProbeSummary(
                container=str(container.format.name if container.format else suffix.lstrip(".")),
                video_codec=str(codec_ctx.name) if codec_ctx else None,
                width=width,
                height=height,
                display_width=display_width,
                display_height=display_height,
                rotation_deg=rotation,
                frame_rate_num=fps.numerator,
                frame_rate_den=fps.denominator,
                duration_ns=duration_ns,
                stream_count=len(container.streams),
                video_stream_count=len(video_streams),
                video_stream_id=int(getattr(video, "index", 0) or 0),
                audio_stream_count=len(audio_streams),
                has_audio=bool(audio_streams),
                is_vfr=is_vfr,
                color_space=color_space,
                pixel_format=pixel_format,
                is_image=False,
                container_tags=container_tags,
                stream_tags=stream_tags,
                side_data_types=side_data_types,
            )
    except Exception as exc:
        return MediaProbeSummary(container=suffix.lstrip(".") or "unknown", probe_error=str(exc))


def _scan_container_boxes(path: Path, max_bytes: int = 2 * 1024 * 1024) -> dict[str, Any]:
    """Scan head + tail of file for SV3D/ST3D/XMP spherical markers and device signatures."""
    size = path.stat().st_size
    if size <= max_bytes * 2:
        blob = path.read_bytes()
    else:
        with path.open("rb") as handle:
            head = handle.read(max_bytes)
            handle.seek(max(0, size - max_bytes))
            tail = handle.read(max_bytes)
        blob = head + tail

    found: dict[str, Any] = {
        "has_sv3d": b"sv3d" in blob,
        "has_st3d": b"st3d" in blob,
        "has_equi": b"equi" in blob and b"sv3d" in blob,
        "has_cbmp": b"cbmp" in blob and b"sv3d" in blob,
        "has_mshp": b"mshp" in blob and b"sv3d" in blob,
        "xmp_spherical": False,
        "xmp_projection_type": None,
        "xmp_stereo_mode": None,
        "xmp_stitching_software": None,
        "brand_hints": [],
    }
    text = blob.decode("latin-1", errors="ignore")
    if "GSpherical:Spherical" in text or "http://ns.google.com/videos/1.0/spherical/" in text:
        if re.search(r"GSpherical:Spherical[^>]*>\s*true\s*<", text, re.IGNORECASE) or (
            'GSpherical:Spherical="true"' in text.lower()
        ):
            found["xmp_spherical"] = True
    proj_match = re.search(r"GSpherical:ProjectionType[^>]*>\s*([a-zA-Z0-9_\-]+)\s*<", text, re.IGNORECASE)
    if proj_match:
        found["xmp_projection_type"] = proj_match.group(1).strip().lower()
    stereo_match = re.search(r"GSpherical:StereoMode[^>]*>\s*([a-zA-Z0-9_\-]+)\s*<", text, re.IGNORECASE)
    if stereo_match:
        found["xmp_stereo_mode"] = stereo_match.group(1).strip().lower()
    stitch_match = re.search(r"GSpherical:StitchingSoftware[^>]*>\s*([^<]{1,80})<", text, re.IGNORECASE)
    if stitch_match:
        found["xmp_stitching_software"] = stitch_match.group(1).strip()

    lower_text = text.lower()
    for brand_token, brand_name in (
        ("insta360", "insta360"),
        ("arashi vision", "insta360"),
        ("dji osmo 360", "dji"),
        ("dji", "dji"),
        ("gopro max", "gopro"),
        ("gopro", "gopro"),
        ("ricoh theta", "ricoh"),
        ("kandao", "kandao"),
    ):
        if brand_token in lower_text and brand_name not in found["brand_hints"]:
            found["brand_hints"].append(brand_name)
    return found


def _detect_companions(path: Path) -> dict[str, str]:
    companions: dict[str, str] = {}
    parent = path.parent
    stem = path.stem
    lrf = parent / f"{stem}.lrf"
    if lrf.is_file():
        companions["proxy_lrf"] = lrf.as_uri()
    pb = parent / f"{path.name}.pb"
    if pb.is_file():
        companions["calibration_pb"] = pb.as_uri()
    return companions


def detect_metadata_and_device_evidence(
    path: Path,
    probe: MediaProbeSummary,
) -> tuple[list[EvidenceItem], CaptureOrigin, StereoLayout, ProcessingState, dict[str, bool]]:
    """L1: Standard spatial metadata (SV3D, Spherical V1/V2, XMP) + device adapters."""
    evidence: list[EvidenceItem] = []
    suffix = path.suffix.lower()
    companions = _detect_companions(path)
    box_info = _scan_container_boxes(path) if path.is_file() else {}
    all_tags = {
        **{k.lower(): v for k, v in probe.container_tags.items()},
        **{k.lower(): v for k, v in probe.stream_tags.items()},
    }
    combined_tag_str = " ".join(f"{k}={v}" for k, v in all_tags.items()).lower()

    brand = "unknown"
    device = "unknown"
    capture_mode = "unknown"
    processing_state: ProcessingState = "UNKNOWN"
    stereo_layout: StereoLayout = "MONO"
    extra_caps = {"has_imu": False, "has_calibration": bool(companions.get("calibration_pb")), "needs_stitching": False, "needs_undistort": False}

    # Infer capture origin brand without letting brand force projection type
    for token, candidate_brand in (
        ("insta360", "insta360"),
        ("dji", "dji"),
        ("gopro", "gopro"),
        ("ricoh", "ricoh"),
        ("apple", "apple"),
        ("iphone", "apple"),
        ("sony", "sony"),
    ):
        if token in combined_tag_str:
            brand = candidate_brand
            break
    if brand == "unknown" and box_info.get("brand_hints"):
        brand = box_info["brand_hints"][0]
    if "make" in all_tags or "model" in all_tags:
        device = " ".join(v for v in (all_tags.get("make"), all_tags.get("model")) if v).strip() or device
    elif "encoder" in all_tags:
        device = all_tags["encoder"]

    # Stereo metadata
    stereo_raw = (box_info.get("xmp_stereo_mode") or all_tags.get("stereo_mode") or "").lower()
    if "top" in stereo_raw:
        stereo_layout = "TOP_BOTTOM"
    elif "left" in stereo_raw or "side" in stereo_raw:
        stereo_layout = "LEFT_RIGHT"

    # Standard SV3D / Spherical V2 / PyAV SPHERICAL side data
    has_spherical_side_data = any("SPHERICAL" in s.upper() for s in probe.side_data_types)
    tag_proj = (all_tags.get("projection_type") or all_tags.get("spherical_projection") or "").lower()
    xmp_proj = (box_info.get("xmp_projection_type") or "").lower()

    if box_info.get("has_sv3d") or has_spherical_side_data:
        proj_target: ProjectionType = "EQUIRECTANGULAR"
        detail = "sv3d/equi"
        if box_info.get("has_cbmp"):
            proj_target = "CUBEMAP"
            detail = "sv3d/cbmp"
        elif box_info.get("has_mshp"):
            proj_target = "MESH"
            detail = "sv3d/mshp"
        evidence.append(
            EvidenceItem(
                evidence_id="metadata.sv3d",
                layer="L1_METADATA",
                kind="spherical_v2_sv3d",
                supports=proj_target,
                score=0.95,
                confidence=0.95,
                weight=0.85,
                detail=f"Container carries Spherical V2 metadata ({detail})",
                raw_value={"has_sv3d": box_info.get("has_sv3d"), "side_data": probe.side_data_types},
            )
        )
        processing_state = "STITCHED"

    if box_info.get("xmp_spherical") or xmp_proj or tag_proj:
        declared = xmp_proj or tag_proj
        proj_target = "EQUIRECTANGULAR"
        if "cube" in declared or "eac" in declared:
            proj_target = "CUBEMAP"
        elif "mesh" in declared:
            proj_target = "MESH"
        elif "hemi" in declared or "180" in declared:
            proj_target = "HEMISPHERICAL"
        elif "rectilinear" in declared or "planar" in declared or "flat" in declared:
            proj_target = "RECTILINEAR"
        evidence.append(
            EvidenceItem(
                evidence_id="metadata.spherical_xmp",
                layer="L1_METADATA",
                kind="spherical_xmp_or_tag",
                supports=proj_target,
                score=0.92,
                confidence=0.90,
                weight=0.80,
                detail=f"Explicit projection metadata: {declared or 'spherical=true'}",
                raw_value={"xmp_spherical": box_info.get("xmp_spherical"), "declared": declared},
            )
        )
        if proj_target == "EQUIRECTANGULAR":
            processing_state = "STITCHED"

    # Device adapters (inspect actual streams & structure, never blindly trust suffix alone)
    if suffix == ".insv":
        brand = "insta360"
        capture_mode = "360_raw"
        extra_caps["has_imu"] = True
        if probe.video_stream_count >= 2 or (probe.width > 0 and abs(probe.width / max(probe.height, 1) - 1.0) < 0.15):
            extra_caps["needs_stitching"] = True
            processing_state = "UNSTITCHED"
            evidence.append(
                EvidenceItem(
                    evidence_id="device.insta360_insv",
                    layer="L1_METADATA",
                    kind="device_adapter_insv",
                    supports="DUAL_FISHEYE",
                    score=0.96,
                    confidence=0.95,
                    weight=0.90,
                    detail=f"Insta360 INSV stream layout (streams={probe.video_stream_count}, {probe.width}x{probe.height})",
                )
            )
        elif probe.width > 0 and probe.height > 0 and 1.9 <= probe.width / probe.height <= 2.1:
            extra_caps["needs_stitching"] = True
            processing_state = "UNSTITCHED"
            evidence.append(
                EvidenceItem(
                    evidence_id="device.insta360_insv_sbs",
                    layer="L1_METADATA",
                    kind="device_adapter_insv",
                    supports="DUAL_FISHEYE",
                    score=0.90,
                    confidence=0.88,
                    weight=0.85,
                    detail="Insta360 INSV side-by-side dual-fisheye stream",
                )
            )
        else:
            evidence.append(
                EvidenceItem(
                    evidence_id="device.insta360_insv_unknown",
                    layer="L1_METADATA",
                    kind="device_adapter_insv",
                    supports="DUAL_FISHEYE",
                    score=0.70,
                    confidence=0.65,
                    weight=0.65,
                    detail="Insta360 INSV container without standard probe dimensions",
                )
            )
            extra_caps["needs_stitching"] = True
            processing_state = "RAW"

    elif suffix == ".osv":
        brand = "dji"
        capture_mode = "360_raw"
        extra_caps["has_imu"] = True
        if probe.video_stream_count >= 2:
            extra_caps["needs_stitching"] = True
            processing_state = "UNSTITCHED"
            evidence.append(
                EvidenceItem(
                    evidence_id="device.dji_osv_dual_track",
                    layer="L1_METADATA",
                    kind="device_adapter_osv",
                    supports="DUAL_FISHEYE",
                    score=0.96,
                    confidence=0.95,
                    weight=0.90,
                    detail=f"DJI OSV dual video track container ({probe.video_stream_count} video tracks)",
                )
            )
        else:
            # Single-stream OSV could be dual-fisheye or stitched; defer strongly to L2/L3
            extra_caps["needs_stitching"] = True
            processing_state = "RAW"
            evidence.append(
                EvidenceItem(
                    evidence_id="device.dji_osv_single_track",
                    layer="L1_METADATA",
                    kind="device_adapter_osv",
                    supports="DUAL_FISHEYE",
                    score=0.75,
                    confidence=0.70,
                    weight=0.65,
                    detail="DJI OSV container (single stream; verify layout with L2/L3)",
                )
            )

    elif suffix == ".360":
        brand = "gopro"
        capture_mode = "360_eac"
        extra_caps["has_imu"] = True
        extra_caps["needs_stitching"] = True
        processing_state = "UNSTITCHED"
        evidence.append(
            EvidenceItem(
                evidence_id="device.gopro_360",
                layer="L1_METADATA",
                kind="device_adapter_gopro_360",
                supports="CUBEMAP",
                score=0.94,
                confidence=0.92,
                weight=0.88,
                detail=f"GoPro .360 EAC/cubemap container (video_streams={probe.video_stream_count})",
            )
        )

    # Detect reframed exports from 360 cameras (e.g. Insta360 Studio flat export)
    if suffix in (".mp4", ".mov") and brand in ("insta360", "dji", "gopro"):
        if not box_info.get("has_sv3d") and not box_info.get("xmp_spherical") and not has_spherical_side_data:
            if probe.display_width > 0 and probe.display_height > 0:
                ratio = probe.display_width / probe.display_height
                if not (1.9 <= ratio <= 2.1):
                    processing_state = "REFRAMED"
                    capture_mode = "360_reframed_export"
                    evidence.append(
                        EvidenceItem(
                            evidence_id="device.reframed_360_export",
                            layer="L1_METADATA",
                            kind="reframed_export_hint",
                            supports="RECTILINEAR",
                            score=0.75,
                            confidence=0.75,
                            weight=0.55,
                            detail=f"360 camera brand ({brand}) exported non-2:1 MP4 without spherical metadata",
                        )
                    )

    if brand == "dji" and "mavic" in combined_tag_str or "mini" in combined_tag_str or "air" in combined_tag_str:
        capture_mode = "drone_aerial"

    origin = CaptureOrigin(
        device=device,
        brand=brand,
        capture_mode=capture_mode,
        companion_files=companions,
    )
    return evidence, origin, stereo_layout, processing_state, extra_caps


def _sample_frames(path: Path, probe: MediaProbeSummary, max_frames: int = 5) -> list[np.ndarray]:
    """Decode up to max_frames evenly spaced RGB frames downscaled for fast L2/L3 analysis."""
    if probe.probe_error or probe.width <= 0 or probe.height <= 0:
        return []
    target_w = 256
    target_h = max(32, int(round(256 * probe.height / max(probe.width, 1))))
    if probe.is_image:
        try:
            with Image.open(path) as img:
                resized = img.convert("RGB").resize((target_w, target_h))
                return [np.asarray(resized, dtype=np.float32)]
        except Exception:
            return []

    frames: list[np.ndarray] = []
    try:
        with av.open(str(path)) as container:
            if not container.streams.video:
                return []
            video = container.streams.video[0]
            total_frames = int(video.frames or 0)
            if total_frames <= 0 and probe.duration_ns > 0 and probe.frame_rate_num > 0:
                total_frames = max(
                    1,
                    int(round(probe.duration_ns * probe.frame_rate_num / (1_000_000_000 * probe.frame_rate_den))),
                )
            stride = max(1, total_frames // max_frames) if total_frames > max_frames else 1
            for idx, frame in enumerate(container.decode(video)):
                if idx % stride == 0:
                    rgb = frame.reformat(width=target_w, height=target_h, format="rgb24").to_ndarray()
                    frames.append(rgb.astype(np.float32))
                    if len(frames) >= max_frames:
                        break
    except Exception:
        return frames
    return frames


def detect_geometry_evidence(probe: MediaProbeSummary, frames: Sequence[np.ndarray]) -> list[EvidenceItem]:
    """L2: Aspect ratio (weak hint only!), dual-fisheye circular discs, letterbox borders, cubemap."""
    evidence: list[EvidenceItem] = []
    if probe.width <= 0 or probe.height <= 0:
        return evidence

    ratio = probe.width / probe.height
    # Principle: 2:1 aspect ratio is ONLY a weak hint (weight <= 0.15)
    if 1.95 <= ratio <= 2.05:
        evidence.append(
            EvidenceItem(
                evidence_id="geometry.aspect_2_1_weak_hint",
                layer="L2_GEOMETRY",
                kind="aspect_ratio",
                supports="EQUIRECTANGULAR",
                score=0.25,
                confidence=0.20,
                weight=0.15,
                detail=f"2:1 aspect ratio ({probe.width}x{probe.height}, ratio={ratio:.3f}) is a weak hint only",
                raw_value=round(ratio, 4),
            )
        )
    elif abs(ratio - 1.5) < 0.05 and probe.width >= 900:
        # 3:2 can be 3x2 cubemap OR standard 3:2 camera; very weak hint
        evidence.append(
            EvidenceItem(
                evidence_id="geometry.aspect_3_2",
                layer="L2_GEOMETRY",
                kind="aspect_ratio",
                supports=None,
                score=0.0,
                confidence=0.10,
                weight=0.05,
                detail=f"3:2 aspect ratio ({probe.width}x{probe.height})",
                raw_value=round(ratio, 4),
            )
        )
    elif ratio < 1.85 or ratio > 2.15:
        evidence.append(
            EvidenceItem(
                evidence_id="geometry.non_erp_aspect",
                layer="L2_GEOMETRY",
                kind="aspect_ratio",
                supports="RECTILINEAR",
                score=0.72,
                confidence=0.70,
                weight=0.50,
                detail=f"Non-2:1 aspect ratio ({probe.width}x{probe.height}, ratio={ratio:.3f}) favors rectilinear",
                raw_value=round(ratio, 4),
            )
        )

    if not frames:
        return evidence

    # Check dual-fisheye signature: two circular bright discs side-by-side with dark corners
    mean_frame = np.mean(np.stack(frames, axis=0), axis=0)
    gray = 0.299 * mean_frame[:, :, 0] + 0.587 * mean_frame[:, :, 1] + 0.114 * mean_frame[:, :, 2]
    h, w = gray.shape
    if 1.85 <= ratio <= 2.15 and h >= 32 and w >= 64:
        half_w = w // 2
        yy, xx = np.mgrid[0:h, 0:half_w]
        cy, cx = (h - 1) / 2.0, (half_w - 1) / 2.0
        radius = min(h, half_w) * 0.45
        dist = np.hypot(yy - cy, xx - cx)
        inside = dist <= radius * 0.80
        corners = dist >= radius * 1.08
        if np.any(corners) and np.any(inside):
            left = gray[:, :half_w]
            right = gray[:, w - half_w :]
            left_in, left_out = float(np.mean(left[inside])), float(np.mean(left[corners]))
            right_in, right_out = float(np.mean(right[inside])), float(np.mean(right[corners]))
            if left_out < 12.0 and right_out < 12.0 and left_in > 30.0 and right_in > 30.0:
                evidence.append(
                    EvidenceItem(
                        evidence_id="geometry.dual_fisheye_circles",
                        layer="L2_GEOMETRY",
                        kind="dual_fisheye_mask",
                        supports="DUAL_FISHEYE",
                        score=0.92,
                        confidence=0.90,
                        weight=0.85,
                        detail=(
                            f"Side-by-side circular fisheye mask detected "
                            f"(in={left_in:.1f}/{right_in:.1f}, corners={left_out:.1f}/{right_out:.1f})"
                        ),
                    )
                )

    # Check letterbox black bars top/bottom (classic 2:1 or cinema flat movie)
    if h >= 32:
        band = max(2, h // 12)
        top_bar = float(np.mean(gray[:band, :]))
        bot_bar = float(np.mean(gray[-band:, :]))
        center_luma = float(np.mean(gray[band:-band, :]))
        if top_bar < 6.0 and bot_bar < 6.0 and center_luma > 25.0:
            evidence.append(
                EvidenceItem(
                    evidence_id="geometry.letterbox_bars",
                    layer="L2_GEOMETRY",
                    kind="letterbox_detection",
                    supports="RECTILINEAR",
                    score=0.78,
                    confidence=0.75,
                    weight=0.55,
                    detail=f"Dark top/bottom letterbox bars detected (top={top_bar:.1f}, bot={bot_bar:.1f})",
                )
            )
    return evidence


def detect_content_evidence(probe: MediaProbeSummary, frames: Sequence[np.ndarray]) -> list[EvidenceItem]:
    """L3: Multi-frame content verification (seam continuity, polar stretch, straight lines, wrap motion)."""
    if not frames or probe.width <= 0 or probe.height <= 0:
        return []

    ratio = probe.width / probe.height
    seam_ratios: list[float] = []
    polar_anisotropies: list[float] = []
    rectilinear_line_scores: list[float] = []

    for rgb in frames:
        h, w, _ = rgb.shape
        if h < 16 or w < 32:
            continue
        gray = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]

        # 1. Left-right wrap seam continuity across x=0 and x=W-1 vs interior adjacent columns
        # Compare both exact border and 1px-inset border to tolerate single-pixel codec/grid borders
        wrap_exact = float(np.mean(np.abs(rgb[:, 0, :] - rgb[:, -1, :])))
        wrap_inset = float(np.mean(np.abs(rgb[:, 1, :] - rgb[:, -2, :])))
        wrap_band = float(np.mean(np.abs(np.mean(rgb[:, 1:4, :], axis=1) - np.mean(rgb[:, -4:-1, :], axis=1))))
        wrap_diff = min(wrap_exact, wrap_inset, wrap_band)
        interior_diff = float(np.mean(np.abs(rgb[:, 1:, :] - rgb[:, :-1, :])))
        # Avoid division by zero on flat uniform frames
        if interior_diff > 1.0:
            seam_ratios.append(wrap_diff / interior_diff)

        # 2. Polar stretch anisotropy: in ERP, top/bottom rows are stretched horizontally -> |dx| << |dy|
        gx = np.abs(np.diff(gray, axis=1))[:, :]
        gy = np.abs(np.diff(gray, axis=0))[:, :]
        band = max(2, h // 10)
        pole_gx = float(np.mean(np.concatenate([gx[:band, :], gx[-band:, :]], axis=0)))
        pole_gy = float(np.mean(np.concatenate([gy[:band, :], gy[-band:, :]], axis=0)))
        eq_start, eq_end = h // 3, (2 * h) // 3
        eq_gx = float(np.mean(gx[eq_start:eq_end, :]))
        eq_gy = float(np.mean(gy[eq_start:eq_end, :]))
        if eq_gx > 1.0 and eq_gy > 1.0 and (pole_gx + pole_gy) > 0.5:
            pole_ratio = pole_gy / max(pole_gx, 0.25)
            eq_ratio = eq_gy / max(eq_gx, 0.25)
            polar_anisotropies.append(pole_ratio / max(eq_ratio, 0.25))

        # 3. Rectilinear axis-aligned gradient concentration (vertical/horizontal straight lines)
        dx = np.diff(gray, axis=1)[:-1, :]
        dy = np.diff(gray, axis=0)[:, :-1]
        mag = np.hypot(dx, dy)
        strong = mag > max(8.0, float(np.percentile(mag, 80)))
        if int(np.sum(strong)) > 20:
            angles = np.abs(np.degrees(np.arctan2(dy[strong], dx[strong])))
            axis_aligned = (angles < 10.0) | (angles > 170.0) | ((angles > 80.0) & (angles < 100.0))
            rectilinear_line_scores.append(float(np.mean(axis_aligned)))

    evidence: list[EvidenceItem] = []

    if seam_ratios and 1.85 <= ratio <= 2.15:
        median_seam = float(np.median(seam_ratios))
        if median_seam <= 1.65:
            conf = min(0.85, max(0.55, 0.90 - 0.18 * median_seam))
            evidence.append(
                EvidenceItem(
                    evidence_id="content.seam_continuous",
                    layer="L3_CONTENT",
                    kind="seam_continuity",
                    supports="EQUIRECTANGULAR",
                    score=conf,
                    confidence=conf,
                    weight=0.55,
                    detail=f"Left/right wrap boundary is continuous (wrap/interior diff ratio={median_seam:.2f})",
                    raw_value=round(median_seam, 4),
                )
            )
        elif median_seam >= 3.0:
            conf = min(0.88, max(0.60, 0.50 + 0.08 * min(median_seam, 5.0)))
            evidence.append(
                EvidenceItem(
                    evidence_id="content.seam_discontinuous",
                    layer="L3_CONTENT",
                    kind="seam_continuity",
                    supports="RECTILINEAR",
                    score=conf,
                    confidence=conf,
                    weight=0.65,
                    detail=f"Strong left/right edge discontinuity (wrap/interior diff ratio={median_seam:.2f})",
                    raw_value=round(median_seam, 4),
                )
            )

    if polar_anisotropies and 1.85 <= ratio <= 2.15:
        median_aniso = float(np.median(polar_anisotropies))
        if median_aniso >= 1.55:
            conf = min(0.82, max(0.55, 0.45 + 0.15 * min(median_aniso, 2.5)))
            evidence.append(
                EvidenceItem(
                    evidence_id="content.polar_stretch",
                    layer="L3_CONTENT",
                    kind="polar_stretch",
                    supports="EQUIRECTANGULAR",
                    score=conf,
                    confidence=conf,
                    weight=0.45,
                    detail=f"Polar horizontal stretching detected (anisotropy={median_aniso:.2f})",
                    raw_value=round(median_aniso, 4),
                )
            )
        elif median_aniso <= 1.15:
            evidence.append(
                EvidenceItem(
                    evidence_id="content.no_polar_stretch",
                    layer="L3_CONTENT",
                    kind="polar_stretch",
                    supports="RECTILINEAR",
                    score=0.58,
                    confidence=0.55,
                    weight=0.30,
                    detail=f"No ERP polar stretching detected (anisotropy={median_aniso:.2f})",
                    raw_value=round(median_aniso, 4),
                )
            )

    if rectilinear_line_scores:
        mean_axis = float(np.mean(rectilinear_line_scores))
        if mean_axis >= 0.58:
            evidence.append(
                EvidenceItem(
                    evidence_id="content.rectilinear_lines",
                    layer="L3_CONTENT",
                    kind="straight_line_consistency",
                    supports="RECTILINEAR",
                    score=min(0.80, mean_axis),
                    confidence=0.65,
                    weight=0.35,
                    detail=f"High axis-aligned rectilinear edge consistency ({mean_axis:.2f})",
                    raw_value=round(mean_axis, 4),
                )
            )

    # 4. Wrap-aware multi-frame motion consistency
    if len(frames) >= 2 and 1.85 <= ratio <= 2.15:
        edge_diffs = []
        center_diffs = []
        for first, second in zip(frames, frames[1:]):
            w = first.shape[1]
            strip = max(4, w // 16)
            edge_l = float(np.mean(np.abs(second[:, :strip, :] - first[:, :strip, :])))
            edge_r = float(np.mean(np.abs(second[:, -strip:, :] - first[:, -strip:, :])))
            mid = float(np.mean(np.abs(second[:, w // 2 - strip : w // 2 + strip, :] - first[:, w // 2 - strip : w // 2 + strip, :])))
            if mid > 0.5:
                edge_diffs.append(abs(edge_l - edge_r) / max(edge_l + edge_r, 1.0))
                center_diffs.append(mid)
        if edge_diffs:
            asym = float(np.median(edge_diffs))
            if asym < 0.15:
                evidence.append(
                    EvidenceItem(
                        evidence_id="content.wrap_motion_consistent",
                        layer="L3_CONTENT",
                        kind="wrap_motion_consistency",
                        supports="EQUIRECTANGULAR",
                        score=0.62,
                        confidence=0.55,
                        weight=0.25,
                        detail=f"Left/right wrap boundary motion is symmetric (asymmetry={asym:.2f})",
                        raw_value=round(asym, 4),
                    )
                )

    return evidence


def _coverage_for_projection(proj_type: ProjectionType) -> tuple[Optional[float], Optional[float]]:
    if proj_type in ("EQUIRECTANGULAR", "CUBEMAP", "DUAL_FISHEYE", "MESH"):
        return 360.0, 180.0
    if proj_type == "HEMISPHERICAL":
        return 180.0, 180.0
    if proj_type in ("RECTILINEAR", "FISHEYE"):
        return None, None
    return None, None


def fuse_projection_evidence(
    evidence: Sequence[EvidenceItem],
    probe: MediaProbeSummary,
) -> tuple[ProjectionInfo, ClassificationInfo]:
    """L4: Fuse L0-L3 evidence with explicit conflict detection and conservative status assignment."""
    if probe.probe_error and not evidence:
        return (
            ProjectionInfo(type="UNDETERMINED", stereo_layout="UNKNOWN"),
            ClassificationInfo(
                status="UNDETERMINED",
                confidence=0.0,
                evidence_refs=[],
                conflict_refs=[],
                evidence=[],
                notes=[f"Media probe failed: {probe.probe_error}"],
            ),
        )

    evidence_list = list(evidence)
    evidence_refs = [item.evidence_id for item in evidence_list]

    # Tally weighted support per projection type
    support_totals: dict[ProjectionType, float] = {}
    layer_support: dict[str, dict[ProjectionType, float]] = {}
    for item in evidence_list:
        if item.supports is None:
            continue
        contribution = item.score * item.weight
        support_totals[item.supports] = support_totals.get(item.supports, 0.0) + contribution
        layer_support.setdefault(item.layer, {})
        layer_support[item.layer][item.supports] = (
            layer_support[item.layer].get(item.supports, 0.0) + contribution
        )

    if not support_totals:
        return (
            ProjectionInfo(type="UNDETERMINED", stereo_layout="UNKNOWN"),
            ClassificationInfo(
                status="UNDETERMINED",
                confidence=0.0,
                evidence_refs=evidence_refs,
                conflict_refs=[],
                evidence=evidence_list,
                notes=["No decisive projection evidence available."],
            ),
        )

    # Check strong cross-layer conflict (e.g., SV3D metadata claims ERP while content + geometry strongly claim RECTILINEAR)
    meta_scores = layer_support.get("L1_METADATA", {})
    content_scores = layer_support.get("L3_CONTENT", {})
    geom_scores = layer_support.get("L2_GEOMETRY", {})
    conflict_refs: list[str] = []
    notes: list[str] = []

    meta_erp = meta_scores.get("EQUIRECTANGULAR", 0.0)
    content_rect = content_scores.get("RECTILINEAR", 0.0) + geom_scores.get("RECTILINEAR", 0.0)
    meta_rect = meta_scores.get("RECTILINEAR", 0.0)
    content_erp = content_scores.get("EQUIRECTANGULAR", 0.0)

    # Strong L1 spherical metadata is conflicted only by unmistakable rectilinear contradictions:
    # non-2:1 aspect ratio, letterbox black bars, or extreme left/right scene discontinuity (ratio >= 15).
    has_non_erp_geom = any(
        item.evidence_id in ("geometry.non_erp_aspect", "geometry.letterbox_bars")
        for item in evidence_list
    )
    has_extreme_seam_jump = any(
        item.evidence_id == "content.seam_discontinuous"
        and isinstance(item.raw_value, (int, float))
        and float(item.raw_value) >= 15.0
        for item in evidence_list
    )
    if meta_erp >= 0.60 and content_erp < 0.12 and (
        has_non_erp_geom or (has_extreme_seam_jump and content_rect >= 0.70)
    ):
        conflict_refs.extend(
            item.evidence_id
            for item in evidence_list
            if (item.layer == "L1_METADATA" and item.supports == "EQUIRECTANGULAR")
            or (item.layer in ("L2_GEOMETRY", "L3_CONTENT") and item.supports == "RECTILINEAR")
        )
        notes.append("Spherical metadata contradicts strong rectilinear geometry/content evidence.")
    elif meta_rect >= 0.50 and content_erp >= 0.70 and content_rect < 0.12:
        conflict_refs.extend(
            item.evidence_id
            for item in evidence_list
            if (item.layer == "L1_METADATA" and item.supports == "RECTILINEAR")
            or (item.layer == "L3_CONTENT" and item.supports == "EQUIRECTANGULAR")
        )
        notes.append("Rectilinear metadata contradicts strong equirectangular content evidence.")

    # Dual-fisheye detected in geometry overrides weak 2:1 ERP aspect hint
    if support_totals.get("DUAL_FISHEYE", 0.0) >= 0.60 and meta_erp == 0.0:
        ranked = sorted(support_totals.items(), key=lambda kv: kv[1], reverse=True)
        winner, winner_score = "DUAL_FISHEYE", support_totals["DUAL_FISHEYE"]
        h_cov, v_cov = _coverage_for_projection(winner)
        conf = min(0.98, round(0.65 + 0.30 * min(winner_score, 1.0), 4))
        return (
            ProjectionInfo(type=winner, stereo_layout="MONO", horizontal_coverage_deg=h_cov, vertical_coverage_deg=v_cov),
            ClassificationInfo(
                status="CONFIRMED" if conf >= 0.85 else "PROBABLE",
                confidence=conf,
                evidence_refs=evidence_refs,
                conflict_refs=[],
                evidence=evidence_list,
                notes=notes,
            ),
        )

    if conflict_refs:
        return (
            ProjectionInfo(type="UNDETERMINED", stereo_layout="UNKNOWN"),
            ClassificationInfo(
                status="CONFLICTED",
                confidence=0.25,
                evidence_refs=evidence_refs,
                conflict_refs=sorted(set(conflict_refs)),
                evidence=evidence_list,
                notes=notes,
            ),
        )

    # Non-conflicted strong L1 metadata takes precedence over noisy L3 heuristics
    if meta_erp >= 0.60 and not conflict_refs:
        support_totals["EQUIRECTANGULAR"] = max(
            support_totals.get("EQUIRECTANGULAR", 0.0),
            max(support_totals.values()) + 0.35,
        )
    elif meta_rect >= 0.50 and not conflict_refs:
        support_totals["RECTILINEAR"] = max(
            support_totals.get("RECTILINEAR", 0.0),
            max(support_totals.values()) + 0.35,
        )

    ranked = sorted(support_totals.items(), key=lambda kv: kv[1], reverse=True)
    winner, winner_score = ranked[0]
    runner_up_score = ranked[1][1] if len(ranked) > 1 else 0.0

    # Never allow a lone 2:1 aspect hint (score <= 0.10) to confirm EQUIRECTANGULAR
    only_weak_aspect = (
        winner == "EQUIRECTANGULAR"
        and all(item.evidence_id == "geometry.aspect_2_1_weak_hint" for item in evidence_list if item.supports == "EQUIRECTANGULAR")
        and runner_up_score < 0.25
    )
    if only_weak_aspect:
        return (
            ProjectionInfo(type="UNDETERMINED", stereo_layout="UNKNOWN"),
            ClassificationInfo(
                status="AMBIGUOUS",
                confidence=0.20,
                evidence_refs=evidence_refs,
                conflict_refs=[],
                evidence=evidence_list,
                notes=["2:1 aspect ratio alone is insufficient to classify as equirectangular; requires metadata, content evidence, or explicit override."],
            ),
        )

    # Ambiguous when top two competing hypotheses are close and neither has authoritative L1 metadata
    has_l1_winner = meta_scores.get(winner, 0.0) >= 0.55
    margin = winner_score - runner_up_score
    if not has_l1_winner and runner_up_score >= 0.30 and margin < 0.18:
        return (
            ProjectionInfo(type="UNDETERMINED", stereo_layout="UNKNOWN"),
            ClassificationInfo(
                status="AMBIGUOUS",
                confidence=round(max(0.20, min(0.49, 0.35 + margin)), 4),
                evidence_refs=evidence_refs,
                conflict_refs=[item.evidence_id for item in evidence_list if item.supports in (winner, ranked[1][0])],
                evidence=evidence_list,
                notes=[f"Competing projection evidence between {winner} ({winner_score:.2f}) and {ranked[1][0]} ({runner_up_score:.2f})."],
            ),
        )

    # Calibrated conservative confidence mapping
    total_support = sum(support_totals.values())
    dominance = winner_score / max(total_support, 1e-6)
    calibrated_conf = min(0.99, round(0.40 + 0.45 * min(winner_score, 1.0) + 0.14 * dominance, 4))
    if has_l1_winner or (winner_score >= 0.65 and margin >= 0.35):
        status: ClassificationStatus = "CONFIRMED"
    elif winner_score >= 0.30:
        status = "PROBABLE"
    else:
        return (
            ProjectionInfo(type="UNDETERMINED", stereo_layout="UNKNOWN"),
            ClassificationInfo(
                status="UNDETERMINED",
                confidence=round(min(0.35, winner_score), 4),
                evidence_refs=evidence_refs,
                conflict_refs=[],
                evidence=evidence_list,
                notes=["Insufficient evidence strength to confirm projection."],
            ),
        )

    h_cov, v_cov = _coverage_for_projection(winner)
    return (
        ProjectionInfo(
            type=winner,
            stereo_layout="MONO",
            horizontal_coverage_deg=h_cov,
            vertical_coverage_deg=v_cov,
        ),
        ClassificationInfo(
            status=status,
            confidence=calibrated_conf,
            evidence_refs=evidence_refs,
            conflict_refs=[],
            evidence=evidence_list,
            notes=notes,
        ),
    )


def detect_projection(
    path: Path,
    *,
    asset_id: Optional[str] = None,
    sample_frames: int = 5,
    extra_evidence: Sequence[EvidenceItem] = (),
) -> ProjectionDescriptorV2:
    """Run full L0-L4 projection detection and return an authoritative ProjectionDescriptorV2."""
    resolved = path.resolve()
    effective_asset_id = asset_id or f"asset_{hashlib.sha256(str(resolved).encode('utf-8')).hexdigest()[:12]}"
    fingerprint = _file_fingerprint(resolved) if resolved.is_file() else "sha256:" + ("0" * 64)

    probe = probe_media_stream(resolved)
    meta_evidence, origin, stereo_layout, processing_state, extra_caps = detect_metadata_and_device_evidence(
        resolved, probe
    )
    frames = _sample_frames(resolved, probe, max_frames=sample_frames)
    geom_evidence = detect_geometry_evidence(probe, frames)
    content_evidence = detect_content_evidence(probe, frames)

    all_evidence = [*meta_evidence, *geom_evidence, *content_evidence, *extra_evidence]
    projection, classification = fuse_projection_evidence(all_evidence, probe)
    if stereo_layout != "UNKNOWN" and projection.stereo_layout == "MONO":
        projection = projection.model_copy(update={"stereo_layout": stereo_layout})

    can_decode = probe.probe_error is None and probe.width > 0 and probe.height > 0
    can_reproject = can_decode and projection.type in ("EQUIRECTANGULAR", "CUBEMAP", "HEMISPHERICAL")
    if processing_state == "UNKNOWN":
        if projection.type == "EQUIRECTANGULAR":
            processing_state = "STITCHED"
        elif projection.type == "DUAL_FISHEYE":
            processing_state = "UNSTITCHED"
        elif projection.type == "RECTILINEAR":
            processing_state = "NORMALIZED"

    capabilities = MediaCapabilities(
        can_decode=can_decode,
        can_reproject=can_reproject,
        has_imu=bool(extra_caps["has_imu"]),
        has_calibration=bool(extra_caps["has_calibration"]),
        has_audio=probe.has_audio,
        needs_stitching=bool(extra_caps["needs_stitching"] or projection.type == "DUAL_FISHEYE"),
        needs_undistort=bool(extra_caps["needs_undistort"] or projection.type == "FISHEYE"),
    )

    return ProjectionDescriptorV2(
        asset_id=effective_asset_id,
        stream_id=probe.video_stream_id,
        source_uri=resolved.as_uri() if resolved.exists() else None,
        content_fingerprint=fingerprint,
        projection=projection,
        classification=classification,
        processing_state=processing_state,
        capture_origin=origin,
        capabilities=capabilities,
        media_probe=probe,
    )


def apply_projection_override(
    descriptor: ProjectionDescriptorV2,
    projection_type: ProjectionType,
    *,
    operator: str,
    reason: str,
    stereo_layout: Optional[StereoLayout] = None,
    horizontal_coverage_deg: Optional[float] = None,
    vertical_coverage_deg: Optional[float] = None,
) -> ProjectionDescriptorV2:
    """Apply an auditable human override without erasing historical evidence or original judgment."""
    h_default, v_default = _coverage_for_projection(projection_type)
    new_proj = ProjectionInfo(
        type=projection_type,
        stereo_layout=stereo_layout or descriptor.projection.stereo_layout,
        horizontal_coverage_deg=(
            horizontal_coverage_deg if horizontal_coverage_deg is not None else h_default
        ),
        vertical_coverage_deg=(
            vertical_coverage_deg if vertical_coverage_deg is not None else v_default
        ),
    )
    override_record = ProjectionOverride(
        operator=operator,
        reason=reason,
        overridden_at=datetime.now(timezone.utc).isoformat(),
        original_projection=descriptor.projection.model_copy(deep=True),
        original_status=descriptor.classification.status,
        original_confidence=descriptor.classification.confidence,
    )
    override_evidence = EvidenceItem(
        evidence_id=f"override.{operator}",
        layer="L4_OVERRIDE",
        kind="human_override",
        supports=projection_type,
        score=1.0,
        confidence=1.0,
        weight=1.0,
        detail=f"Human override by {operator}: {reason}",
    )
    new_classification = descriptor.classification.model_copy(
        update={
            "status": "HUMAN_OVERRIDDEN",
            "confidence": 1.0,
            "evidence_refs": [*descriptor.classification.evidence_refs, override_evidence.evidence_id],
            "evidence": [*descriptor.classification.evidence, override_evidence],
        }
    )
    new_caps = descriptor.capabilities.model_copy(
        update={
            "can_reproject": descriptor.capabilities.can_decode
            and projection_type in ("EQUIRECTANGULAR", "CUBEMAP", "HEMISPHERICAL"),
            "needs_stitching": projection_type == "DUAL_FISHEYE",
            "needs_undistort": projection_type == "FISHEYE",
        }
    )
    return descriptor.model_copy(
        update={
            "projection": new_proj,
            "classification": new_classification,
            "capabilities": new_caps,
            "override": override_record,
        }
    )
