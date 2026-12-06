from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import List, Literal, Tuple

import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, field_validator

from uep.project import sha256_file
from uep.reproject import render_perspective
from uep.viewpoints import quaternion_from_direction


class ViewportModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class ViewportRequest(ViewportModel):
    request_id: str
    asset_id: str
    direction_xyz: Tuple[float, float, float]
    hfov_rad: float = Field(gt=0, lt=math.pi)
    media_times_ns: List[int] = Field(min_length=1)
    width: int = Field(default=640, gt=1)
    height: int = Field(default=360, gt=1)

    @field_validator("direction_xyz")
    @classmethod
    def normalize_direction(cls, value):
        direction = np.asarray(value, dtype=np.float64)
        if not np.isfinite(direction).all() or np.linalg.norm(direction) < 1e-12:
            raise ValueError("direction must be a finite non-zero XYZ vector")
        return tuple((direction / np.linalg.norm(direction)).tolist())

    @field_validator("media_times_ns")
    @classmethod
    def validate_times(cls, value):
        if any(media_time_ns < 0 for media_time_ns in value):
            raise ValueError("viewport media times must be non-negative")
        return value

    def content_sha256(self) -> str:
        payload = self.model_dump(mode="json", by_alias=True, exclude={"request_id"})
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


class ViewportEvidence(ViewportModel):
    schema_: Literal["org.ovolab.vidovo.viewport-evidence/1"] = Field(
        default="org.ovolab.vidovo.viewport-evidence/1", alias="schema"
    )
    request_id: str
    asset_id: str
    request_sha256: str
    files: List[str]
    file_sha256: List[str]
    media_times_ns: List[int]
    quaternion_wxyz: List[float]
    hfov_rad: float
    status: Literal["OBSERVED"] = "OBSERVED"


def render_viewport_evidence(stream, request: ViewportRequest, output_directory: Path) -> ViewportEvidence:
    output_directory.mkdir(parents=True, exist_ok=True)
    quaternion = quaternion_from_direction(request.direction_xyz)
    files = []
    hashes = []
    for index, media_time_ns in enumerate(request.media_times_ns):
        frame = stream.read_frame(media_time_ns)
        view = render_perspective(frame.rgb, request.width, request.height, request.hfov_rad, quaternion)
        path = output_directory / f"{request.request_id}_{index:02d}.jpg"
        Image.fromarray(view).save(path)
        files.append(str(path))
        hashes.append(sha256_file(path))
    return ViewportEvidence(
        request_id=request.request_id,
        asset_id=request.asset_id,
        request_sha256=request.content_sha256(),
        files=files,
        file_sha256=hashes,
        media_times_ns=request.media_times_ns,
        quaternion_wxyz=quaternion.tolist(),
        hfov_rad=request.hfov_rad,
    )
