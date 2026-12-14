"""Layered Inference & Render Cache (C0-C6) with dependency invalidation.

Layers:
- C0: Asset identification & projection detection
- C1: Media proxy, audio & IMU extraction
- C2: Subjects, semantics, ASR, OCR & trajectories
- C3: Events & highlight candidates
- C4: Shot plans & low-res previews
- C5: High-quality rendered shots
- C6: Final timeline & assembled output
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

CacheLayer = Literal["C0", "C1", "C2", "C3", "C4", "C5", "C6"]

CACHE_LAYER_ORDER: tuple[CacheLayer, ...] = ("C0", "C1", "C2", "C3", "C4", "C5", "C6")


class CacheEntryMeta(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_: Literal["org.ovolab.vidovo.cache-entry/2"] = Field(
        default="org.ovolab.vidovo.cache-entry/2", alias="schema"
    )
    layer: CacheLayer
    key: str
    content_fingerprint: str
    model_version: str
    dependency_hash: str
    created_at: str


def compute_dependency_hash(parts: dict[str, Any]) -> str:
    canonical = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class LayeredInferenceCache:
    """Disk-backed versioned C0-C6 cache supporting downstream cascade invalidation."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _layer_dir(self, layer: CacheLayer) -> Path:
        path = self.root / layer
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _entry_paths(self, layer: CacheLayer, key: str) -> tuple[Path, Path]:
        safe = "".join(c if c.isalnum() or c in "_-" else "_" for c in key)[:80]
        layer_dir = self._layer_dir(layer)
        return layer_dir / f"{safe}.meta.json", layer_dir / f"{safe}.data.json"

    def put(
        self,
        layer: CacheLayer,
        key: str,
        payload: Any,
        *,
        content_fingerprint: str,
        model_version: str,
        dependencies: Optional[dict[str, Any]] = None,
    ) -> CacheEntryMeta:
        dep_hash = compute_dependency_hash(
            {
                "content_fingerprint": content_fingerprint,
                "model_version": model_version,
                "dependencies": dependencies or {},
            }
        )
        meta = CacheEntryMeta(
            layer=layer,
            key=key,
            content_fingerprint=content_fingerprint,
            model_version=model_version,
            dependency_hash=dep_hash,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        meta_path, data_path = self._entry_paths(layer, key)
        meta_path.write_text(meta.model_dump_json(indent=2, by_alias=True) + "\n", encoding="utf-8")
        data_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        return meta

    def get(
        self,
        layer: CacheLayer,
        key: str,
        *,
        content_fingerprint: str,
        model_version: str,
        dependencies: Optional[dict[str, Any]] = None,
    ) -> Optional[Any]:
        meta_path, data_path = self._entry_paths(layer, key)
        if not meta_path.is_file() or not data_path.is_file():
            return None
        try:
            meta = CacheEntryMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        expected_hash = compute_dependency_hash(
            {
                "content_fingerprint": content_fingerprint,
                "model_version": model_version,
                "dependencies": dependencies or {},
            }
        )
        if meta.dependency_hash != expected_hash:
            return None
        try:
            return json.loads(data_path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def invalidate_from(self, layer: CacheLayer, key_prefix: Optional[str] = None) -> int:
        """Invalidate entries at `layer` and all downstream layers."""
        start_idx = CACHE_LAYER_ORDER.index(layer)
        removed = 0
        for target_layer in CACHE_LAYER_ORDER[start_idx:]:
            layer_dir = self.root / target_layer
            if not layer_dir.is_dir():
                continue
            for file in list(layer_dir.iterdir()):
                if key_prefix and not file.name.startswith(key_prefix):
                    continue
                if file.is_file():
                    file.unlink()
                    removed += 1
        return removed

    def stats(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for layer in CACHE_LAYER_ORDER:
            layer_dir = self.root / layer
            counts[layer] = len(list(layer_dir.glob("*.data.json"))) if layer_dir.is_dir() else 0
        return counts
