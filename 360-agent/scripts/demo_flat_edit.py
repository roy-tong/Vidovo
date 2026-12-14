#!/usr/bin/env python3
"""Generate a short vertical clip and run the planar edit path end to end."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import imageio_ffmpeg

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="vidovo-flat-demo-"))
    source = work / "vertical.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=360x640:rate=25:duration=6",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=6",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(source),
        ],
        check=True,
    )
    runtime = work / "runtime"
    command = [
        str(ROOT / ".venv" / "bin" / "vidovo"),
        "edit",
        str(source),
        "--task",
        "做成竖屏运动集锦",
        "--pipeline",
        "planar",
        "--aspect-ratio",
        "9:16",
        "--target-duration-seconds",
        "4",
        "--max-shots",
        "2",
        "--mode",
        "pro",
        "--allow-partial",
    ]
    result = subprocess.run(
        command,
        cwd=ROOT,
        env={"AGENT360_RUNTIME_DIR": str(runtime), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr, file=sys.stderr)
        return result.returncode
    job = json.loads(result.stdout.split("\n", 1)[1])
    workspace = Path(job["stage_refs"]["workspace"])
    print(json.dumps(
        {
            "job_id": job["job_id"],
            "status": job["status"],
            "workspace": str(workspace),
            "reel": str(workspace / "highlight_reel.mp4"),
            "premiere": str(workspace / "exports" / "timeline_premiere.xml"),
            "resolve": str(workspace / "exports" / "timeline_resolve.otio"),
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
