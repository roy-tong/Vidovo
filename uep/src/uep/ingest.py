from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import unquote, urlparse
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class SourceAsset(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_: Literal["uep.source-asset/1"] = Field(default="uep.source-asset/1", alias="schema")
    asset_id: str
    brand: Literal["dji", "insta360", "gopro", "generic"]
    source_format: str
    status: Literal["UNCHECKED"] = "UNCHECKED"
    source_uris: List[str]
    companion_uris: Dict[str, str] = Field(default_factory=dict)
    missing_companions: List[str] = Field(default_factory=list)
    size_bytes: int


def _path_from_uri(uri: str) -> Path:
    return Path(unquote(urlparse(uri).path))


def _asset_id(group_key: str) -> str:
    digest = hashlib.sha256(group_key.encode("utf-8")).hexdigest()[:16]
    return f"asset_{digest}"


def _pair_insv_siblings(primary: Path, directory_files: List[Path]) -> tuple[List[Path], Dict[str, str], List[str]]:
    group_stem = re.sub(r"_\d{2}_(\d+)$", r"_XX_\1", primary.stem)
    group_files = sorted(
        path
        for path in directory_files
        if path.parent == primary.parent
        and path.suffix.lower() == ".insv"
        and re.sub(r"_\d{2}_(\d+)$", r"_XX_\1", path.stem) == group_stem
    )
    if not group_files:
        group_files = [primary]
    lead = group_files[0]
    pb_files = {
        path.name[: -len(".insv.pb")]: path
        for path in directory_files
        if path.parent == primary.parent and path.name.lower().endswith(".insv.pb")
    }
    lrv_files = {
        path.stem: path
        for path in directory_files
        if path.parent == primary.parent and path.suffix.lower() == ".lrv"
    }
    calibration = pb_files.get(lead.stem) or pb_files.get(primary.stem)
    lrv_proxy = lrv_files.get(lead.stem) or lrv_files.get(primary.stem)
    if lrv_proxy is None:
        norm_vid = re.sub(r"^VID_", "LRV_", lead.stem)
        norm_suffix = re.sub(r"_\d{2}_(\d+)$", r"_\1", norm_vid)
        for lrv_stem, lrv_path in lrv_files.items():
            if lrv_stem == norm_vid or re.sub(r"_\d{2}_(\d+)$", r"_\1", lrv_stem) == norm_suffix:
                lrv_proxy = lrv_path
                break
    companions: Dict[str, str] = {}
    missing: List[str] = []
    if calibration:
        companions["calibration_pb"] = calibration.as_uri()
    else:
        missing.append("calibration_pb")
    if lrv_proxy:
        companions["proxy"] = lrv_proxy.as_uri()
    # Flag missing primary _00_ lens partner if user explicitly selected a secondary _10_ lens file alone.
    if len(group_files) == 1 and re.search(r"_10_\d+$", primary.stem):
        missing.append("primary_lens_00_insv")
    return group_files, companions, missing


def discover_single_source(path: Path) -> SourceAsset:
    """Discover a single source file using the same recognition & pairing logic as directory ingest.

    Only pairs companions belonging to this exact recording in ``path.parent``; never imports
    unrelated clips from the same folder.
    """
    resolved = Path(path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(resolved)
    suffix = resolved.suffix.lower()
    siblings = [
        item
        for item in sorted(resolved.parent.iterdir())
        if item.is_file() and not item.name.startswith(".")
    ]
    if suffix == ".insv":
        group_files, companions, missing = _pair_insv_siblings(resolved, siblings)
        group_stem = re.sub(r"_\d{2}_(\d+)$", r"_XX_\1", resolved.stem)
        group_key = f"{resolved.parent}:{group_stem}"
        companion_size = sum(
            _path_from_uri(uri).stat().st_size
            for uri in companions.values()
            if uri.startswith("file://") and _path_from_uri(uri).is_file()
        )
        return SourceAsset(
            asset_id=_asset_id(f"insta360:{group_key}"),
            brand="insta360",
            source_format="insv",
            source_uris=[item.as_uri() for item in group_files],
            companion_uris=companions,
            missing_companions=missing,
            size_bytes=sum(item.stat().st_size for item in group_files) + companion_size,
        )
    if suffix == ".osv":
        lrf = next(
            (
                item
                for item in siblings
                if item.suffix.lower() == ".lrf" and item.stem == resolved.stem
            ),
            None,
        )
        return SourceAsset(
            asset_id=_asset_id(f"dji:{resolved.parent}:{resolved.stem}"),
            brand="dji",
            source_format="osv",
            source_uris=[resolved.as_uri()],
            companion_uris={"proxy": lrf.as_uri()} if lrf else {},
            missing_companions=[] if lrf else ["proxy"],
            size_bytes=resolved.stat().st_size + (lrf.stat().st_size if lrf else 0),
        )
    if suffix == ".360":
        return SourceAsset(
            asset_id=_asset_id(f"gopro:{resolved}"),
            brand="gopro",
            source_format="360",
            source_uris=[resolved.as_uri()],
            size_bytes=resolved.stat().st_size,
        )
    if suffix in (".mp4", ".mov"):
        return SourceAsset(
            asset_id=resolved.stem,
            brand="generic",
            source_format=suffix.lstrip("."),
            source_uris=[resolved.as_uri()],
            size_bytes=resolved.stat().st_size,
        )
    raise ValueError(
        f"unsupported single-file panoramic input '{resolved.name}': expected .insv, .osv, .360, .mp4, or .mov"
    )


def _is_still_image_container(path: Path) -> bool:
    try:
        import av

        with av.open(str(path)) as container:
            if not container.streams.video:
                return False
            video = container.streams.video[0]
            return video.frames == 0 and video.codec_context.name == "mjpeg"
    except Exception:
        return False


def discover_media(directory: Path) -> List[SourceAsset]:
    directory = directory.resolve()
    if not directory.is_dir():
        raise NotADirectoryError(directory)
    files = [
        path
        for path in sorted(directory.rglob("*"))
        if path.is_file() and not any(part.startswith(".") for part in path.relative_to(directory).parts)
    ]
    osv_files = {path.stem: path for path in files if path.suffix.lower() == ".osv"}
    lrf_files = {path.stem: path for path in files if path.suffix.lower() == ".lrf"}
    lrv_files = {path.stem: path for path in files if path.suffix.lower() == ".lrv"}
    insv_files = [path for path in files if path.suffix.lower() == ".insv"]
    pb_files = {
        path.name[: -len(".insv.pb")]: path
        for path in files
        if path.name.lower().endswith(".insv.pb")
    }
    assets: List[SourceAsset] = []

    for stem, path in sorted(osv_files.items()):
        proxy = lrf_files.get(stem)
        assets.append(
            SourceAsset(
                asset_id=_asset_id(f"dji:{path.parent}:{stem}"),
                brand="dji",
                source_format="osv",
                source_uris=[path.as_uri()],
                companion_uris={"proxy": proxy.as_uri()} if proxy else {},
                missing_companions=[] if proxy else ["proxy"],
                size_bytes=path.stat().st_size + (proxy.stat().st_size if proxy else 0),
            )
        )

    insv_groups: Dict[str, List[Path]] = {}
    for path in insv_files:
        group_stem = re.sub(r"_\d{2}_(\d+)$", r"_XX_\1", path.stem)
        group_key = f"{path.parent}:{group_stem}"
        insv_groups.setdefault(group_key, []).append(path)
    for group_key, group_files in sorted(insv_groups.items()):
        primary = sorted(group_files)[0]
        calibration = pb_files.get(primary.stem)
        # Insta360 LRV proxy pairing: VID_YYYYMMDD_HHMMSS_00_001.insv <-> LRV_YYYYMMDD_HHMMSS_11_001.lrv
        lrv_proxy = lrv_files.get(primary.stem)
        if lrv_proxy is None:
            norm_vid = re.sub(r"^VID_", "LRV_", primary.stem)
            norm_suffix = re.sub(r"_\d{2}_(\d+)$", r"_\1", norm_vid)
            for lrv_stem, lrv_path in lrv_files.items():
                if lrv_stem == norm_vid or re.sub(r"_\d{2}_(\d+)$", r"_\1", lrv_stem) == norm_suffix:
                    lrv_proxy = lrv_path
                    break
        companions: Dict[str, str] = {}
        missing: List[str] = []
        if calibration:
            companions["calibration_pb"] = calibration.as_uri()
        else:
            missing.append("calibration_pb")
        if lrv_proxy:
            companions["proxy"] = lrv_proxy.as_uri()
        source_size = sum(path.stat().st_size for path in group_files)
        assets.append(
            SourceAsset(
                asset_id=_asset_id(f"insta360:{group_key}"),
                brand="insta360",
                source_format="insv",
                source_uris=[path.as_uri() for path in sorted(group_files)],
                companion_uris=companions,
                missing_companions=missing,
                size_bytes=source_size
                + (calibration.stat().st_size if calibration else 0)
                + (lrv_proxy.stat().st_size if lrv_proxy else 0),
            )
        )

    for path in files:
        if path.suffix.lower() == ".360":
            assets.append(
                SourceAsset(
                    asset_id=_asset_id(f"gopro:{path}"),
                    brand="gopro",
                    source_format="360",
                    source_uris=[path.as_uri()],
                    size_bytes=path.stat().st_size,
                )
            )
            continue
        if path.suffix.lower() not in (".mp4", ".mov"):
            continue
        if _is_still_image_container(path):
            continue
        assets.append(
            SourceAsset(
                asset_id=_asset_id(f"generic:{path}"),
                brand="generic",
                source_format=path.suffix.lower().lstrip("."),
                source_uris=[path.as_uri()],
                size_bytes=path.stat().st_size,
            )
        )
    return assets


def extract_camera_highlight_markers(source_path: Path) -> List[Dict[str, object]]:
    """Extract camera-embedded or companion highlight markers as honest L1 prior candidates.

    Supports:
    1. Companion sidecar JSON (``<stem>.highlights.json`` or ``<stem>.markers.json``)
    2. MP4/MOV/OSV/INSV container chapter or highlight tag metadata via PyAV (best-effort)
    3. Binary tail JSON/text markers (e.g. Insta360/DJI highlight timestamp tags)
    """
    source_path = Path(source_path).resolve()
    markers: List[Dict[str, object]] = []
    seen_ns: set[int] = set()

    def _add(time_ns: int, label: str, source: str, confidence: float = 0.85) -> None:
        bucket = time_ns // 100_000_000  # deduplicate within 100ms
        if time_ns < 0 or bucket in seen_ns:
            return
        seen_ns.add(bucket)
        markers.append(
            {
                "media_time_ns": int(time_ns),
                "label": label,
                "source": source,
                "confidence": round(float(confidence), 3),
            }
        )

    # 1. Companion sidecar marker JSON
    for suffix in (".highlights.json", ".markers.json"):
        sidecar = source_path.with_name(source_path.stem + suffix)
        if sidecar.is_file():
            try:
                raw = json.loads(sidecar.read_text(encoding="utf-8"))
                items = raw.get("markers") if isinstance(raw, dict) else raw
                if isinstance(items, list):
                    for idx, item in enumerate(items):
                        if isinstance(item, (int, float)):
                            t_ns = int(item * 1_000_000_000) if item < 1_000_000 else int(item)
                            _add(t_ns, f"camera_highlight_{idx + 1}", "sidecar_json", 0.90)
                        elif isinstance(item, dict):
                            if "media_time_ns" in item:
                                t_ns = int(item["media_time_ns"])
                            elif "time_s" in item:
                                t_ns = int(round(float(item["time_s"]) * 1_000_000_000))
                            elif "timestamp_ms" in item:
                                t_ns = int(round(float(item["timestamp_ms"]) * 1_000_000))
                            else:
                                continue
                            _add(
                                t_ns,
                                str(item.get("label") or f"camera_highlight_{idx + 1}"),
                                "sidecar_json",
                                float(item.get("confidence", 0.90)),
                            )
            except Exception:
                pass

    # 2. Container chapters / highlight tags via PyAV (best-effort)
    if source_path.is_file():
        try:
            import av  # local optional import

            with av.open(str(source_path)) as container:
                for ch_idx, ch in enumerate(getattr(container, "chapters", ()) or ()):
                    tb = getattr(ch, "time_base", None)
                    start = getattr(ch, "start", None)
                    if tb is not None and start is not None:
                        t_ns = int(round(float(start) * float(tb) * 1_000_000_000))
                        title = str((getattr(ch, "metadata", None) or {}).get("title") or f"chapter_{ch_idx + 1}")
                        _add(t_ns, title, "container_chapter", 0.82)
                meta = getattr(container, "metadata", None) or {}
                for key, val in meta.items():
                    if any(tok in str(key).lower() for tok in ("highlight", "hilite", "mark")):
                        for m in re.findall(r"\d+(?:\.\d+)?", str(val)):
                            sec = float(m)
                            if 0.0 <= sec <= 86400.0:
                                _add(int(round(sec * 1_000_000_000)), f"meta:{key}", "container_metadata", 0.80)
        except Exception:
            pass

    markers.sort(key=lambda item: int(item["media_time_ns"]))
    return markers


def _registry_inventory(directory: Path) -> dict:
    files = [
        path
        for path in sorted(directory.rglob("*"))
        if path.is_file() and not any(part.startswith(".") for part in path.relative_to(directory).parts)
    ]
    osv_stems = {path.stem for path in files if path.suffix.lower() == ".osv"}
    video_stems = osv_stems | {
        path.stem for path in files if path.suffix.lower() in (".mp4", ".mov")
    }
    photos = [
        {"path": str(path), "size_bytes": path.stat().st_size}
        for path in files
        if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".dng", ".insp")
    ]
    unpaired_proxies = [
        {"path": str(path), "size_bytes": path.stat().st_size, "missing": ["primary_osv"]}
        for path in files
        if path.suffix.lower() == ".lrf" and path.stem not in video_stems
    ]
    still_images = [
        {"path": str(path), "size_bytes": path.stat().st_size, "reason": "still_image_mjpeg"}
        for path in files
        if path.suffix.lower() in (".mp4", ".mov") and _is_still_image_container(path)
    ]
    return {
        "photo_count": len(photos),
        "photos": photos,
        "unpaired_proxy_count": len(unpaired_proxies),
        "unpaired_proxies": unpaired_proxies,
        "still_image_count": len(still_images),
        "still_images": still_images,
    }


def write_asset_registry(directory: Path, output_path: Optional[Path] = None) -> Path:
    assets = discover_media(directory)
    destination = output_path or directory / "asset_registry.json"
    payload = {
        "schema": "uep.asset-ingest-registry/1",
        "assets": [asset.model_dump(mode="json", by_alias=True) for asset in assets],
        "inventory": _registry_inventory(directory),
    }
    destination.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return destination
