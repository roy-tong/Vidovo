"""Pluggable panoramic subject perception (YOLO-ready + sky/occlusion-aware salient motion) and visual deduplication."""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

import numpy as np

from uep.media import SphericalStream
from uep.reproject import perspective_rays, render_perspective
from uep.spatial import quaternion_from_euler, quaternion_to_matrix

SEMANTIC_TARGET_CLASSES = {
    0: "person",
    1: "bicycle",
    2: "car",
    3: "motorcycle",
    5: "bus",
    7: "truck",
    14: "bird",
    15: "cat",
    16: "dog",
    17: "horse",
    30: "skis",
    31: "snowboard",
    36: "skateboard",
    37: "surfboard",
}


class SphericalDetector(Protocol):
    name: str

    def detect_view(
        self,
        view_rgb: np.ndarray,
        prev_view_rgb: Optional[np.ndarray],
    ) -> List[dict[str, Any]]:
        ...


def _six_horizon_views() -> Dict[str, np.ndarray]:
    """Six horizontal 90-deg overlapping views spaced every 60 deg around the equator."""
    return {
        f"yaw_{deg:+04d}": quaternion_from_euler(yaw_rad=math.radians(deg))
        for deg in (0, 60, 120, 180, -120, -60)
    }


def _rgb_to_hsv_fast(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    vals = rgb.astype(np.float32) / 255.0
    mx = vals.max(axis=-1)
    mn = vals.min(axis=-1)
    delta = mx - mn
    sat = np.divide(delta, mx, out=np.zeros_like(delta), where=mx > 1e-6)
    hue = np.zeros_like(mx)
    nz = delta > 1e-6
    r, g, b = vals[..., 0], vals[..., 1], vals[..., 2]
    mr = (mx == r) & nz
    mg = (mx == g) & nz & ~mr
    mb = (mx == b) & nz & ~mr & ~mg
    hue[mr] = ((g - b)[mr] / delta[mr]) % 6.0
    hue[mg] = (b - r)[mg] / delta[mg] + 2.0
    hue[mb] = (r - g)[mb] / delta[mb] + 4.0
    hue /= 6.0
    return hue, sat, mx


def _sky_and_overexposed_mask(rgb: np.ndarray) -> np.ndarray:
    """Suppress bright clouds, blue sky in upper frame, and blown-out specular highlights."""
    h, w, _ = rgb.shape
    hue, sat, val = _rgb_to_hsv_fast(rgb)
    ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    upper_half = ys < 0.62
    blue_sky = upper_half & (hue >= 0.48) & (hue <= 0.72) & (val >= 0.42) & (sat >= 0.12)
    bright_cloud = upper_half & (val >= 0.75) & (sat <= 0.28)
    blown_out = (val >= 0.94) & (sat <= 0.12)
    return blue_sky | bright_cloud | blown_out


def _close_occlusion_mask(rgb: np.ndarray) -> np.ndarray:
    """Flag large low-texture dark blobs hugging frame edges (handlebars, jackets, mounts)."""
    h, w, _ = rgb.shape
    gray = rgb.astype(np.float32).mean(axis=2)
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    grad = gx + gy
    dark_flat = (gray < 48.0) & (grad < 12.0)
    # Only treat as near-lens occlusion when dark flat mass covers a large edge region.
    if float(np.mean(dark_flat)) < 0.18:
        return np.zeros((h, w), dtype=bool)
    return dark_flat


def _connected_boxes(mask: np.ndarray, score_map: np.ndarray, min_pixels: int) -> List[dict[str, Any]]:
    """Extract top salient foreground bounding regions via fast grid-pooled connected components."""
    h, w = mask.shape
    # Downsample by 2x for fast BFS connected-component extraction.
    m2 = mask[::2, ::2]
    s2 = score_map[::2, ::2]
    sh, sw = m2.shape
    visited = np.zeros((sh, sw), dtype=bool)
    regions: List[dict[str, Any]] = []
    min_ds = max(3, min_pixels // 4)
    for y, x in zip(*np.nonzero(m2)):
        if visited[y, x]:
            continue
        stack = [(int(y), int(x))]
        visited[y, x] = True
        pts = []
        while stack:
            cy, cx = stack.pop()
            pts.append((cy, cx))
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                ny, nx = cy + dy, cx + dx
                if 0 <= ny < sh and 0 <= nx < sw and m2[ny, nx] and not visited[ny, nx]:
                    visited[ny, nx] = True
                    stack.append((ny, nx))
        if len(pts) < min_ds:
            continue
        arr = np.asarray(pts, dtype=np.int32)
        y0, x0 = int(arr[:, 0].min()) * 2, int(arr[:, 1].min()) * 2
        y1, x1 = min(h - 1, int(arr[:, 0].max()) * 2 + 1), min(w - 1, int(arr[:, 1].max()) * 2 + 1)
        box_w, box_h = max(1, x1 - x0 + 1), max(1, y1 - y0 + 1)
        area_frac = len(pts) / float(sh * sw)
        # Reject huge background wash (>55%) or razor-thin horizon/edge strips.
        if area_frac > 0.55 or box_w < 6 or box_h < 6 or max(box_w / box_h, box_h / box_w) > 10.0:
            continue
        mean_score = float(np.mean(s2[arr[:, 0], arr[:, 1]]))
        regions.append(
            {
                "bbox": [x0, y0, x1, y1],
                "area_px": len(pts) * 4,
                "area_fraction": area_frac,
                "score": mean_score,
                "label": "salient_foreground",
            }
        )
    regions.sort(key=lambda item: item["score"] * math.sqrt(item["area_px"]), reverse=True)
    return regions[:3]


class SalientMotionDetector:
    """Zero-dependency sky-suppressed, occlusion-filtered motion+structure foreground detector."""

    name = "salient_motion_v2"

    def detect_view(
        self,
        view_rgb: np.ndarray,
        prev_view_rgb: Optional[np.ndarray],
    ) -> List[dict[str, Any]]:
        h, w, _ = view_rgb.shape
        sky = _sky_and_overexposed_mask(view_rgb)
        occ = _close_occlusion_mask(view_rgb)
        valid = ~(sky | occ)
        if float(np.mean(valid)) < 0.08:
            return []

        gray = view_rgb.astype(np.float32).mean(axis=2) / 255.0
        gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
        gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
        texture = np.hypot(gx, gy)

        if prev_view_rgb is not None and prev_view_rgb.shape == view_rgb.shape:
            motion = np.abs(view_rgb.astype(np.float32) - prev_view_rgb.astype(np.float32)).mean(axis=2) / 255.0
            saliency = 0.65 * motion + 0.35 * texture
        else:
            saliency = texture

        # Mild center-horizon prior (penalize extreme top/bottom distortion bands).
        ys = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
        horizon_prior = np.exp(-1.5 * (ys ** 2))
        saliency = saliency * horizon_prior * valid.astype(np.float32)

        valid_scores = saliency[valid]
        if valid_scores.size == 0:
            return []
        thresh = max(0.035, float(np.percentile(valid_scores, 82)))
        mask = valid & (saliency >= thresh)
        min_px = max(16, int(h * w * 0.004))
        boxes = _connected_boxes(mask, saliency, min_px)
        sky_ratio = float(np.mean(sky))
        occ_ratio = float(np.mean(occ))
        for box in boxes:
            box["sky_ratio"] = round(sky_ratio, 4)
            box["occlusion_ratio"] = round(occ_ratio, 4)
            box["confidence"] = round(min(0.85, max(0.25, box["score"] * 3.0)), 4)
        return boxes


class UltralyticsDetector:
    """Optional local YOLO detector activated automatically when ultralytics is installed."""

    name = "ultralytics_yolo"

    def __init__(self, model_name: str = "yolov8n.pt") -> None:
        from ultralytics import YOLO  # type: ignore[import-not-found]

        self._model = YOLO(model_name)

    def detect_view(
        self,
        view_rgb: np.ndarray,
        prev_view_rgb: Optional[np.ndarray],
    ) -> List[dict[str, Any]]:
        results = self._model.predict(view_rgb, verbose=False, conf=0.3)
        detections: List[dict[str, Any]] = []
        h, w, _ = view_rgb.shape
        for result in results:
            if result.boxes is None:
                continue
            for box in result.boxes:
                cls_id = int(box.cls.item())
                if cls_id not in SEMANTIC_TARGET_CLASSES:
                    continue
                x0, y0, x1, y1 = [int(round(v)) for v in box.xyxy[0].tolist()]
                x0, y0 = max(0, x0), max(0, y0)
                x1, y1 = min(w - 1, x1), min(h - 1, y1)
                area = max(1, (x1 - x0) * (y1 - y0))
                conf = float(box.conf.item())
                detections.append(
                    {
                        "bbox": [x0, y0, x1, y1],
                        "area_px": area,
                        "area_fraction": area / float(h * w),
                        "score": conf,
                        "confidence": round(conf, 4),
                        "label": SEMANTIC_TARGET_CLASSES[cls_id],
                        "sky_ratio": 0.0,
                        "occlusion_ratio": 0.0,
                    }
                )
        detections.sort(key=lambda d: d["score"], reverse=True)
        return detections[:5]


def default_spherical_detector(prefer_yolo: bool = False) -> SphericalDetector:
    if prefer_yolo:
        try:
            return UltralyticsDetector()
        except Exception:
            pass
    return SalientMotionDetector()


def _box_to_spherical(
    bbox: Sequence[int],
    width: int,
    height: int,
    hfov_rad: float,
    quaternion_wxyz: np.ndarray,
) -> tuple[list[float], float]:
    x0, y0, x1, y1 = bbox
    cx = int(round(0.5 * (x0 + x1)))
    cy = int(round(0.5 * (y0 + y1)))
    rays = perspective_rays(width, height, hfov_rad)
    rot = quaternion_to_matrix(quaternion_wxyz)
    center_dir = rot @ rays[min(height - 1, max(0, cy)), min(width - 1, max(0, cx))]
    center_dir /= max(1e-12, float(np.linalg.norm(center_dir)))
    corners = [
        rot @ rays[min(height - 1, max(0, y)), min(width - 1, max(0, x))]
        for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))
    ]
    radius = max(
        math.acos(max(-1.0, min(1.0, float(np.dot(c / max(1e-12, float(np.linalg.norm(c))), center_dir)))))
        for c in corners
    )
    return center_dir.tolist(), float(radius)


def detect_spherical_subjects_v2(
    rgb: np.ndarray,
    media_time_ns: int,
    *,
    detector: Optional[SphericalDetector] = None,
    prev_views: Optional[Dict[str, np.ndarray]] = None,
    view_width: int = 144,
    view_height: int = 80,
) -> Tuple[List[dict[str, Any]], Dict[str, np.ndarray]]:
    """Detect non-sky, non-occluded foreground subjects across 6 horizontal 360 views."""
    active_detector = detector or default_spherical_detector()
    hfov = math.radians(90.0)
    current_views: Dict[str, np.ndarray] = {}
    detections: List[dict[str, Any]] = []
    for view_name, quat in _six_horizon_views().items():
        view = render_perspective(rgb, view_width, view_height, hfov, quat)
        current_views[view_name] = view
        prev_view = prev_views.get(view_name) if prev_views else None
        for box in active_detector.detect_view(view, prev_view):
            direction_xyz, radius = _box_to_spherical(box["bbox"], view_width, view_height, hfov, quat)
            detections.append(
                {
                    "subject_hint": box["label"],
                    "detector_backend": active_detector.name,
                    "media_time_ns": media_time_ns,
                    "direction_xyz": direction_xyz,
                    "direction_wxyz": direction_xyz,
                    "angular_radius_rad": radius,
                    "area_px": box["area_px"],
                    "bbox": box["bbox"],
                    "view": view_name,
                    "observation_type": "DETECTION",
                    "signal_strength": min(1.0, float(box["score"])),
                    "confidence": box.get("confidence"),
                    "sky_ratio": box.get("sky_ratio", 0.0),
                    "occlusion_ratio": box.get("occlusion_ratio", 0.0),
                    "status": "INFERRED",
                }
            )
    # Deduplicate overlapping detections across adjacent overlapping views (< 12 deg).
    deduped: List[dict[str, Any]] = []
    for det in sorted(detections, key=lambda d: -float(d["signal_strength"])):
        vec = np.asarray(det["direction_xyz"], dtype=np.float64)
        if all(
            math.acos(max(-1.0, min(1.0, float(np.dot(vec, np.asarray(kept["direction_xyz"])))))) >= math.radians(12.0)
            for kept in deduped
        ):
            deduped.append(det)
    return deduped, current_views


def detect_spherical_subject_range_v2(
    stream: SphericalStream,
    *,
    sample_interval_ns: int = 500_000_000,
    start_ns: int = 0,
    end_ns: Optional[int] = None,
    detector: Optional[SphericalDetector] = None,
    cancelled: Optional[Callable[[], bool]] = None,
) -> List[dict[str, Any]]:
    end_ns = stream.duration_ns if end_ns is None else min(end_ns, stream.duration_ns)
    if start_ns < 0 or end_ns <= start_ns:
        return []
    cancelled = cancelled or (lambda: False)
    active_detector = detector or default_spherical_detector()
    all_detections: List[dict[str, Any]] = []
    prev_views: Optional[Dict[str, np.ndarray]] = None
    t_ns = start_ns
    while t_ns < end_ns:
        if cancelled():
            break
        frame = stream.read_frame(t_ns)
        frame_dets, prev_views = detect_spherical_subjects_v2(
            frame.rgb, t_ns, detector=active_detector, prev_views=prev_views
        )
        all_detections.extend(frame_dets)
        t_ns += sample_interval_ns
    return all_detections


def compute_frame_fingerprint(rgb: np.ndarray, grid: int = 4, bins: int = 8) -> list[float]:
    """Compact spatial color+gradient L2-normalized fingerprint for visual deduplication."""
    step = max(1, min(rgb.shape[0], rgb.shape[1]) // 128)
    small = rgb[::step, ::step].astype(np.float32) / 255.0
    h, w, _ = small.shape
    features: list[float] = []
    for r in range(grid):
        for c in range(grid):
            patch = small[r * h // grid:(r + 1) * h // grid, c * w // grid:(c + 1) * w // grid]
            if patch.size == 0:
                features.extend([0.0] * 6)
                continue
            means = patch.mean(axis=(0, 1))
            stds = patch.std(axis=(0, 1))
            features.extend(means.tolist())
            features.extend(stds.tolist())
    # Add global luminance histogram.
    lum = small.mean(axis=2)
    hist, _ = np.histogram(lum, bins=bins, range=(0.0, 1.0))
    hist = hist.astype(np.float64) / max(1.0, float(lum.size))
    features.extend(hist.tolist())
    vec = np.asarray(features, dtype=np.float64)
    norm = float(np.linalg.norm(vec))
    if norm > 1e-12:
        vec /= norm
    return [round(float(x), 5) for x in vec.tolist()]


def visual_similarity(fp_a: Sequence[float], fp_b: Sequence[float]) -> float:
    """Cosine similarity in [0, 1] between two frame fingerprints."""
    a = np.asarray(fp_a, dtype=np.float64)
    b = np.asarray(fp_b, dtype=np.float64)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if na < 1e-12 or nb < 1e-12:
        return 0.0
    return float(max(0.0, min(1.0, float(np.dot(a, b)) / (na * nb))))
