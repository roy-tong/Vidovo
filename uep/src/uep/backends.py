from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import List, Optional

import imageio_ffmpeg

from uep.project import sha256_file


class BackendUnavailable(RuntimeError):
    pass


def _workspace_root() -> Path:
    return Path(__file__).resolve().parents[3]


def insv_studio_executable() -> Path:
    configured = os.environ.get("INSV_STUDIO_CLI")
    candidates = [
        Path(configured) if configured else None,
        _workspace_root()
        / "third_party"
        / "insv-studio-release"
        / "INSV Studio.app"
        / "Contents"
        / "MacOS"
        / "insv",
    ]
    for candidate in candidates:
        if candidate and candidate.is_file():
            # Prefer the native binary over the #!/bin/bash wrapper because macOS SIP
            # strips DYLD_LIBRARY_PATH when exec'ing /bin/bash.
            native = candidate.with_name(f"{candidate.name}-real")
            if native.is_file():
                return native.resolve()
            return candidate.resolve()
    raise BackendUnavailable(
        "INSV Studio CLI not found; set INSV_STUDIO_CLI to the standalone insv executable"
    )


def osvtool_executable() -> Path:
    configured = os.environ.get("OSVTOOL_CLI")
    candidates = [
        Path(configured) if configured else None,
        _workspace_root()
        / "third_party"
        / "OpenOSV"
        / "build"
        / "macos-homebrew"
        / "bin"
        / "osvtool",
        _workspace_root()
        / "third_party"
        / "OpenOSV"
        / "build"
        / "macos-release"
        / "bin"
        / "osvtool",
    ]
    for candidate in candidates:
        if candidate and candidate.is_file():
            # Prefer the native binary over the #!/bin/bash wrapper because macOS SIP
            # strips DYLD_LIBRARY_PATH when exec'ing /bin/bash.
            native = candidate.with_name(f"{candidate.name}-real")
            if native.is_file():
                return native.resolve()
            return candidate.resolve()
    raise BackendUnavailable(
        "osvtool not found; build OpenOSV or set OSVTOOL_CLI to the executable"
    )


def _run(
    command: List[str], timeout: int = 300, env: Optional[dict] = None
) -> subprocess.CompletedProcess:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=env)
    if result.returncode:
        raise RuntimeError(
            f"backend command failed ({result.returncode}): {' '.join(command)}\n{result.stderr.strip()}"
        )
    return result


def _ffmpeg_environment() -> dict:
    env = os.environ.copy()
    executable = Path(imageio_ffmpeg.get_ffmpeg_exe())
    shim_dir = _workspace_root() / "third_party" / "toolchain" / "bin"
    shim_dir.mkdir(parents=True, exist_ok=True)
    shim = shim_dir / "ffmpeg"
    if not shim.exists():
        shim.symlink_to(executable)
    env["PATH"] = str(shim_dir) + os.pathsep + str(executable.parent) + os.pathsep + env.get("PATH", "")
    return env


def probe_insv_studio(source_path: Path, raw_meta: bool = False) -> dict:
    source_path = source_path.resolve()
    executable = insv_studio_executable()
    command = [str(executable), "inspect"]
    if raw_meta:
        command.append("--raw-meta")
    command.append(str(source_path))
    result = _run(command, timeout=180)
    return {
        "schema": "uep.raw-import-receipt/1",
        "backend": "insv-studio",
        "backend_version": "0.0.4",
        "backend_sha256": sha256_file(executable),
        "source": str(source_path),
        "source_sha256": sha256_file(source_path),
        "status": "PASS",
        "report_text": result.stdout,
        "stderr": result.stderr,
    }


def render_insv_sphere_frame(
    source_path: Path,
    output_path: Path,
    time_seconds: float,
    width: int,
) -> dict:
    executable = insv_studio_executable()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result = _run(
        [
            str(executable),
            "stitch",
            str(source_path.resolve()),
            "--time",
            f"{time_seconds:.9f}",
            "--width",
            str(width),
            "--out",
            str(output_path),
        ],
        timeout=300,
        env=_ffmpeg_environment(),
    )
    return {
        "backend": "insv-studio",
        "operation": "stitch_frame",
        "output": str(output_path),
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def render_insv_dynamic(
    source_path: Path,
    output_directory: Path,
    start_seconds: float,
    end_seconds: float,
    width: int = 1080,
    horizon: str = "level",
) -> dict:
    executable = insv_studio_executable()
    output_directory.mkdir(parents=True, exist_ok=True)
    before = {path for path in output_directory.glob("*.mp4")}
    result = _run(
        [
            str(executable),
            "export",
            str(source_path.resolve()),
            "--range",
            f"{start_seconds:.9f}-{end_seconds:.9f}",
            "--wide",
            "--width",
            str(width),
            "--horizon",
            horizon,
            "--codec",
            "h264",
            "--out",
            str(output_directory),
        ],
        timeout=1800,
    )
    created = sorted(set(output_directory.glob("*.mp4")) - before)
    if not created:
        raise RuntimeError(f"INSV Studio reported success but created no MP4: {result.stdout}")
    return {
        "backend": "insv-studio",
        "operation": "dynamic_export",
        "outputs": [str(path) for path in created],
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def _openosv_environment() -> dict:
    env = _ffmpeg_environment()
    root = _workspace_root()
    cellar = root / "third_party" / "homebrew" / "Cellar"
    cellar_libs = sorted(cellar.glob("*/*/lib")) if cellar.is_dir() else []
    candidates = [
        *cellar_libs,
        root / "third_party" / "homebrew" / "lib",
        root / "third_party" / "homebrew" / "ffmpeg" / "lib",
        root / "artifacts" / "toolchain" / "ffmpeg" / "lib",
        Path("/opt/homebrew/lib"),
        Path("/usr/local/lib"),
    ]
    lib_dirs = [str(p) for p in candidates if p.is_dir()]
    existing = env.get("DYLD_LIBRARY_PATH", "")
    if existing:
        lib_dirs.append(existing)
    if lib_dirs:
        env["DYLD_LIBRARY_PATH"] = os.pathsep.join(lib_dirs)
    return env


def probe_openosv(source_path: Path) -> dict:
    source_path = source_path.resolve()
    executable = osvtool_executable()
    result = _run(
        [str(executable), "probe", str(source_path), "--json", "-"],
        timeout=180,
        env=_openosv_environment(),
    )
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"osvtool returned invalid JSON: {result.stdout[:500]}") from error
    return {
        "schema": "uep.raw-import-receipt/1",
        "backend": "openosv",
        "backend_version": "0.6.5",
        "backend_sha256": sha256_file(executable),
        "source": str(source_path),
        "source_sha256": sha256_file(source_path),
        "status": "PASS",
        "report": report,
        "stderr": result.stderr,
    }


def extract_openosv_imu(source_path: Path, output_path: Path) -> dict:
    executable = osvtool_executable()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result = _run(
        [str(executable), "extract", str(source_path.resolve()), "--imu", str(output_path), "--dense"],
        timeout=300,
        env=_openosv_environment(),
    )
    return {
        "backend": "openosv",
        "operation": "extract_imu_dense",
        "output": str(output_path),
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def render_openosv_sphere_frames(
    source_path: Path,
    output_directory: Path,
    output_size: str,
    frame_count: int,
    device: str,
) -> dict:
    if frame_count <= 0:
        raise ValueError("frame count must be positive")
    executable = osvtool_executable()
    output_directory.mkdir(parents=True, exist_ok=True)
    output_pattern = output_directory / "%05d.png"
    command = [
        str(executable),
        "render",
        str(source_path.resolve()),
        "--mode",
        "equirect",
        "--size",
        output_size,
        "--stab",
        "off",
        "--color",
        "709",
        "--device",
        device,
        "--out",
        str(output_pattern),
        "--range",
        f"0-{frame_count - 1}",
    ]
    result = _run(command, timeout=1800, env=_openosv_environment())
    expected = [output_directory / f"{index:05d}.png" for index in range(frame_count)]
    created = sorted(output_directory.glob("*.png"))
    if created != expected:
        missing = [path.name for path in expected if not path.is_file()]
        if missing:
            raise RuntimeError(f"osvtool missing expected frames: {', '.join(missing)}")
        raise RuntimeError(
            f"osvtool frame count mismatch: expected {frame_count}, got {len(created)}"
        )
    return {
        "backend": "openosv",
        "operation": "equirect_frame_sequence",
        "frame_count": frame_count,
        "frames": [str(path) for path in expected],
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def render_openosv_sphere(
    source_path: Path,
    output_path: Path,
    output_size: str,
    frame_range: Optional[str],
    device: str,
) -> dict:
    executable = osvtool_executable()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(executable),
        "render",
        str(source_path.resolve()),
        "--mode",
        "equirect",
        "--size",
        output_size,
        "--stab",
        "off",
        "--color",
        "709",
        "--device",
        device,
        "--codec",
        "libx265",
        "--ffmpeg",
        imageio_ffmpeg.get_ffmpeg_exe(),
        "--out",
        str(output_path),
    ]
    if frame_range:
        command.extend(["--range", frame_range])
    else:
        command.append("--all")
    result = _run(command, timeout=1800, env=_openosv_environment())
    return {
        "backend": "openosv",
        "operation": "equirect_render",
        "output": str(output_path),
        "stdout": result.stdout,
        "stderr": result.stderr,
    }
