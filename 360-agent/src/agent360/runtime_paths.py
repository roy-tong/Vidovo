"""Workspace and runtime directory path resolution for Vidovo JobService."""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from typing import Optional

def _resolve_workspace_root(workspace: Optional[Path] = None) -> Path:
    if workspace is not None:
        return Path(workspace).expanduser().resolve()
    env_workspace = os.environ.get("AGENT360_WORKSPACE")
    if env_workspace:
        return Path(env_workspace).expanduser().resolve()
    current = Path.cwd().resolve()
    markers = (".git", "pyproject.toml", "uep.json", ".vidovo-workspace")
    for candidate in (current, *current.parents):
        if any((candidate / marker).exists() for marker in markers):
            return candidate
    return current


def default_runtime_root(workspace: Optional[Path] = None) -> Path:
    """Stable user-level runtime root partitioned by resolved workspace/project root."""
    override = os.environ.get("AGENT360_RUNTIME_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":  # pragma: no cover - exercised on Windows CI
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":  # pragma: no cover - platform-specific
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    digest = hashlib.sha256(str(_resolve_workspace_root(workspace)).encode("utf-8")).hexdigest()[:16]
    return base / "ovo" / "vidovo" / "workspaces" / digest

