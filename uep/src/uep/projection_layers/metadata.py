from __future__ import annotations
from dataclasses import MISSING as _LAZY_DEFAULT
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

def _scan_container_boxes(path: Path, max_bytes: int=2 * 1024 * 1024) -> dict[str, Any]:
    """Scan head + tail of file for SV3D/ST3D/XMP spherical markers and device signatures."""
    size = path.stat().st_size
    if size <= max_bytes * 2:
        blob = path.read_bytes()
    else:
        with path.open('rb') as handle:
            head = handle.read(max_bytes)
            handle.seek(max(0, size - max_bytes))
            tail = handle.read(max_bytes)
        blob = head + tail
    found: dict[str, Any] = {'has_sv3d': b'sv3d' in blob, 'has_st3d': b'st3d' in blob, 'has_equi': b'equi' in blob and b'sv3d' in blob, 'has_cbmp': b'cbmp' in blob and b'sv3d' in blob, 'has_mshp': b'mshp' in blob and b'sv3d' in blob, 'xmp_spherical': False, 'xmp_projection_type': None, 'xmp_stereo_mode': None, 'xmp_stitching_software': None, 'brand_hints': []}
    text = blob.decode('latin-1', errors='ignore')
    if 'GSpherical:Spherical' in text or 'http://ns.google.com/videos/1.0/spherical/' in text:
        if re.search('GSpherical:Spherical[^>]*>\\s*true\\s*<', text, re.IGNORECASE) or 'GSpherical:Spherical="true"' in text.lower():
            found['xmp_spherical'] = True
    proj_match = re.search('GSpherical:ProjectionType[^>]*>\\s*([a-zA-Z0-9_\\-]+)\\s*<', text, re.IGNORECASE)
    if proj_match:
        found['xmp_projection_type'] = proj_match.group(1).strip().lower()
    stereo_match = re.search('GSpherical:StereoMode[^>]*>\\s*([a-zA-Z0-9_\\-]+)\\s*<', text, re.IGNORECASE)
    if stereo_match:
        found['xmp_stereo_mode'] = stereo_match.group(1).strip().lower()
    stitch_match = re.search('GSpherical:StitchingSoftware[^>]*>\\s*([^<]{1,80})<', text, re.IGNORECASE)
    if stitch_match:
        found['xmp_stitching_software'] = stitch_match.group(1).strip()
    lower_text = text.lower()
    for (brand_token, brand_name) in (('insta360', 'insta360'), ('arashi vision', 'insta360'), ('dji osmo 360', 'dji'), ('dji', 'dji'), ('gopro max', 'gopro'), ('gopro', 'gopro'), ('ricoh theta', 'ricoh'), ('kandao', 'kandao')):
        if brand_token in lower_text and brand_name not in found['brand_hints']:
            found['brand_hints'].append(brand_name)
    return found

def _detect_companions(path: Path) -> dict[str, str]:
    companions: dict[str, str] = {}
    parent = path.parent
    stem = path.stem
    lrf = parent / f'{stem}.lrf'
    if lrf.is_file():
        companions['proxy_lrf'] = lrf.as_uri()
    pb = parent / f'{path.name}.pb'
    if pb.is_file():
        companions['calibration_pb'] = pb.as_uri()
    return companions

def detect_metadata_and_device_evidence(path: Path, probe: MediaProbeSummary) -> tuple[list[EvidenceItem], CaptureOrigin, StereoLayout, ProcessingState, dict[str, bool]]:
    """L1: Standard spatial metadata (SV3D, Spherical V1/V2, XMP) + device adapters."""
    evidence: list[EvidenceItem] = []
    suffix = path.suffix.lower()
    companions = _detect_companions(path)
    box_info = _scan_container_boxes(path) if path.is_file() else {}
    all_tags = {**{k.lower(): v for (k, v) in probe.container_tags.items()}, **{k.lower(): v for (k, v) in probe.stream_tags.items()}}
    combined_tag_str = ' '.join((f'{k}={v}' for (k, v) in all_tags.items())).lower()
    brand = 'unknown'
    device = 'unknown'
    capture_mode = 'unknown'
    processing_state: ProcessingState = 'UNKNOWN'
    stereo_layout: StereoLayout = 'MONO'
    extra_caps = {'has_imu': False, 'has_calibration': bool(companions.get('calibration_pb')), 'needs_stitching': False, 'needs_undistort': False}
    for (token, candidate_brand) in (('insta360', 'insta360'), ('dji', 'dji'), ('gopro', 'gopro'), ('ricoh', 'ricoh'), ('apple', 'apple'), ('iphone', 'apple'), ('sony', 'sony')):
        if token in combined_tag_str:
            brand = candidate_brand
            break
    if brand == 'unknown' and box_info.get('brand_hints'):
        brand = box_info['brand_hints'][0]
    if 'make' in all_tags or 'model' in all_tags:
        device = ' '.join((v for v in (all_tags.get('make'), all_tags.get('model')) if v)).strip() or device
    elif 'encoder' in all_tags:
        device = all_tags['encoder']
    stereo_raw = (box_info.get('xmp_stereo_mode') or all_tags.get('stereo_mode') or '').lower()
    if 'top' in stereo_raw:
        stereo_layout = 'TOP_BOTTOM'
    elif 'left' in stereo_raw or 'side' in stereo_raw:
        stereo_layout = 'LEFT_RIGHT'
    has_spherical_side_data = any(('SPHERICAL' in s.upper() for s in probe.side_data_types))
    tag_proj = (all_tags.get('projection_type') or all_tags.get('spherical_projection') or '').lower()
    xmp_proj = (box_info.get('xmp_projection_type') or '').lower()
    if box_info.get('has_sv3d') or has_spherical_side_data:
        proj_target: ProjectionType = 'EQUIRECTANGULAR'
        detail = 'sv3d/equi'
        if box_info.get('has_cbmp'):
            proj_target = 'CUBEMAP'
            detail = 'sv3d/cbmp'
        elif box_info.get('has_mshp'):
            proj_target = 'MESH'
            detail = 'sv3d/mshp'
        evidence.append(EvidenceItem(evidence_id='metadata.sv3d', layer='L1_METADATA', kind='spherical_v2_sv3d', supports=proj_target, score=0.95, confidence=0.95, weight=0.85, detail=f'Container carries Spherical V2 metadata ({detail})', raw_value={'has_sv3d': box_info.get('has_sv3d'), 'side_data': probe.side_data_types}))
        processing_state = 'STITCHED'
    if box_info.get('xmp_spherical') or xmp_proj or tag_proj:
        declared = xmp_proj or tag_proj
        proj_target = 'EQUIRECTANGULAR'
        if 'cube' in declared or 'eac' in declared:
            proj_target = 'CUBEMAP'
        elif 'mesh' in declared:
            proj_target = 'MESH'
        elif 'hemi' in declared or '180' in declared:
            proj_target = 'HEMISPHERICAL'
        elif 'rectilinear' in declared or 'planar' in declared or 'flat' in declared:
            proj_target = 'RECTILINEAR'
        evidence.append(EvidenceItem(evidence_id='metadata.spherical_xmp', layer='L1_METADATA', kind='spherical_xmp_or_tag', supports=proj_target, score=0.92, confidence=0.9, weight=0.8, detail=f"Explicit projection metadata: {declared or 'spherical=true'}", raw_value={'xmp_spherical': box_info.get('xmp_spherical'), 'declared': declared}))
        if proj_target == 'EQUIRECTANGULAR':
            processing_state = 'STITCHED'
    if suffix == '.insv':
        brand = 'insta360'
        capture_mode = '360_raw'
        extra_caps['has_imu'] = True
        if probe.video_stream_count >= 2 or (probe.width > 0 and abs(probe.width / max(probe.height, 1) - 1.0) < 0.15):
            extra_caps['needs_stitching'] = True
            processing_state = 'UNSTITCHED'
            evidence.append(EvidenceItem(evidence_id='device.insta360_insv', layer='L1_METADATA', kind='device_adapter_insv', supports='DUAL_FISHEYE', score=0.96, confidence=0.95, weight=0.9, detail=f'Insta360 INSV stream layout (streams={probe.video_stream_count}, {probe.width}x{probe.height})'))
        elif probe.width > 0 and probe.height > 0 and (1.9 <= probe.width / probe.height <= 2.1):
            extra_caps['needs_stitching'] = True
            processing_state = 'UNSTITCHED'
            evidence.append(EvidenceItem(evidence_id='device.insta360_insv_sbs', layer='L1_METADATA', kind='device_adapter_insv', supports='DUAL_FISHEYE', score=0.9, confidence=0.88, weight=0.85, detail='Insta360 INSV side-by-side dual-fisheye stream'))
        else:
            evidence.append(EvidenceItem(evidence_id='device.insta360_insv_unknown', layer='L1_METADATA', kind='device_adapter_insv', supports='DUAL_FISHEYE', score=0.7, confidence=0.65, weight=0.65, detail='Insta360 INSV container without standard probe dimensions'))
            extra_caps['needs_stitching'] = True
            processing_state = 'RAW'
    elif suffix == '.osv':
        brand = 'dji'
        capture_mode = '360_raw'
        extra_caps['has_imu'] = True
        if probe.video_stream_count >= 2:
            extra_caps['needs_stitching'] = True
            processing_state = 'UNSTITCHED'
            evidence.append(EvidenceItem(evidence_id='device.dji_osv_dual_track', layer='L1_METADATA', kind='device_adapter_osv', supports='DUAL_FISHEYE', score=0.96, confidence=0.95, weight=0.9, detail=f'DJI OSV dual video track container ({probe.video_stream_count} video tracks)'))
        else:
            extra_caps['needs_stitching'] = True
            processing_state = 'RAW'
            evidence.append(EvidenceItem(evidence_id='device.dji_osv_single_track', layer='L1_METADATA', kind='device_adapter_osv', supports='DUAL_FISHEYE', score=0.75, confidence=0.7, weight=0.65, detail='DJI OSV container (single stream; verify layout with L2/L3)'))
    elif suffix == '.360':
        brand = 'gopro'
        capture_mode = '360_eac'
        extra_caps['has_imu'] = True
        extra_caps['needs_stitching'] = True
        processing_state = 'UNSTITCHED'
        evidence.append(EvidenceItem(evidence_id='device.gopro_360', layer='L1_METADATA', kind='device_adapter_gopro_360', supports='CUBEMAP', score=0.94, confidence=0.92, weight=0.88, detail=f'GoPro .360 EAC/cubemap container (video_streams={probe.video_stream_count})'))
    if suffix in ('.mp4', '.mov') and brand in ('insta360', 'dji', 'gopro'):
        if not box_info.get('has_sv3d') and (not box_info.get('xmp_spherical')) and (not has_spherical_side_data):
            if probe.display_width > 0 and probe.display_height > 0:
                ratio = probe.display_width / probe.display_height
                if not 1.9 <= ratio <= 2.1:
                    processing_state = 'REFRAMED'
                    capture_mode = '360_reframed_export'
                    evidence.append(EvidenceItem(evidence_id='device.reframed_360_export', layer='L1_METADATA', kind='reframed_export_hint', supports='RECTILINEAR', score=0.75, confidence=0.75, weight=0.55, detail=f'360 camera brand ({brand}) exported non-2:1 MP4 without spherical metadata'))
    if brand == 'dji' and 'mavic' in combined_tag_str or 'mini' in combined_tag_str or 'air' in combined_tag_str:
        capture_mode = 'drone_aerial'
    origin = CaptureOrigin(device=device, brand=brand, capture_mode=capture_mode, companion_files=companions)
    return (evidence, origin, stereo_layout, processing_state, extra_caps)
