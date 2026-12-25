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

def _coverage_for_projection(proj_type: ProjectionType) -> tuple[Optional[float], Optional[float]]:
    if proj_type in ('EQUIRECTANGULAR', 'CUBEMAP', 'DUAL_FISHEYE', 'MESH'):
        return (360.0, 180.0)
    if proj_type == 'HEMISPHERICAL':
        return (180.0, 180.0)
    if proj_type in ('RECTILINEAR', 'FISHEYE'):
        return (None, None)
    return (None, None)

def fuse_projection_evidence(evidence: Sequence[EvidenceItem], probe: MediaProbeSummary) -> tuple[ProjectionInfo, ClassificationInfo]:
    """L4: Fuse L0-L3 evidence with explicit conflict detection and conservative status assignment."""
    if probe.probe_error and (not evidence):
        return (ProjectionInfo(type='UNDETERMINED', stereo_layout='UNKNOWN'), ClassificationInfo(status='UNDETERMINED', confidence=0.0, evidence_refs=[], conflict_refs=[], evidence=[], notes=[f'Media probe failed: {probe.probe_error}']))
    evidence_list = list(evidence)
    evidence_refs = [item.evidence_id for item in evidence_list]
    support_totals: dict[ProjectionType, float] = {}
    layer_support: dict[str, dict[ProjectionType, float]] = {}
    for item in evidence_list:
        if item.supports is None:
            continue
        contribution = item.score * item.weight
        support_totals[item.supports] = support_totals.get(item.supports, 0.0) + contribution
        layer_support.setdefault(item.layer, {})
        layer_support[item.layer][item.supports] = layer_support[item.layer].get(item.supports, 0.0) + contribution
    if not support_totals:
        return (ProjectionInfo(type='UNDETERMINED', stereo_layout='UNKNOWN'), ClassificationInfo(status='UNDETERMINED', confidence=0.0, evidence_refs=evidence_refs, conflict_refs=[], evidence=evidence_list, notes=['No decisive projection evidence available.']))
    meta_scores = layer_support.get('L1_METADATA', {})
    content_scores = layer_support.get('L3_CONTENT', {})
    geom_scores = layer_support.get('L2_GEOMETRY', {})
    conflict_refs: list[str] = []
    notes: list[str] = []
    meta_erp = meta_scores.get('EQUIRECTANGULAR', 0.0)
    content_rect = content_scores.get('RECTILINEAR', 0.0) + geom_scores.get('RECTILINEAR', 0.0)
    meta_rect = meta_scores.get('RECTILINEAR', 0.0)
    content_erp = content_scores.get('EQUIRECTANGULAR', 0.0)
    has_non_erp_geom = any((item.evidence_id in ('geometry.non_erp_aspect', 'geometry.letterbox_bars') for item in evidence_list))
    has_extreme_seam_jump = any((item.evidence_id == 'content.seam_discontinuous' and isinstance(item.raw_value, (int, float)) and (float(item.raw_value) >= 15.0) for item in evidence_list))
    if meta_erp >= 0.6 and content_erp < 0.12 and (has_non_erp_geom or (has_extreme_seam_jump and content_rect >= 0.7)):
        conflict_refs.extend((item.evidence_id for item in evidence_list if item.layer == 'L1_METADATA' and item.supports == 'EQUIRECTANGULAR' or (item.layer in ('L2_GEOMETRY', 'L3_CONTENT') and item.supports == 'RECTILINEAR')))
        notes.append('Spherical metadata contradicts strong rectilinear geometry/content evidence.')
    elif meta_rect >= 0.5 and content_erp >= 0.7 and (content_rect < 0.12):
        conflict_refs.extend((item.evidence_id for item in evidence_list if item.layer == 'L1_METADATA' and item.supports == 'RECTILINEAR' or (item.layer == 'L3_CONTENT' and item.supports == 'EQUIRECTANGULAR')))
        notes.append('Rectilinear metadata contradicts strong equirectangular content evidence.')
    if support_totals.get('DUAL_FISHEYE', 0.0) >= 0.6 and meta_erp == 0.0:
        ranked = sorted(support_totals.items(), key=lambda kv: kv[1], reverse=True)
        (winner, winner_score) = ('DUAL_FISHEYE', support_totals['DUAL_FISHEYE'])
        (h_cov, v_cov) = _coverage_for_projection(winner)
        conf = min(0.98, round(0.65 + 0.3 * min(winner_score, 1.0), 4))
        return (ProjectionInfo(type=winner, stereo_layout='MONO', horizontal_coverage_deg=h_cov, vertical_coverage_deg=v_cov), ClassificationInfo(status='CONFIRMED' if conf >= 0.85 else 'PROBABLE', confidence=conf, evidence_refs=evidence_refs, conflict_refs=[], evidence=evidence_list, notes=notes))
    if conflict_refs:
        return (ProjectionInfo(type='UNDETERMINED', stereo_layout='UNKNOWN'), ClassificationInfo(status='CONFLICTED', confidence=0.25, evidence_refs=evidence_refs, conflict_refs=sorted(set(conflict_refs)), evidence=evidence_list, notes=notes))
    if meta_erp >= 0.6 and (not conflict_refs):
        support_totals['EQUIRECTANGULAR'] = max(support_totals.get('EQUIRECTANGULAR', 0.0), max(support_totals.values()) + 0.35)
    elif meta_rect >= 0.5 and (not conflict_refs):
        support_totals['RECTILINEAR'] = max(support_totals.get('RECTILINEAR', 0.0), max(support_totals.values()) + 0.35)
    ranked = sorted(support_totals.items(), key=lambda kv: kv[1], reverse=True)
    (winner, winner_score) = ranked[0]
    runner_up_score = ranked[1][1] if len(ranked) > 1 else 0.0
    only_weak_aspect = winner == 'EQUIRECTANGULAR' and all((item.evidence_id == 'geometry.aspect_2_1_weak_hint' for item in evidence_list if item.supports == 'EQUIRECTANGULAR')) and (runner_up_score < 0.25)
    if only_weak_aspect:
        return (ProjectionInfo(type='UNDETERMINED', stereo_layout='UNKNOWN'), ClassificationInfo(status='AMBIGUOUS', confidence=0.2, evidence_refs=evidence_refs, conflict_refs=[], evidence=evidence_list, notes=['2:1 aspect ratio alone is insufficient to classify as equirectangular; requires metadata, content evidence, or explicit override.']))
    has_l1_winner = meta_scores.get(winner, 0.0) >= 0.55
    margin = winner_score - runner_up_score
    if not has_l1_winner and runner_up_score >= 0.3 and (margin < 0.18):
        return (ProjectionInfo(type='UNDETERMINED', stereo_layout='UNKNOWN'), ClassificationInfo(status='AMBIGUOUS', confidence=round(max(0.2, min(0.49, 0.35 + margin)), 4), evidence_refs=evidence_refs, conflict_refs=[item.evidence_id for item in evidence_list if item.supports in (winner, ranked[1][0])], evidence=evidence_list, notes=[f'Competing projection evidence between {winner} ({winner_score:.2f}) and {ranked[1][0]} ({runner_up_score:.2f}).']))
    total_support = sum(support_totals.values())
    dominance = winner_score / max(total_support, 1e-06)
    calibrated_conf = min(0.99, round(0.4 + 0.45 * min(winner_score, 1.0) + 0.14 * dominance, 4))
    if has_l1_winner or (winner_score >= 0.65 and margin >= 0.35):
        status: ClassificationStatus = 'CONFIRMED'
    elif winner_score >= 0.3:
        status = 'PROBABLE'
    else:
        return (ProjectionInfo(type='UNDETERMINED', stereo_layout='UNKNOWN'), ClassificationInfo(status='UNDETERMINED', confidence=round(min(0.35, winner_score), 4), evidence_refs=evidence_refs, conflict_refs=[], evidence=evidence_list, notes=['Insufficient evidence strength to confirm projection.']))
    (h_cov, v_cov) = _coverage_for_projection(winner)
    return (ProjectionInfo(type=winner, stereo_layout='MONO', horizontal_coverage_deg=h_cov, vertical_coverage_deg=v_cov), ClassificationInfo(status=status, confidence=calibrated_conf, evidence_refs=evidence_refs, conflict_refs=[], evidence=evidence_list, notes=notes))

def detect_projection(path: Path, *, asset_id: Optional[str]=None, sample_frames: int=5, extra_evidence: Sequence[EvidenceItem]=()) -> ProjectionDescriptorV2:
    """Run full L0-L4 projection detection and return an authoritative ProjectionDescriptorV2."""
    resolved = path.resolve()
    effective_asset_id = asset_id or f"asset_{hashlib.sha256(str(resolved).encode('utf-8')).hexdigest()[:12]}"
    fingerprint = _file_fingerprint(resolved) if resolved.is_file() else 'sha256:' + '0' * 64
    probe = probe_media_stream(resolved)
    (meta_evidence, origin, stereo_layout, processing_state, extra_caps) = detect_metadata_and_device_evidence(resolved, probe)
    frames = _sample_frames(resolved, probe, max_frames=sample_frames)
    geom_evidence = detect_geometry_evidence(probe, frames)
    content_evidence = detect_content_evidence(probe, frames)
    all_evidence = [*meta_evidence, *geom_evidence, *content_evidence, *extra_evidence]
    (projection, classification) = fuse_projection_evidence(all_evidence, probe)
    if stereo_layout != 'UNKNOWN' and projection.stereo_layout == 'MONO':
        projection = projection.model_copy(update={'stereo_layout': stereo_layout})
    can_decode = probe.probe_error is None and probe.width > 0 and (probe.height > 0)
    can_reproject = can_decode and projection.type in ('EQUIRECTANGULAR', 'CUBEMAP', 'HEMISPHERICAL')
    if processing_state == 'UNKNOWN':
        if projection.type == 'EQUIRECTANGULAR':
            processing_state = 'STITCHED'
        elif projection.type == 'DUAL_FISHEYE':
            processing_state = 'UNSTITCHED'
        elif projection.type == 'RECTILINEAR':
            processing_state = 'NORMALIZED'
    capabilities = MediaCapabilities(can_decode=can_decode, can_reproject=can_reproject, has_imu=bool(extra_caps['has_imu']), has_calibration=bool(extra_caps['has_calibration']), has_audio=probe.has_audio, needs_stitching=bool(extra_caps['needs_stitching'] or projection.type == 'DUAL_FISHEYE'), needs_undistort=bool(extra_caps['needs_undistort'] or projection.type == 'FISHEYE'))
    return ProjectionDescriptorV2(asset_id=effective_asset_id, stream_id=probe.video_stream_id, source_uri=resolved.as_uri() if resolved.exists() else None, content_fingerprint=fingerprint, projection=projection, classification=classification, processing_state=processing_state, capture_origin=origin, capabilities=capabilities, media_probe=probe)

def apply_projection_override(descriptor: ProjectionDescriptorV2, projection_type: ProjectionType, *, operator: str, reason: str, stereo_layout: Optional[StereoLayout]=None, horizontal_coverage_deg: Optional[float]=None, vertical_coverage_deg: Optional[float]=None) -> ProjectionDescriptorV2:
    """Apply an auditable human override without erasing historical evidence or original judgment."""
    (h_default, v_default) = _coverage_for_projection(projection_type)
    new_proj = ProjectionInfo(type=projection_type, stereo_layout=stereo_layout or descriptor.projection.stereo_layout, horizontal_coverage_deg=horizontal_coverage_deg if horizontal_coverage_deg is not None else h_default, vertical_coverage_deg=vertical_coverage_deg if vertical_coverage_deg is not None else v_default)
    override_record = ProjectionOverride(operator=operator, reason=reason, overridden_at=datetime.now(timezone.utc).isoformat(), original_projection=descriptor.projection.model_copy(deep=True), original_status=descriptor.classification.status, original_confidence=descriptor.classification.confidence)
    override_evidence = EvidenceItem(evidence_id=f'override.{operator}', layer='L4_OVERRIDE', kind='human_override', supports=projection_type, score=1.0, confidence=1.0, weight=1.0, detail=f'Human override by {operator}: {reason}')
    new_classification = descriptor.classification.model_copy(update={'status': 'HUMAN_OVERRIDDEN', 'confidence': 1.0, 'evidence_refs': [*descriptor.classification.evidence_refs, override_evidence.evidence_id], 'evidence': [*descriptor.classification.evidence, override_evidence]})
    new_caps = descriptor.capabilities.model_copy(update={'can_reproject': descriptor.capabilities.can_decode and projection_type in ('EQUIRECTANGULAR', 'CUBEMAP', 'HEMISPHERICAL'), 'needs_stitching': projection_type == 'DUAL_FISHEYE', 'needs_undistort': projection_type == 'FISHEYE'})
    return descriptor.model_copy(update={'projection': new_proj, 'classification': new_classification, 'capabilities': new_caps, 'override': override_record})
