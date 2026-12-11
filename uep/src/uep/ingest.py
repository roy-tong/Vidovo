from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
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


def _asset_id(group_key: str) -> str:
    digest = hashlib.sha256(group_key.encode("utf-8")).hexdigest()[:16]
    return f"asset_{digest}"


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
        source_size = sum(path.stat().st_size for path in group_files)
        assets.append(
            SourceAsset(
                asset_id=_asset_id(f"insta360:{group_key}"),
                brand="insta360",
                source_format="insv",
                source_uris=[path.as_uri() for path in sorted(group_files)],
                companion_uris={"calibration_pb": calibration.as_uri()} if calibration else {},
                missing_companions=[] if calibration else ["calibration_pb"],
                size_bytes=source_size + (calibration.stat().st_size if calibration else 0),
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


def write_asset_registry(directory: Path, output_path: Optional[Path] = None) -> Path:
    assets = discover_media(directory)
    destination = output_path or directory / "asset_registry.json"
    payload = {
        "schema": "uep.asset-ingest-registry/1",
        "assets": [asset.model_dump(mode="json", by_alias=True) for asset in assets],
    }
    destination.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return destination
