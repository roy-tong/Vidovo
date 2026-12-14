from __future__ import annotations

import math


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    denom_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    denom_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if denom_x == 0 or denom_y == 0:
        return None
    return numerator / (denom_x * denom_y)


def calibrate_critic(document, mos_rows: list[dict], *, source_kind: str, min_samples: int = 5) -> dict:
    """Compare shot quality scores with human MOS without claiming acceptance.

    ``mos`` rows use a 1-5 scale. The predicted value is ``quality.score / 20``.
    Only ``REAL_REVIEW`` with enough samples can leave UNCHECKED.
    """
    quality = {shot.shot_id: shot.quality.score for shot in document.shots if shot.quality}
    pairs = []
    unmatched = []
    for row in mos_rows:
        shot_id = str(row.get("shot_id") or "")
        try:
            mos = float(row.get("mos"))
        except (TypeError, ValueError):
            continue
        if shot_id not in quality:
            unmatched.append(shot_id)
            continue
        pairs.append((quality[shot_id] / 20.0, mos))
    errors = [abs(predicted - actual) for predicted, actual in pairs]
    mae = sum(errors) / len(errors) if errors else None
    correlation = _pearson([p for p, _ in pairs], [m for _, m in pairs])
    status = "UNCHECKED"
    reason = "no matched human MOS rows" if not pairs else "synthetic or insufficient human MOS"
    if source_kind == "REAL_REVIEW" and len(pairs) >= min_samples:
        if mae is not None and mae <= 0.75 and (correlation is None or correlation >= 0.3):
            status = "PASS"
            reason = "real-review MOS calibration met the configured threshold"
        else:
            status = "FAIL"
            reason = "real-review MOS calibration did not meet the configured threshold"
    return {
        "schema": "org.ovolab.vidovo.critic-calibration/1",
        "document_id": document.document_id,
        "source_kind": source_kind,
        "status": status,
        "reason": reason,
        "matched_samples": len(pairs),
        "minimum_samples": min_samples,
        "unmatched_shot_ids": unmatched,
        "mean_absolute_error": round(mae, 6) if mae is not None else None,
        "pearson_correlation": round(correlation, 6) if correlation is not None else None,
        "note": "Shots not reviewed by a human are excluded. A calibration PASS is not editorial acceptance.",
    }
