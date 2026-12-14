from __future__ import annotations

import json
from pathlib import Path


def render_cache_report(root: Path) -> dict:
    """List stream-render sidecars and whether their outputs still exist.

    This is a read-only cache inventory. It does not re-render, delete or
    promote any output.
    """
    root = Path(root).resolve()
    entries = []
    if root.is_dir():
        for sidecar in sorted(root.rglob("*.mp4.json")):
            output = Path(str(sidecar)[: -len(".json")])
            try:
                payload = json.loads(sidecar.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            entries.append(
                {
                    "sidecar": str(sidecar),
                    "output": str(output),
                    "output_exists": output.is_file(),
                    "recipe_sha256": payload.get("render_recipe_sha256"),
                    "frame_count": payload.get("frame_count"),
                    "backend": payload.get("backend"),
                    "backend_version": payload.get("backend_version"),
                    "effective_horizontal_samples": payload.get("effective_horizontal_samples"),
                }
            )
    return {
        "schema": "org.ovolab.vidovo.render-cache/1",
        "root": str(root),
        "count": len(entries),
        "with_output": sum(1 for item in entries if item["output_exists"]),
        "entries": entries,
        "note": "Cache inventory only; selective re-render still uses the recipe hash and per-shot render path.",
    }
