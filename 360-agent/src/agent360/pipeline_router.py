"""Choose the planar or spherical edit pipeline for an edit job."""

from __future__ import annotations

from pathlib import Path

import av

from agent360.jobs import JobManifest
from uep.ingest import discover_media

RAW_SUFFIXES = {".insv", ".osv", ".360"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}


def is_equirectangular_video(path: Path) -> bool | None:
    try:
        with av.open(str(path)) as container:
            if not container.streams.video:
                return False
            video = container.streams.video[0]
            return video.height > 0 and 1.9 <= video.width / video.height <= 2.1
    except Exception:
        return None


def select_edit_pipeline(job: JobManifest) -> str:
    explicit = str(job.preferences.get("pipeline", "auto")).strip().lower()
    if explicit in ("planar", "spatial"):
        return explicit
    source = Path(job.source_directory).resolve()
    if source.is_file():
        if source.suffix.casefold() in RAW_SUFFIXES:
            return "spatial"
        return "spatial" if is_equirectangular_video(source) else "planar"
    if not source.is_dir():
        return "spatial"
    assets = discover_media(source)
    has_raw = any(asset.brand in ("dji", "insta360", "gopro") for asset in assets)
    videos = [
        path
        for path in sorted(source.rglob("*"))
        if path.is_file() and path.suffix.casefold() in VIDEO_SUFFIXES
    ]
    flat_videos = [path for path in videos if is_equirectangular_video(path) is False]
    panorama_videos = [path for path in videos if is_equirectangular_video(path) is True]
    if flat_videos and (has_raw or panorama_videos):
        return "mixed"
    if has_raw or panorama_videos:
        return "spatial"
    return "planar"
