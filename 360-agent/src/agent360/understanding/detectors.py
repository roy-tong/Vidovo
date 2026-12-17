"""AI-001: Pluggable Multi-Subject Object Detection Backend Registry & Multi-Region Detector.

Upgrades the default perception path from a single-box saliency heuristic with 6-dim RGB stats
to a pluggable multi-subject detector registry with rich 24-dim spatial color + gradient embeddings
and optional OpenCV / YOLO / ONNX backends that degrade gracefully when not installed.
"""

from __future__ import annotations

import importlib.util
from typing import Any, Callable, Optional, Sequence

import numpy as np

from agent360.v2.perception import DetectedSubjectBox, SampledFrame, SubjectDetectorProvider


def extract_appearance_embedding(rgb_crop: np.ndarray) -> tuple[float, ...]:
    """Build a compact, normalized 24-dim color + edge-orientation appearance embedding."""
    if rgb_crop.size == 0:
        return (0.0,) * 24
    arr = np.asarray(rgb_crop, dtype=np.float32)
    h, w = arr.shape[:2]
    # 12 dims: 4-bin normalized histograms per R, G, B channel
    hist_feats: list[float] = []
    for ch in range(3):
        vals = np.clip(arr[:, :, ch], 0.0, 255.0)
        hist, _ = np.histogram(vals, bins=4, range=(0.0, 256.0))
        total = float(hist.sum()) or 1.0
        hist_feats.extend(float(c) / total for c in hist)

    # 6 dims: top-half vs bottom-half RGB means (distinguishes clothing/upper vs lower body)
    mid = max(1, h // 2)
    top_mean = np.mean(arr[:mid, :, :], axis=(0, 1)) / 255.0
    bot_mean = np.mean(arr[mid:, :, :], axis=(0, 1)) / 255.0

    # 6 dims: RGB std + horizontal/vertical/diagonal gradient energy ratios
    std_rgb = np.std(arr, axis=(0, 1)) / 255.0
    gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    gx = float(np.mean(np.abs(np.diff(gray, axis=1)))) / 255.0 if w > 1 else 0.0
    gy = float(np.mean(np.abs(np.diff(gray, axis=0)))) / 255.0 if h > 1 else 0.0
    aspect = min(2.0, float(h) / max(float(w), 1.0)) / 2.0

    raw = np.asarray(
        [*hist_feats, *top_mean.tolist(), *bot_mean.tolist(), *std_rgb.tolist(), gx, gy, aspect],
        dtype=np.float64,
    )
    norm = float(np.linalg.norm(raw)) or 1.0
    return tuple(round(float(v / norm), 5) for v in raw)


def _infer_semantic_label(crop: np.ndarray, bw: float, bh: float, y_center: float) -> str:
    """Heuristic coarse semantic label for zero-dependency fallback detector."""
    aspect = bh / max(bw, 1e-4)
    # Simple skin-tone pixel fraction check (R > 95, G > 40, B > 20, R > G > B)
    r, g, b = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]
    skin_mask = (r > 95.0) & (g > 40.0) & (b > 20.0) & (r > g) & (g > b) & ((r - g) > 15.0)
    skin_ratio = float(np.mean(skin_mask)) if crop.size else 0.0
    if skin_ratio >= 0.06 and 0.8 <= aspect <= 3.5:
        return "person"
    if aspect >= 1.35 and bh >= 0.15:
        return "person"
    if aspect <= 0.75 and bw >= 0.18 and y_center >= 0.40:
        return "vehicle"
    if bw >= 0.45 and bh >= 0.45:
        return "scene_object"
    return "salient_subject"


class MultiRegionSaliencyDetector:
    """Zero-dependency multi-subject detector using connected spatial regions & 24-dim embeddings."""

    provider_name = "multi_region_saliency_v2"

    def __init__(self, *, max_subjects: int = 6, min_area_ratio: float = 0.008) -> None:
        self.max_subjects = max(1, max_subjects)
        self.min_area_ratio = max(0.001, min_area_ratio)

    def detect(self, frame: SampledFrame) -> list[DetectedSubjectBox]:
        rgb = frame.rgb
        h, w, _ = rgb.shape
        if h < 8 or w < 8:
            return []

        gray = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
        gx = np.abs(np.diff(gray, axis=1, append=gray[:, -1:]))
        gy = np.abs(np.diff(gray, axis=0, append=gray[-1:, :]))
        edge_energy = gx + gy
        border = np.concatenate([rgb[0, :, :], rgb[-1, :, :], rgb[:, 0, :], rgb[:, -1, :]], axis=0)
        bg_color = np.median(border, axis=0)
        color_dist = np.linalg.norm(rgb - bg_color, axis=2)
        saliency = 0.55 * edge_energy + 0.45 * color_dist

        mean_val = float(np.mean(saliency))
        std_val = float(np.std(saliency))
        if std_val < 2.0:
            return []

        # Partition frame onto an 8x6 coarse grid for fast connected-component multi-subject extraction
        gh, gw = 6, 8
        cell_h = max(1, h // gh)
        cell_w = max(1, w // gw)
        grid = np.zeros((gh, gw), dtype=np.float32)
        for r in range(gh):
            for c in range(gw):
                r0, r1 = r * cell_h, (h if r == gh - 1 else (r + 1) * cell_h)
                c0, c1 = c * cell_w, (w if c == gw - 1 else (c + 1) * cell_w)
                grid[r, c] = float(np.mean(saliency[r0:r1, c0:c1]))

        thresh = mean_val + 0.85 * std_val
        active = grid >= thresh
        visited = np.zeros_like(active, dtype=bool)
        regions: list[tuple[float, int, int, int, int]] = []

        for r in range(gh):
            for c in range(gw):
                if not active[r, c] or visited[r, c]:
                    continue
                stack = [(r, c)]
                comp: list[tuple[int, int]] = []
                while stack:
                    cr, cc = stack.pop()
                    if cr < 0 or cr >= gh or cc < 0 or cc >= gw or visited[cr, cc] or not active[cr, cc]:
                        continue
                    visited[cr, cc] = True
                    comp.append((cr, cc))
                    for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        stack.append((cr + dr, cc + dc))
                if not comp:
                    continue
                rmin = min(p[0] for p in comp)
                rmax = max(p[0] for p in comp)
                cmin = min(p[1] for p in comp)
                cmax = max(p[1] for p in comp)
                strength = float(np.mean([grid[p[0], p[1]] for p in comp]))
                regions.append((strength, rmin, rmax, cmin, cmax))

        regions.sort(key=lambda item: item[0], reverse=True)
        boxes: list[DetectedSubjectBox] = []
        for idx, (strength, rmin, rmax, cmin, cmax) in enumerate(regions[: self.max_subjects]):
            y0_px = rmin * cell_h
            y1_px = h if rmax == gh - 1 else (rmax + 1) * cell_h
            x0_px = cmin * cell_w
            x1_px = w if cmax == gw - 1 else (cmax + 1) * cell_w
            # Tighten bbox within region using pixel saliency
            sub_sal = saliency[y0_px:y1_px, x0_px:x1_px]
            sub_ys, sub_xs = np.where(sub_sal >= mean_val + 0.7 * std_val)
            if len(sub_xs) >= 4:
                x0 = (x0_px + float(np.percentile(sub_xs, 5))) / w
                x1 = (x0_px + float(np.percentile(sub_xs, 95))) / w
                y0 = (y0_px + float(np.percentile(sub_ys, 5))) / h
                y1 = (y0_px + float(np.percentile(sub_ys, 95))) / h
            else:
                x0, x1 = x0_px / w, x1_px / w
                y0, y1 = y0_px / h, y1_px / h

            bw = max(0.06, min(1.0, x1 - x0))
            bh = max(0.06, min(1.0, y1 - y0))
            if bw * bh < self.min_area_ratio:
                continue
            x0 = max(0.0, min(1.0 - bw, x0))
            y0 = max(0.0, min(1.0 - bh, y0))
            crop = rgb[
                int(y0 * h) : max(int(y0 * h) + 1, int((y0 + bh) * h)),
                int(x0 * w) : max(int(x0 * w) + 1, int((x0 + bw) * w)),
            ]
            emb = extract_appearance_embedding(crop)
            label = _infer_semantic_label(crop, bw, bh, y0 + bh * 0.5)
            conf = min(0.95, round(0.48 + min(0.47, (strength - mean_val) / max(std_val * 3.5, 1.0)), 4))
            boxes.append(
                DetectedSubjectBox(
                    subject_id=f"det_{idx + 1:02d}",
                    label=label,
                    x=round(x0, 4),
                    y=round(y0, 4),
                    w=round(bw, 4),
                    h=round(bh, 4),
                    confidence=conf,
                    appearance_embedding=emb,
                )
            )
        return boxes


class OpenCVHOGPersonDetector:
    """Optional OpenCV HOG pedestrian + face detector; gracefully reports unavailable if cv2 absent."""

    provider_name = "opencv_hog_v1"

    def __init__(self) -> None:
        self._available = importlib.util.find_spec("cv2") is not None
        self._hog: Any = None

    @property
    def available(self) -> bool:
        return self._available

    def detect(self, frame: SampledFrame) -> list[DetectedSubjectBox]:
        if not self._available:
            return []
        import cv2  # type: ignore[import-not-found]

        if self._hog is None:
            hog = cv2.HOGDescriptor()
            hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
            self._hog = hog
        img = np.clip(frame.rgb, 0, 255).astype(np.uint8)
        h, w = img.shape[:2]
        if h < 128 or w < 64:
            return []
        rects, weights = self._hog.detectMultiScale(img, winStride=(8, 8), padding=(4, 4), scale=1.05)
        out: list[DetectedSubjectBox] = []
        for idx, ((rx, ry, rw, rh), weight) in enumerate(zip(rects, weights)):
            x0, y0 = max(0.0, rx / w), max(0.0, ry / h)
            bw, bh = min(1.0 - x0, rw / w), min(1.0 - y0, rh / h)
            crop = frame.rgb[ry : ry + rh, rx : rx + rw]
            out.append(
                DetectedSubjectBox(
                    subject_id=f"hog_{idx + 1:02d}",
                    label="person",
                    x=round(x0, 4),
                    y=round(y0, 4),
                    w=round(bw, 4),
                    h=round(bh, 4),
                    confidence=min(0.98, round(float(weight), 4)),
                    appearance_embedding=extract_appearance_embedding(crop),
                )
            )
        return out


class UltralyticsYOLODetector:
    """Pluggable Ultralytics YOLO detector adapter (optional runtime dependency)."""

    provider_name = "ultralytics_yolo"

    def __init__(self, model_name: str = "yolov8n.pt", *, confidence_threshold: float = 0.30) -> None:
        self.model_name = model_name
        self.confidence_threshold = confidence_threshold
        self._available = importlib.util.find_spec("ultralytics") is not None
        self._model: Any = None

    @property
    def available(self) -> bool:
        return self._available

    def detect(self, frame: SampledFrame) -> list[DetectedSubjectBox]:
        if not self._available:
            return []
        from ultralytics import YOLO  # type: ignore[import-not-found]

        if self._model is None:
            self._model = YOLO(self.model_name)
        img = np.clip(frame.rgb, 0, 255).astype(np.uint8)
        h, w = img.shape[:2]
        results = self._model.predict(img, conf=self.confidence_threshold, verbose=False)
        boxes: list[DetectedSubjectBox] = []
        for res in results:
            names = getattr(res, "names", {}) or {}
            for idx, box in enumerate(getattr(res, "boxes", [])):
                xyxy = box.xyxy[0].tolist()
                conf = float(box.conf[0])
                cls_id = int(box.cls[0])
                label = str(names.get(cls_id, f"class_{cls_id}"))
                x0 = max(0.0, xyxy[0] / w)
                y0 = max(0.0, xyxy[1] / h)
                x1 = min(1.0, xyxy[2] / w)
                y1 = min(1.0, xyxy[3] / h)
                bw, bh = max(0.02, x1 - x0), max(0.02, y1 - y0)
                crop = frame.rgb[int(y0 * h) : max(int(y0 * h) + 1, int(y1 * h)), int(x0 * w) : max(int(x0 * w) + 1, int(x1 * w))]
                boxes.append(
                    DetectedSubjectBox(
                        subject_id=f"yolo_{idx + 1:02d}",
                        label=label,
                        x=round(x0, 4),
                        y=round(y0, 4),
                        w=round(bw, 4),
                        h=round(bh, 4),
                        confidence=round(conf, 4),
                        appearance_embedding=extract_appearance_embedding(crop),
                    )
                )
        return boxes


class DetectorRegistry:
    """AI-001: Central pluggable object detector registry with honest capability reporting."""

    def __init__(self) -> None:
        self._factories: dict[str, Callable[[], SubjectDetectorProvider]] = {}
        self.register("multi_region_saliency", MultiRegionSaliencyDetector)
        self.register("opencv_hog", OpenCVHOGPersonDetector)
        self.register("ultralytics_yolo", UltralyticsYOLODetector)

    def register(self, name: str, factory: Callable[[], SubjectDetectorProvider]) -> None:
        self._factories[name.strip().lower()] = factory

    def list_backends(self) -> list[dict[str, Any]]:
        status: list[dict[str, Any]] = []
        for name, factory in self._factories.items():
            inst = factory()
            avail = getattr(inst, "available", True)
            status.append(
                {
                    "name": name,
                    "provider_name": getattr(inst, "provider_name", name),
                    "available": bool(avail),
                }
            )
        return status

    def resolve(self, preferred: Optional[str] = None) -> SubjectDetectorProvider:
        if preferred:
            key = preferred.strip().lower()
            if key not in self._factories:
                raise ValueError(f"unknown detector backend: {preferred!r}")
            inst = self._factories[key]()
            if getattr(inst, "available", True):
                return inst
            # Honest graceful fallback if optional backend is not installed
            return MultiRegionSaliencyDetector()
        for candidate in ("ultralytics_yolo", "opencv_hog", "multi_region_saliency"):
            if candidate in self._factories:
                inst = self._factories[candidate]()
                if getattr(inst, "available", True):
                    return inst
        return MultiRegionSaliencyDetector()


DEFAULT_DETECTOR_REGISTRY = DetectorRegistry()
