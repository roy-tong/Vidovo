from __future__ import annotations

from pathlib import Path
from typing import List, Literal, Tuple

from pydantic import BaseModel, Field


class InsvViewKeyframe(BaseModel):
    frame: int = Field(ge=0)
    yaw: float
    pitch: float = 0
    roll: float = 0
    fov: float = Field(gt=0, lt=180)
    depth: float = Field(default=0, ge=0, le=1)
    ease: Literal["smooth", "linear", "hold"] = "smooth"


def write_insv_studio_project(
    path: Path,
    segments: List[Tuple[int, int]],
    keyframes: List[InsvViewKeyframe],
) -> Path:
    if any(start < 0 or end <= start for start, end in segments):
        raise ValueError("INSV Studio segments must be non-empty frame ranges")
    frames = [keyframe.frame for keyframe in keyframes]
    if frames != sorted(frames) or len(set(frames)) != len(frames):
        raise ValueError("INSV Studio keyframes must have strictly increasing frame indices")
    lines = [f"{start} {end}" for start, end in segments]
    lines.extend(
        f"keyframe {keyframe.frame} {keyframe.yaw:g} {keyframe.pitch:g} {keyframe.roll:g} "
        f"{keyframe.fov:g} {keyframe.depth:g} {keyframe.ease}"
        for keyframe in keyframes
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
