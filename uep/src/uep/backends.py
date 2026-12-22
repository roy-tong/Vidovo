from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Set

import imageio_ffmpeg

from uep.project import sha256_file


class BackendUnavailable(RuntimeError):
    pass


class ProcessCancelledError(RuntimeError):
    """Raised when an external backend or render subprocess is cancelled."""


_ACTIVE_PROCESSES_LOCK = threading.Lock()
_ACTIVE_PROCESSES: Set[subprocess.Popen] = set()


def _terminate_process_group(proc: subprocess.Popen, grace_seconds: float = 1.5) -> None:
    """Terminate a child process and its entire process group, ensuring it exits before returning."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except ProcessLookupError:
        pass
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass
    deadline = time.monotonic() + grace_seconds
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    if proc.poll() is None:
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except ProcessLookupError:
            pass
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            pass


def terminate_active_backend_processes() -> int:
    """Immediately terminate all currently tracked backend subprocess groups."""
    with _ACTIVE_PROCESSES_LOCK:
        procs = list(_ACTIVE_PROCESSES)
    terminated = 0
    for proc in procs:
        if proc.poll() is None:
            _terminate_process_group(proc)
            terminated += 1
    return terminated


def run_cancellable(
    command: List[str],
    *,
    timeout: Optional[float] = 300,
    env: Optional[dict] = None,
    cancelled: Optional[Callable[[], bool]] = None,
    capture_output: bool = True,
    check: bool = True,
    poll_interval: float = 0.05,
) -> subprocess.CompletedProcess:
    """Run an external command in its own process group and terminate the group on cancel/timeout."""
    if cancelled is not None and cancelled():
        raise ProcessCancelledError(f"command cancelled before start: {' '.join(command)}")
    popen_kwargs: dict = {
        "env": env,
        "text": True,
        "start_new_session": (os.name == "posix"),
    }
    if capture_output:
        popen_kwargs["stdout"] = subprocess.PIPE
        popen_kwargs["stderr"] = subprocess.PIPE
    proc = subprocess.Popen(command, **popen_kwargs)
    with _ACTIVE_PROCESSES_LOCK:
        _ACTIVE_PROCESSES.add(proc)
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    def _drain(stream, bucket: list[str]) -> None:
        if stream is None:
            return
        try:
            bucket.append(stream.read())
        except Exception:
            pass

    readers: list[threading.Thread] = []
    if capture_output:
        for stream, bucket in ((proc.stdout, stdout_chunks), (proc.stderr, stderr_chunks)):
            thread = threading.Thread(target=_drain, args=(stream, bucket), daemon=True)
            thread.start()
            readers.append(thread)

    started = time.monotonic()
    try:
        while proc.poll() is None:
            if cancelled is not None and cancelled():
                _terminate_process_group(proc)
                raise ProcessCancelledError(f"command cancelled: {' '.join(command)}")
            if timeout is not None and (time.monotonic() - started) > timeout:
                _terminate_process_group(proc)
                raise subprocess.TimeoutExpired(command, timeout)
            time.sleep(poll_interval)
        returncode = proc.wait()
    finally:
        if proc.poll() is None:
            _terminate_process_group(proc)
        for thread in readers:
            thread.join(timeout=2.0)
        with _ACTIVE_PROCESSES_LOCK:
            _ACTIVE_PROCESSES.discard(proc)

    stdout = "".join(stdout_chunks)
    stderr = "".join(stderr_chunks)
    completed = subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr=stderr)
    if check and returncode != 0:
        raise RuntimeError(
            f"backend command failed ({returncode}): {' '.join(command)}\n{stderr.strip()}"
        )
    return completed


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
    command: List[str],
    timeout: int = 300,
    env: Optional[dict] = None,
    cancelled: Optional[Callable[[], bool]] = None,
) -> subprocess.CompletedProcess:
    return run_cancellable(command, timeout=timeout, env=env, cancelled=cancelled, capture_output=True, check=True)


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


def probe_insv_studio(
    source_path: Path,
    raw_meta: bool = False,
    cancelled: Optional[Callable[[], bool]] = None,
) -> dict:
    source_path = source_path.resolve()
    executable = insv_studio_executable()
    command = [str(executable), "inspect"]
    if raw_meta:
        command.append("--raw-meta")
    command.append(str(source_path))
    result = (
        _run(command, timeout=180, cancelled=cancelled)
        if cancelled is not None
        else _run(command, timeout=180)
    )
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
    cancelled: Optional[Callable[[], bool]] = None,
) -> dict:
    executable = insv_studio_executable()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    stitch_cmd = [
        str(executable),
        "stitch",
        str(source_path.resolve()),
        "--time",
        f"{time_seconds:.9f}",
        "--width",
        str(width),
        "--out",
        str(output_path),
    ]
    result = (
        _run(stitch_cmd, timeout=300, env=_ffmpeg_environment(), cancelled=cancelled)
        if cancelled is not None
        else _run(stitch_cmd, timeout=300, env=_ffmpeg_environment())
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
    cancelled: Optional[Callable[[], bool]] = None,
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
        cancelled=cancelled,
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


def probe_openosv(
    source_path: Path,
    cancelled: Optional[Callable[[], bool]] = None,
) -> dict:
    source_path = source_path.resolve()
    executable = osvtool_executable()
    probe_cmd = [str(executable), "probe", str(source_path), "--json", "-"]
    result = (
        _run(probe_cmd, timeout=180, env=_openosv_environment(), cancelled=cancelled)
        if cancelled is not None
        else _run(probe_cmd, timeout=180, env=_openosv_environment())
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


def extract_openosv_imu(
    source_path: Path,
    output_path: Path,
    cancelled: Optional[Callable[[], bool]] = None,
) -> dict:
    executable = osvtool_executable()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    imu_cmd = [str(executable), "extract", str(source_path.resolve()), "--imu", str(output_path), "--dense"]
    result = (
        _run(imu_cmd, timeout=300, env=_openosv_environment(), cancelled=cancelled)
        if cancelled is not None
        else _run(imu_cmd, timeout=300, env=_openosv_environment())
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
    cancelled: Optional[Callable[[], bool]] = None,
) -> dict:
    if frame_count <= 0:
        raise ValueError("frame count must be positive")
    executable = osvtool_executable()
    output_directory.mkdir(parents=True, exist_ok=True)
    output_pattern = output_directory / "%05d.png"
    expected = [output_directory / f"{index:05d}.png" for index in range(frame_count)]
    chunk_size = max(1, int(os.environ.get("VIDOVO_OSV_FRAME_CHUNK", "120")))
    chunk_timeout = max(30, int(os.environ.get("VIDOVO_OSV_CHUNK_TIMEOUT", "600")))
    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    for chunk_start in range(0, frame_count, chunk_size):
        chunk_end = min(frame_count, chunk_start + chunk_size) - 1
        chunk_expected = expected[chunk_start:chunk_end + 1]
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
            f"{chunk_start}-{chunk_end}",
        ]
        last_error: Exception | None = None
        for _attempt in range(2):
            for path in chunk_expected:
                path.unlink(missing_ok=True)
            try:
                result = (
                    _run(command, timeout=chunk_timeout, env=_openosv_environment(), cancelled=cancelled)
                    if cancelled is not None
                    else _run(command, timeout=chunk_timeout, env=_openosv_environment())
                )
            except subprocess.TimeoutExpired as error:
                last_error = error
                continue
            stdout_parts.append(result.stdout or "")
            stderr_parts.append(result.stderr or "")
            missing = [path.name for path in chunk_expected if not path.is_file()]
            if not missing:
                break
            last_error = RuntimeError(
                "osvtool missing expected frames: " + ", ".join(missing[:10])
            )
        else:
            raise RuntimeError(
                f"osvtool stalled or failed on frames {chunk_start}-{chunk_end}: {last_error}"
            )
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
        "stdout": "".join(stdout_parts),
        "stderr": "".join(stderr_parts),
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
