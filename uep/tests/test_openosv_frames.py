import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from uep import backends, raw_workflow
from uep.ingest import SourceAsset
from uep.project import sha256_file


def test_openosv_frame_command_has_no_mp4_codec_arguments(tmp_path, monkeypatch):
    commands = []

    def fake_run(command, timeout, env):
        commands.append(command)
        output_pattern = Path(command[command.index("--out") + 1])
        output_pattern.parent.joinpath("00000.png").write_bytes(b"first")
        output_pattern.parent.joinpath("00001.png").write_bytes(b"second")
        return subprocess.CompletedProcess(command, 0, stdout="rendered", stderr="")

    monkeypatch.setattr(backends, "osvtool_executable", lambda: tmp_path / "osvtool")
    monkeypatch.setattr(backends, "_run", fake_run)
    monkeypatch.setattr(backends, "_openosv_environment", lambda: {"PATH": "test"})

    report = backends.render_openosv_sphere_frames(
        tmp_path / "source.OSV", tmp_path / "frames", "1440x720", 2, "auto"
    )

    command = commands[0]
    assert command[command.index("--mode") + 1] == "equirect"
    assert command[command.index("--range") + 1] == "0-1"
    assert command[command.index("--out") + 1] == str(tmp_path / "frames" / "%05d.png")
    assert "--codec" not in command
    assert "--ffmpeg" not in command
    assert "-crf" not in command
    assert report["frame_count"] == 2
    assert report["frames"] == [
        str(tmp_path / "frames" / "00000.png"),
        str(tmp_path / "frames" / "00001.png"),
    ]


def test_openosv_frame_render_rejects_missing_expected_frame(tmp_path, monkeypatch):
    def fake_run(command, timeout, env):
        output_pattern = Path(command[command.index("--out") + 1])
        output_pattern.parent.joinpath("00000.png").write_bytes(b"first")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(backends, "osvtool_executable", lambda: tmp_path / "osvtool")
    monkeypatch.setattr(backends, "_run", fake_run)
    monkeypatch.setattr(backends, "_openosv_environment", lambda: {"PATH": "test"})

    with pytest.raises(RuntimeError, match="missing expected frames.*00001.png"):
        backends.render_openosv_sphere_frames(
            tmp_path / "source.OSV", tmp_path / "frames", "1440x720", 2, "auto"
        )


def test_openosv_raw_encode_uses_controlled_codec_and_cleans_frames(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDOVO_VIDEO_CODEC", "h264_videotoolbox")
    temporary_directories = []
    commands = []

    def fake_render(source, output_directory, output_size, frame_count, device):
        temporary_directories.append(Path(output_directory))
        for index in range(frame_count):
            Path(output_directory).joinpath(f"{index:05d}.png").write_bytes(b"frame")
        return {"frame_count": frame_count}

    def fake_run(command, check, capture_output, text):
        commands.append(command)
        Path(command[-1]).write_bytes(b"mp4")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(raw_workflow, "render_openosv_sphere_frames", fake_render)
    monkeypatch.setattr(raw_workflow.subprocess, "run", fake_run)
    monkeypatch.setattr(raw_workflow, "_assert_encoded_frame_count", lambda *args: None)
    monkeypatch.setattr(raw_workflow.imageio_ffmpeg, "get_ffmpeg_exe", lambda: "/controlled/ffmpeg")

    output = tmp_path / "sphere.mp4"
    raw_workflow._render_openosv_sphere(tmp_path / "source.OSV", output, 2, 25)

    command = commands[0]
    assert command[0] == "/controlled/ffmpeg"
    assert command[command.index("-i") + 1].endswith("%05d.png")
    assert command[command.index("-frames:v") + 1] == "2"
    assert command[command.index("-c:v") + 1] == "h264_videotoolbox"
    assert command[command.index("-b:v") + 1] == "8M"
    assert "-crf" not in command
    assert command[command.index("-map") + 1] == "0:v:0"
    assert "1:a:0?" in command
    assert not temporary_directories[0].exists()


def test_openosv_raw_encode_cleans_frames_when_ffmpeg_fails(tmp_path, monkeypatch):
    temporary_directories = []

    def fake_render(source, output_directory, output_size, frame_count, device):
        temporary_directories.append(Path(output_directory))
        Path(output_directory).joinpath("00000.png").write_bytes(b"frame")
        return {"frame_count": frame_count}

    def fail_run(command, check, capture_output, text):
        raise subprocess.CalledProcessError(1, command, stderr="encode failed")

    monkeypatch.setattr(raw_workflow, "render_openosv_sphere_frames", fake_render)
    monkeypatch.setattr(raw_workflow.subprocess, "run", fail_run)
    monkeypatch.setattr(raw_workflow.imageio_ffmpeg, "get_ffmpeg_exe", lambda: "/controlled/ffmpeg")

    with pytest.raises(subprocess.CalledProcessError):
        raw_workflow._render_openosv_sphere(tmp_path / "source.OSV", tmp_path / "sphere.mp4", 1, 25)

    assert not temporary_directories[0].exists()


def test_openosv_sphere_encode_bounds_video_and_audio_duration(tmp_path, monkeypatch):
    from uep import raw_workflow

    source = tmp_path / "source.osv"
    source.write_bytes(b"raw")
    output = tmp_path / "sphere.mp4"
    commands = []

    def fake_frames(source_path, output_directory, output_size, frame_count, device):
        for index in range(frame_count):
            (output_directory / f"{index:05d}.png").write_bytes(b"png")
        return {"frame_count": frame_count}

    monkeypatch.setattr(raw_workflow, "render_openosv_sphere_frames", fake_frames)
    monkeypatch.setattr(
        raw_workflow.subprocess,
        "run",
        lambda command, **kwargs: commands.append(command),
    )
    monkeypatch.setattr(raw_workflow, "_assert_encoded_frame_count", lambda *args: None)

    raw_workflow._render_openosv_sphere(source, output, 50, 25, "h264_videotoolbox")

    command = commands[0]
    assert command[command.index("-frames:v") + 1] == "50"
    assert command[command.index("-t") + 1] == "2.000000000"
    assert command[command.index("-c:v") + 1] == "h264_videotoolbox"


def test_raw_sphere_cache_uses_complete_identity_and_regenerates_on_changes(tmp_path, monkeypatch):
    source = tmp_path / "source.OSV"
    source.write_bytes(b"raw-source")
    asset = SourceAsset(
        asset_id="asset_raw_001",
        brand="dji",
        source_format="osv",
        source_uris=[source.as_uri()],
        size_bytes=source.stat().st_size,
    )
    output_directory = tmp_path / "output"
    output_directory.mkdir()
    sphere = output_directory / "sphere-1440.mp4"
    sphere.write_bytes(b"old-sphere")
    sphere.with_suffix(sphere.suffix + ".json").write_text(json.dumps({
        "source_sha256": sha256_file(source),
        "backend": "openosv",
    }))
    encode_calls = []
    ffmpeg = {
        "ffmpeg_executable": "/controlled/ffmpeg",
        "ffmpeg_version": "ffmpeg version controlled-1",
        "ffmpeg_sha256": "a" * 64,
    }

    def fake_encode(source, output, frame_count, frame_rate, codec=None):
        encode_calls.append((frame_count, codec, dict(ffmpeg)))
        output.write_bytes(f"sphere-{len(encode_calls)}".encode())

    class FakeSensor:
        status = "UNAVAILABLE"
        clock_alignment = SimpleNamespace(status="UNAVAILABLE")

        def read_range(self, start_ns, end_ns):
            return []

    class FakeStream:
        duration_ns = 80_000_000
        frame_rate = 25

        def __init__(self, source, sensor_stream=None):
            self.source_path = source

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    def fake_render(stream, camera, recipe, output):
        output.write_bytes(b"dynamic-output")
        return SimpleNamespace(output_path=output, frame_count=2, cached=False)

    monkeypatch.setattr(raw_workflow, "probe_openosv", lambda source: {
        "backend_version": "0.6.5",
        "backend_sha256": "b" * 64,
        "report": {"frameCount": 3, "fps": 25},
    })
    monkeypatch.setattr(raw_workflow, "_render_openosv_sphere", fake_encode)
    monkeypatch.setattr(raw_workflow, "extract_openosv_imu", lambda source, output: output.write_text("imu"))
    monkeypatch.setattr(raw_workflow.OpenOSVSensorStream, "from_csv", lambda path: FakeSensor())
    monkeypatch.setattr(raw_workflow, "EquirectangularSphericalStream", FakeStream)
    monkeypatch.setattr(raw_workflow, "render_stream_shot", fake_render)
    monkeypatch.setattr(raw_workflow, "validate_stream_render", lambda *args: {
        "gate": "visual_parity",
        "status": "PASS",
        "mean_absolute_error": 0,
        "threshold": 20,
    })
    monkeypatch.setattr(raw_workflow, "ffmpeg_identity", lambda: dict(ffmpeg), raising=False)
    monkeypatch.setenv("VIDOVO_VIDEO_CODEC", "h264_videotoolbox")

    raw_workflow.process_raw_asset(asset, output_directory, frame_count=2)
    raw_workflow.process_raw_asset(asset, output_directory, frame_count=2)
    raw_workflow.process_raw_asset(asset, output_directory, frame_count=3)
    monkeypatch.setenv("VIDOVO_VIDEO_CODEC", "libx264")
    raw_workflow.process_raw_asset(asset, output_directory, frame_count=3)
    ffmpeg["ffmpeg_sha256"] = "c" * 64
    raw_workflow.process_raw_asset(asset, output_directory, frame_count=3)

    assert [call[0] for call in encode_calls] == [2, 3, 3, 3]
    assert [call[1] for call in encode_calls] == [
        "h264_videotoolbox",
        "h264_videotoolbox",
        "libx264",
        "libx264",
    ]
    descriptor = json.loads(sphere.with_suffix(sphere.suffix + ".json").read_text())["descriptor"]
    assert descriptor["source_sha256"] == sha256_file(source)
    assert descriptor["frame_count"] == 3
    assert descriptor["frame_rate"] == 25
    assert descriptor["output_geometry"] == {"width": 1440, "height": 720, "pixel_format": "yuv420p"}
    assert descriptor["operation"] == "raw_to_equirectangular_sphere"
    assert descriptor["codec"] == "libx264"
    assert descriptor["codec_arguments"][:2] == ["-c:v", "libx264"]
    assert descriptor["backend_version"] == "0.6.5"
    assert descriptor["ffmpeg_executable"] == "/controlled/ffmpeg"
    assert descriptor["ffmpeg_version"] == "ffmpeg version controlled-1"
    assert descriptor["ffmpeg_sha256"] == "c" * 64
