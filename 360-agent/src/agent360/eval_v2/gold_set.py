"""VID-01: Dual-Engine (Panoramic + Planar) Gold Set registry and blind-review evaluator.

Schema: ``org.ovolab.vidovo.dual-gold-set/1``.
Never fabricates second-rater labels or upgrades synthetic/unreviewed scaffolds
to ``dual_rater_verified``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agent360.eval_v2.metrics import temporal_iou

DUAL_GOLD_SET_SCHEMA = "vidovo.dual-gold-set/1"
GoldEngineKind = Literal["panoramic", "planar"]
VerificationTier = Literal["synthetic", "single_rater", "dual_rater_verified"]
RaterKind = Literal["HUMAN", "MODEL_DRY_RUN", "SYNTHETIC"]
DecisionKind = Literal["keep", "reject"]

DEFAULT_BOUNDARY = (
    "Only entries backed by real footage and two distinct blind human raters with "
    "recorded review timestamps qualify as dual_rater_verified. Synthetic fixtures "
    "and unreviewed scaffolds stay synthetic or single_rater and never pass Gold Gates."
)
_TIER_RANK: dict[VerificationTier, int] = {"synthetic": 0, "single_rater": 1, "dual_rater_verified": 2}


def _aggregate_verdict(*, errors: int = 0, unchecked: int = 0, warnings: int = 0) -> tuple[str, str]:
    """Return ``(canonical_verdict, check_verdict)`` via ovo_acceptance with stdlib fallback."""
    try:
        from ovo_acceptance.verdicts import aggregate, to_canonical

        check_verdict = aggregate(errors=errors, unchecked=unchecked, warnings=warnings)
        return to_canonical(check_verdict), check_verdict
    except Exception:
        if errors:
            return "FAIL", "FAIL"
        if unchecked:
            return "UNPROVEN", "UNCHECKED"
        if warnings:
            return "PASS_WITH_GAP", "PASS_WITH_GAP"
        return "PASS", "PASS"


class GoldModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class RaterSegmentAnnotation(GoldModel):
    segment_id: str = Field(min_length=1)
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)
    decision: DecisionKind
    camera_or_crop_quality: float = Field(ge=1.0, le=5.0)
    excitement_rating: float = Field(ge=1.0, le=5.0)
    reject_reasons: list[str] = Field(default_factory=list)
    notes: str = ""

    @model_validator(mode="after")
    def _validate_segment(self) -> "RaterSegmentAnnotation":
        if self.end_ns <= self.start_ns:
            raise ValueError("end_ns must be strictly greater than start_ns")
        self.reject_reasons = [str(item).strip() for item in self.reject_reasons if str(item).strip()]
        if self.decision == "reject" and not self.reject_reasons:
            raise ValueError("rejected segment annotation requires at least one reject_reason")
        return self


class RaterAnnotation(GoldModel):
    rater_id: str = Field(min_length=1)
    rater_kind: RaterKind = "HUMAN"
    blind_review: bool = True
    reviewed_at: Optional[str] = None
    segments: list[RaterSegmentAnnotation] = Field(default_factory=list)

    @field_validator("rater_id")
    @classmethod
    def _strip_rater_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("rater_id must be non-empty")
        return cleaned

    @property
    def is_verified_blind_human(self) -> bool:
        return (
            self.rater_kind == "HUMAN"
            and self.blind_review is True
            and bool(self.reviewed_at and str(self.reviewed_at).strip())
            and len(self.segments) > 0
        )


def _normalize_segments(
    rater: RaterAnnotation | dict[str, Any] | Sequence[RaterSegmentAnnotation | dict[str, Any]],
) -> list[RaterSegmentAnnotation]:
    if isinstance(rater, RaterAnnotation):
        return list(rater.segments)
    raw = rater.get("segments") or [] if isinstance(rater, dict) and "segments" in rater else rater
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise ValueError("rater input must be a RaterAnnotation, dict with 'segments', or sequence of segments")
    return [
        seg if isinstance(seg, RaterSegmentAnnotation) else RaterSegmentAnnotation.model_validate(seg)
        for seg in raw
    ]


def compute_inter_rater_agreement(
    rater_a: RaterAnnotation | dict[str, Any] | Sequence[RaterSegmentAnnotation | dict[str, Any]],
    rater_b: RaterAnnotation | dict[str, Any] | Sequence[RaterSegmentAnnotation | dict[str, Any]],
    iou_threshold: float = 0.5,
) -> dict[str, Any]:
    """Compute greedy 1-to-1 temporal IoU matching and Cohen's kappa on keep/reject decisions."""
    if not 0.0 < iou_threshold <= 1.0:
        raise ValueError("iou_threshold must be in (0.0, 1.0]")

    segs_a, segs_b = _normalize_segments(rater_a), _normalize_segments(rater_b)
    candidate_pairs = sorted(
        (
            (iou, ia, ib)
            for ia, sa in enumerate(segs_a)
            for ib, sb in enumerate(segs_b)
            if (iou := temporal_iou((sa.start_ns, sa.end_ns), (sb.start_ns, sb.end_ns))) >= iou_threshold
        ),
        key=lambda item: (-item[0], item[1], item[2]),
    )

    used_a: set[int] = set()
    used_b: set[int] = set()
    matched_pairs: list[dict[str, Any]] = []
    confusion = {"keep_keep": 0, "keep_reject": 0, "reject_keep": 0, "reject_reject": 0}
    matched_confusion = {"keep_keep": 0, "keep_reject": 0, "reject_keep": 0, "reject_reject": 0}
    start_deltas_ms: list[float] = []
    end_deltas_ms: list[float] = []
    for iou, ia, ib in candidate_pairs:
        if ia in used_a or ib in used_b:
            continue
        used_a.add(ia)
        used_b.add(ib)
        sa, sb = segs_a[ia], segs_b[ib]
        confusion[f"{sa.decision}_{sb.decision}"] += 1
        matched_confusion[f"{sa.decision}_{sb.decision}"] += 1
        start_delta = round(abs(sa.start_ns - sb.start_ns) / 1_000_000.0, 2)
        end_delta = round(abs(sa.end_ns - sb.end_ns) / 1_000_000.0, 2)
        start_deltas_ms.append(start_delta)
        end_deltas_ms.append(end_delta)
        matched_pairs.append({
            "a_segment_id": sa.segment_id,
            "b_segment_id": sb.segment_id,
            "temporal_iou": round(iou, 4),
            "start_delta_ms": start_delta,
            "end_delta_ms": end_delta,
            "decision_a": sa.decision,
            "decision_b": sb.decision,
            "decision_match": sa.decision == sb.decision,
        })

    unmatched_a = [segs_a[i] for i in range(len(segs_a)) if i not in used_a]
    unmatched_b = [segs_b[i] for i in range(len(segs_b)) if i not in used_b]
    confusion["keep_reject"] += sum(1 for seg in unmatched_a if seg.decision == "keep")
    confusion["reject_keep"] += sum(1 for seg in unmatched_b if seg.decision == "keep")

    def _kappa_from(conf: dict[str, int]) -> tuple[float, float]:
        tot = sum(conf.values())
        if tot <= 0:
            return 0.0, 0.0
        po = (conf["keep_keep"] + conf["reject_reject"]) / tot
        ak = (conf["keep_keep"] + conf["keep_reject"]) / tot
        bk = (conf["keep_keep"] + conf["reject_keep"]) / tot
        pe = ak * bk + (1.0 - ak) * (1.0 - bk)
        kap = (1.0 if abs(po - 1.0) < 1e-12 else 0.0) if abs(1.0 - pe) < 1e-12 else (po - pe) / (1.0 - pe)
        return po, max(-1.0, min(1.0, kap))

    p_o, kappa = _kappa_from(confusion)
    _, matched_only_kappa = _kappa_from(matched_confusion)

    denom = len(segs_a) + len(segs_b)
    temporal_f1 = (2.0 * len(matched_pairs) / denom) if denom > 0 else 0.0
    mean_iou = sum(m["temporal_iou"] for m in matched_pairs) / len(matched_pairs) if matched_pairs else 0.0
    omission_rate_a = round(len(unmatched_b) / len(segs_b), 4) if segs_b else 0.0
    omission_rate_b = round(len(unmatched_a) / len(segs_a), 4) if segs_a else 0.0
    boundary_disagreement = {
        "mean_start_delta_ms": round(sum(start_deltas_ms) / len(start_deltas_ms), 2) if start_deltas_ms else None,
        "mean_end_delta_ms": round(sum(end_deltas_ms) / len(end_deltas_ms), 2) if end_deltas_ms else None,
        "max_boundary_delta_ms": round(max(start_deltas_ms + end_deltas_ms), 2) if (start_deltas_ms or end_deltas_ms) else None,
    }
    return {
        "iou_threshold": iou_threshold,
        "rater_a_count": len(segs_a),
        "rater_b_count": len(segs_b),
        "matched_count": len(matched_pairs),
        "unmatched_a_count": len(unmatched_a),
        "unmatched_b_count": len(unmatched_b),
        "omission_rate_a": omission_rate_a,
        "omission_rate_b": omission_rate_b,
        "matched_pairs": matched_pairs,
        "unmatched_a_ids": [seg.segment_id for seg in unmatched_a],
        "unmatched_b_ids": [seg.segment_id for seg in unmatched_b],
        "mean_temporal_iou": round(mean_iou, 4),
        "temporal_f1": round(temporal_f1, 4),
        "boundary_disagreement": boundary_disagreement,
        "decision_agreement_rate": round(p_o, 4),
        "matched_only_kappa": round(matched_only_kappa, 4),
        "cohens_kappa": round(kappa, 4),
        "confusion_matrix": confusion,
    }


def _infer_verification_tier(media_meta: dict[str, Any], raters: Sequence[RaterAnnotation]) -> VerificationTier:
    verified_humans = [r for r in raters if r.is_verified_blind_human]
    if bool(media_meta.get("is_synthetic", False)) or any(r.rater_kind != "HUMAN" for r in raters) or not verified_humans:
        return "synthetic"
    return "dual_rater_verified" if len(verified_humans) >= 2 else "single_rater"


def create_gold_entry(
    asset_id: str,
    engine_kind: str,
    media_meta: dict[str, Any],
    rater_annotations: Sequence[RaterAnnotation | dict[str, Any]],
    *,
    entry_id: Optional[str] = None,
    verification_tier: Optional[VerificationTier] = None,
    iou_threshold: float = 0.5,
    notes: str = "",
) -> dict[str, Any]:
    """Create and validate a dual-engine Gold Set entry with honest verification tiering."""
    cleaned_asset_id = str(asset_id or "").strip()
    if not cleaned_asset_id:
        raise ValueError("asset_id must be a non-empty string")
    normalized_engine = str(engine_kind or "").strip().lower()
    if normalized_engine not in ("panoramic", "planar"):
        raise ValueError("engine_kind must be 'panoramic' or 'planar'")
    if not isinstance(media_meta, dict):
        raise ValueError("media_meta must be a dict")

    parsed_raters = [
        item if isinstance(item, RaterAnnotation) else RaterAnnotation.model_validate(item)
        for item in rater_annotations
    ]
    seen: set[str] = set()
    for rater in parsed_raters:
        if rater.rater_id in seen:
            raise ValueError(f"duplicate rater_id in gold entry: {rater.rater_id}")
        seen.add(rater.rater_id)

    inferred_tier = _infer_verification_tier(media_meta, parsed_raters)
    final_tier = inferred_tier
    if verification_tier is not None:
        if verification_tier not in _TIER_RANK:
            raise ValueError(f"invalid verification_tier: {verification_tier}")
        if _TIER_RANK[verification_tier] > _TIER_RANK[inferred_tier]:
            raise ValueError(f"cannot claim verification_tier={verification_tier!r}; evidence only supports {inferred_tier!r}")
        final_tier = verification_tier

    agreement = (
        compute_inter_rater_agreement(parsed_raters[0], parsed_raters[1], iou_threshold=iou_threshold)
        if len(parsed_raters) >= 2
        else None
    )
    return {
        "entry_id": entry_id or f"gold_{normalized_engine}_{cleaned_asset_id}",
        "asset_id": cleaned_asset_id,
        "engine_kind": normalized_engine,
        "verification_tier": final_tier,
        "media_meta": dict(media_meta),
        "rater_count": len(parsed_raters),
        "verified_human_rater_count": sum(1 for r in parsed_raters if r.is_verified_blind_human),
        "rater_annotations": [r.model_dump(mode="json") for r in parsed_raters],
        "inter_rater_agreement": agreement,
        "notes": notes,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def _safe_load_json(path: Path) -> Optional[Any]:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _rel_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def _scan_gold_review_dir(gold_root: Path, artifacts_root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entries: list[dict[str, Any]] = []
    inventory: list[dict[str, Any]] = []
    if not gold_root.is_dir():
        return entries, inventory

    for child in sorted(gold_root.iterdir()):
        if not child.is_dir():
            continue
        receipt = _safe_load_json(child / "review-receipt.json")
        reviewer_files = sorted(child.glob("reviewer-*.json"))
        adjudication = _safe_load_json(child / "adjudication.json")
        if receipt is None and not reviewer_files:
            continue

        completed_raters: list[str] = []
        reviewer_summaries: list[dict[str, Any]] = []
        for rev_file in reviewer_files:
            data = _safe_load_json(rev_file)
            if not isinstance(data, dict):
                continue
            reviewer_id = str(data.get("reviewer") or rev_file.stem)
            reviewer_kind = str(data.get("reviewer_kind") or "HUMAN").upper()
            reviewed_at = data.get("reviewed_at")
            events = data.get("events") if isinstance(data.get("events"), list) else []
            filled = [
                ev for ev in events
                if isinstance(ev, dict) and ev.get("event_type") is not None and ev.get("highlight_level") is not None
            ]
            completed = bool(reviewer_kind == "HUMAN" and reviewed_at and filled)
            if completed:
                completed_raters.append(reviewer_id)
            reviewer_summaries.append({
                "reviewer": reviewer_id,
                "reviewer_kind": reviewer_kind,
                "reviewed_at": reviewed_at,
                "event_count": len(events),
                "completed_event_count": len(filled),
                "completed": completed,
            })

        adj_status = str(adjudication.get("status") or "UNREVIEWED") if isinstance(adjudication, dict) else "UNREVIEWED"
        receipt_status = str(receipt.get("status") or "UNCHECKED") if isinstance(receipt, dict) else "UNCHECKED"
        is_dry_run = "dry-run" in child.name.lower() or "dry_run" in child.name.lower()
        distinct_completed = sorted(set(completed_raters))
        if is_dry_run or not distinct_completed:
            tier: VerificationTier = "synthetic"
        elif len(distinct_completed) >= 2 and adj_status == "RESOLVED":
            tier = "dual_rater_verified"
        else:
            tier = "single_rater"

        rel = _rel_path(child, artifacts_root)
        inventory.append({
            "package": rel,
            "receipt_status": receipt_status,
            "adjudication_status": adj_status,
            "completed_human_raters": distinct_completed,
            "verification_tier": tier,
            "reviewers": reviewer_summaries,
        })
        entries.append({
            "entry_id": f"artifact_gold_{child.name}",
            "asset_id": child.name,
            "engine_kind": "panoramic",
            "verification_tier": tier,
            "media_meta": {
                "source_package": rel,
                "is_synthetic": is_dry_run,
                "receipt_status": receipt_status,
                "adjudication_status": adj_status,
            },
            "rater_count": len(reviewer_summaries),
            "verified_human_rater_count": len(distinct_completed),
            "rater_annotations": [],
            "inter_rater_agreement": None,
            "notes": (
                "Unreviewed gold-review scaffold; dual_rater_verified requires two completed "
                "human reviewers and RESOLVED adjudication."
                if tier != "dual_rater_verified"
                else "Verified dual-rater gold review package."
            ),
        })
    return entries, inventory


def _scan_interop_and_validation_dirs(artifacts_root: Path) -> dict[str, list[dict[str, Any]]]:
    interop_records: list[dict[str, Any]] = []
    interop_dir = artifacts_root / "interop-host-runs"
    if interop_dir.is_dir():
        for ev_file in sorted(interop_dir.glob("*_host_evidence.json")):
            data = _safe_load_json(ev_file)
            records = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
            app = next(
                (str(r.get("application")) for r in records if isinstance(r, dict) and r.get("application")),
                ev_file.stem.replace("_host_evidence", ""),
            )
            interop_records.append({
                "file": _rel_path(ev_file, artifacts_root),
                "application": app,
                "pass_operations": [r.get("operation") for r in records if isinstance(r, dict) and r.get("status") == "PASS"],
                "unchecked_operations": [r.get("operation") for r in records if isinstance(r, dict) and r.get("status") == "UNCHECKED"],
            })
        for bench in sorted(interop_dir.glob("*/benchmark_summary.json")):
            data = _safe_load_json(bench)
            if isinstance(data, dict):
                interop_records.append({
                    "file": _rel_path(bench, artifacts_root),
                    "kind": "long_footage_e1_benchmark",
                    "source_duration_s": data.get("source_duration_s"),
                    "source_size_mb": data.get("source_size_mb"),
                    "visual_status": (data.get("visual_parity") or {}).get("status"),
                    "audio_status": (data.get("audio_parity") or {}).get("status"),
                })

    real_val_records: list[dict[str, Any]] = []
    real_val_dir = artifacts_root / "real-validation"
    if real_val_dir.is_dir():
        for child in sorted(real_val_dir.iterdir()):
            if child.name.startswith("."):
                continue
            if child.is_dir():
                real_val_records.append({
                    "path": _rel_path(child, artifacts_root),
                    "kind": "directory",
                    "file_count": sum(1 for item in child.iterdir() if not item.name.startswith(".")),
                })
            elif child.suffix == ".json":
                real_val_records.append({"path": _rel_path(child, artifacts_root), "kind": "json_receipt"})
    return {"interop_host_runs": interop_records, "real_validation": real_val_records}


def catalog_local_real_artifacts(artifacts_root: str | Path) -> dict[str, Any]:
    """Scan local artifacts/ directories honestly without fabricating missing second-rater labels."""
    root = Path(artifacts_root)
    gold_entries, gold_inventory = _scan_gold_review_dir(root / "gold-review", root)
    other_inventory = _scan_interop_and_validation_dirs(root)

    counts_by_engine = {"panoramic": 0, "planar": 0}
    counts_by_tier = {"synthetic": 0, "single_rater": 0, "dual_rater_verified": 0}
    dual_by_engine = {"panoramic": 0, "planar": 0}
    for entry in gold_entries:
        eng, tier = str(entry.get("engine_kind", "panoramic")), str(entry.get("verification_tier", "synthetic"))
        if eng in counts_by_engine:
            counts_by_engine[eng] += 1
        if tier in counts_by_tier:
            counts_by_tier[tier] += 1
        if tier == "dual_rater_verified" and eng in dual_by_engine:
            dual_by_engine[eng] += 1

    return {
        "schema": DUAL_GOLD_SET_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "artifacts_root_present": root.is_dir(),
        "entries": gold_entries,
        "counts_by_engine": counts_by_engine,
        "counts_by_tier": counts_by_tier,
        "dual_rater_verified_by_engine": dual_by_engine,
        "artifact_inventory": {"gold_review_packages": gold_inventory, **other_inventory},
        "boundary": DEFAULT_BOUNDARY,
    }


def evaluate_gold_set_readiness(
    dataset: dict[str, Any],
    *,
    min_dual_rater_per_engine: int = 5,
    min_kappa: float = 0.60,
    min_temporal_f1: float = 0.70,
) -> dict[str, Any]:
    """Evaluate Dual-Engine Gold Set readiness and return PASS / PASS_WITH_GAP / UNPROVEN / FAIL."""
    entries = list(dataset.get("entries") or [])
    findings: list[dict[str, str]] = []
    errors = unchecked = warnings = 0

    track_summary: dict[str, dict[str, Any]] = {}
    for engine in ("panoramic", "planar"):
        eng_entries = [e for e in entries if e.get("engine_kind") == engine]
        dual = [e for e in eng_entries if e.get("verification_tier") == "dual_rater_verified"]
        single = [e for e in eng_entries if e.get("verification_tier") == "single_rater"]
        synth = [e for e in eng_entries if e.get("verification_tier") == "synthetic"]

        kappas: list[float] = []
        f1s: list[float] = []
        for entry in dual:
            if int(entry.get("verified_human_rater_count", 0)) < 2:
                errors += 1
                findings.append({
                    "severity": "error",
                    "code": "invalid_dual_rater_claim",
                    "message": f"{entry.get('entry_id')}: claims dual_rater_verified with <2 verified human raters",
                })
            agr = entry.get("inter_rater_agreement")
            if isinstance(agr, dict):
                kappas.append(float(agr.get("cohens_kappa", 0.0)))
                f1s.append(float(agr.get("temporal_f1", 0.0)))

        mean_kappa = round(sum(kappas) / len(kappas), 4) if kappas else None
        mean_f1 = round(sum(f1s) / len(f1s), 4) if f1s else None

        if not dual:
            unchecked += 1
            findings.append({
                "severity": "unchecked",
                "code": f"{engine}_dual_rater_missing",
                "message": f"{engine} track has 0 dual_rater_verified entries (requires >= {min_dual_rater_per_engine})",
            })
        else:
            if len(dual) < min_dual_rater_per_engine:
                warnings += 1
                findings.append({
                    "severity": "warning",
                    "code": f"{engine}_dual_rater_below_target",
                    "message": f"{engine} track has {len(dual)} dual_rater_verified entries (target >= {min_dual_rater_per_engine})",
                })
            if mean_kappa is not None and mean_kappa < min_kappa:
                warnings += 1
                findings.append({
                    "severity": "warning",
                    "code": f"{engine}_low_inter_rater_kappa",
                    "message": f"{engine} mean Cohen's kappa {mean_kappa:.3f} < {min_kappa:.2f}",
                })
            if mean_f1 is not None and mean_f1 < min_temporal_f1:
                warnings += 1
                findings.append({
                    "severity": "warning",
                    "code": f"{engine}_low_temporal_f1",
                    "message": f"{engine} mean temporal F1 {mean_f1:.3f} < {min_temporal_f1:.2f}",
                })

        track_summary[engine] = {
            "total": len(eng_entries),
            "dual_rater_verified": len(dual),
            "single_rater": len(single),
            "synthetic": len(synth),
            "mean_cohens_kappa": mean_kappa,
            "mean_temporal_f1": mean_f1,
        }

    verdict, check_verdict = _aggregate_verdict(errors=errors, unchecked=unchecked, warnings=warnings)
    return {
        "schema": DUAL_GOLD_SET_SCHEMA,
        "verdict": verdict,
        "check_verdict": check_verdict,
        "totals": {
            "entries": len(entries),
            "dual_rater_verified": sum(t["dual_rater_verified"] for t in track_summary.values()),
            "single_rater": sum(t["single_rater"] for t in track_summary.values()),
            "synthetic": sum(t["synthetic"] for t in track_summary.values()),
        },
        "track_summary": track_summary,
        "thresholds": {
            "min_dual_rater_per_engine": min_dual_rater_per_engine,
            "min_kappa": min_kappa,
            "min_temporal_f1": min_temporal_f1,
        },
        "findings": findings,
        "boundary": DEFAULT_BOUNDARY,
    }
