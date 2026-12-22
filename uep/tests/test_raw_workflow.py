import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from uep.ingest import SourceAsset
from uep.project import sha256_file
from uep.raw_workflow import (
    _render_insv_sphere,
    _source_sidecar_matches,
    _write_sphere_sidecar,
    process_raw_asset,
)


def _descriptor(frame_count=50):
    return {
        "source_sha256": "a" * 64,
        "frame_count": frame_count,
        "requested_frame_count": None,
        "full_source_coverage": True,
        "frame_rate": 25,
        "output_geometry": {"width": 1440, "height": 720, "pixel_format": "yuv420p"},
        "operation": "raw_to_equirectangular_sphere",
        "codec": "libx264",
        "codec_arguments": ["-c:v", "libx264", "-preset", "medium", "-crf", "18"],
        "backend_version": "0.6.5",
        "backend_sha256": "b" * 64,
        "ffmpeg_executable": "/ffmpeg",
        "ffmpeg_version": "ffmpeg version test",
        "ffmpeg_sha256": "c" * 64,
    }


def test_sphere_sidecar_roundtrips_complete_cache_identity(tmp_path):
    sphere = tmp_path / "sphere.mp4"
    sphere.write_bytes(b"sphere")
    descriptor = _descriptor()

    written = _write_sphere_sidecar(sphere, descriptor, "openosv")

    sidecar_path = sphere.with_suffix(sphere.suffix + ".json")
    stored = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert stored == {
        "source_sha256": "a" * 64,
        "backend": "openosv",
        "descriptor": written,
    }
    assert written["sphere_sha256"] == sha256_file(sphere)
    assert _source_sidecar_matches(sphere, descriptor)


@pytest.mark.parametrize(
    "field",
    [
        "source_sha256",
        "frame_count",
        "frame_rate",
        "output_geometry",
        "codec",
        "backend_version",
        "ffmpeg_sha256",
        "sphere_sha256",
    ],
)
def test_sphere_sidecar_rejects_missing_or_changed_identity(tmp_path, field):
    sphere = tmp_path / "sphere.mp4"
    sphere.write_bytes(b"sphere")
    descriptor = _descriptor()
    descriptor["sphere_sha256"] = sha256_file(sphere)
    sidecar_path = sphere.with_suffix(sphere.suffix + ".json")

    incomplete = json.loads(json.dumps(descriptor))
    del incomplete[field]
    sidecar_path.write_text(
        json.dumps({"source_sha256": "a" * 64, "backend": "openosv", "descriptor": incomplete}),
        encoding="utf-8",
    )
    assert not _source_sidecar_matches(sphere, descriptor)

    changed = json.loads(json.dumps(descriptor))
    changed[field] = "changed" if field != "frame_count" else 49
    sidecar_path.write_text(
        json.dumps({"source_sha256": "a" * 64, "backend": "openosv", "descriptor": changed}),
        encoding="utf-8",
    )
    assert not _source_sidecar_matches(sphere, descriptor)


class _FakeSensors:
    status = "PASS"
    clock_alignment = SimpleNamespace(status="ALIGNED")

    def read_range(self, start_ns, end_ns):
        return [{"media_time_ns": start_ns}]


def _raw_asset(source, brand):
    return SourceAsset(
        asset_id="asset_001",
        brand=brand,
        source_format="osv" if brand == "dji" else "insv",
        source_uris=[source.as_uri()],
        size_bytes=source.stat().st_size,
    )


def test_dji_complete_raw_uses_all_frames_and_skips_diagnostic(monkeypatch, tmp_path):
    source = tmp_path / "source.osv"
    source.write_bytes(b"raw")
    output = tmp_path / "output"
    observed = {}

    monkeypatch.setattr(
        "uep.raw_workflow.probe_openosv",
        lambda path: {
            "backend_version": "0.6.5",
            "report": {
                "frameCount": 585,
                "fps": {"num": 25, "den": 1, "value": 25.0},
            },
        },
    )

    def fake_render(source, sphere, frame_count, frame_rate, codec=None):
        observed.update(
            frame_count=frame_count,
            frame_rate=frame_rate,
            codec=codec,
        )
        sphere.write_bytes(b"sphere")

    monkeypatch.setattr("uep.raw_workflow._render_openosv_sphere", fake_render)

    def fake_extract(source, imu_path):
        imu_path.write_text("imu", encoding="utf-8")

    monkeypatch.setattr("uep.raw_workflow.extract_openosv_imu", fake_extract)
    monkeypatch.setattr(
        "uep.raw_workflow.OpenOSVSensorStream.from_csv",
        lambda path: _FakeSensors(),
    )
    monkeypatch.setattr(
        "uep.raw_workflow.render_stream_shot",
        lambda *args, **kwargs: pytest.fail("diagnostic render must be skipped"),
    )

    receipt = process_raw_asset(
        _raw_asset(source, "dji"),
        output,
        frame_count=None,
        render_diagnostic=False,
    )

    assert observed["frame_count"] == 585
    assert observed["frame_rate"] == 25
    assert observed["codec"]
    assert receipt["sphere"] == str(output / "sphere-1440.mp4")
    assert receipt["dynamic_output"] is None
    assert receipt["quality"] is None
    assert receipt["status"] == "PASS"
    assert receipt["requested_frame_count"] is None
    assert receipt["rendered_frame_count"] == 585
    assert receipt["full_source_coverage"] is True
    assert receipt["sensor"]["samples"] == 1
    assert not (output / "uep-dynamic-1080p.mp4").exists()
    sidecar = json.loads((output / "sphere-1440.mp4.json").read_text(encoding="utf-8"))
    assert sidecar["descriptor"]["frame_count"] == 585
    assert sidecar["descriptor"]["codec"]
    assert sidecar["descriptor"]["ffmpeg_sha256"]


def test_failed_raw_render_preserves_existing_sphere(monkeypatch, tmp_path):
    source = tmp_path / "source.osv"
    source.write_bytes(b"raw")
    output = tmp_path / "output"
    output.mkdir()
    sphere = output / "sphere-1440.mp4"
    sphere.write_bytes(b"valid-old-sphere")
    monkeypatch.setattr(
        "uep.raw_workflow.probe_openosv",
        lambda path: {
            "backend_version": "0.6.5",
            "report": {"frameCount": 10, "fps": 25.0},
        },
    )

    def failed_render(source, output_path, frame_count, frame_rate, codec=None):
        output_path.write_bytes(b"partial")
        raise RuntimeError("render interrupted")

    monkeypatch.setattr("uep.raw_workflow._render_openosv_sphere", failed_render)
    monkeypatch.setattr(
        "uep.raw_workflow.extract_openosv_imu",
        lambda source, path: path.write_text("imu"),
    )
    monkeypatch.setattr(
        "uep.raw_workflow.OpenOSVSensorStream.from_csv",
        lambda path: _FakeSensors(),
    )

    with pytest.raises(RuntimeError, match="interrupted"):
        process_raw_asset(
            _raw_asset(source, "dji"),
            output,
            frame_count=10,
            render_diagnostic=False,
        )

    assert sphere.read_bytes() == b"valid-old-sphere"
    assert not (output / ".sphere-1440.tmp.mp4").exists()


def test_raw_directory_isolates_same_brand_assets(monkeypatch, tmp_path):
    from uep import raw_workflow

    source_a = tmp_path / "a.osv"
    source_b = tmp_path / "b.osv"
    source_a.write_bytes(b"a")
    source_b.write_bytes(b"b")
    assets = [_raw_asset(source_a, "dji"), _raw_asset(source_b, "dji")]
    assets[0].asset_id = "asset_a"
    assets[1].asset_id = "asset_b"
    monkeypatch.setattr(raw_workflow, "discover_media", lambda path: assets)
    observed = []

    def fake_process(asset, output_directory, frame_count=50):
        observed.append(output_directory)
        return {"brand": asset.brand, "status": "PASS"}

    monkeypatch.setattr(raw_workflow, "process_raw_asset", fake_process)

    raw_workflow.process_raw_directory(tmp_path, tmp_path / "output", frame_count=5)

    assert observed == [
        tmp_path / "output" / "asset_a",
        tmp_path / "output" / "asset_b",
    ]


def test_insv_probe_parsers_accept_real_x5_layout():
    from uep.raw_workflow import _insv_frame_count, _insv_frame_rate

    report = """Tracks
  #1 vide hvc1 3840x3840 611 samples 24.440s 25.000 /s
Timing (camera clock)
  frames 2033409..26513409 us (24.480s), 612 frames
"""

    assert _insv_frame_count(report) == 611
    assert _insv_frame_rate(report) == 25.0


def test_insv_complete_raw_parses_probe_frame_count(monkeypatch, tmp_path):
    source = tmp_path / "source.insv"
    source.write_bytes(b"raw")
    output = tmp_path / "output"
    observed = {}

    monkeypatch.setattr(
        "uep.raw_workflow.probe_insv_studio",
        lambda path: {
            "backend_version": "0.0.4",
            "report_text": (
                "Tracks\n"
                "  #1 vide hvc1 3840x3840 611 samples 24.440s 25.000 /s\n"
                "Timing\n"
                "  frames 2033409..26513409 us (24.480s), 612 frames\n"
            ),
        },
    )

    def fake_render(
        source,
        sphere,
        frame_count,
        frame_rate,
        source_sha256,
        backend_version,
        codec=None,
    ):
        observed.update(
            frame_count=frame_count,
            frame_rate=frame_rate,
            source_sha256=source_sha256,
            backend_version=backend_version,
            codec=codec,
        )
        sphere.write_bytes(b"sphere")

    monkeypatch.setattr("uep.raw_workflow._render_insv_sphere", fake_render)
    monkeypatch.setattr(
        "uep.raw_workflow.TelemetrySensorStream.from_file",
        lambda path: _FakeSensors(),
    )

    receipt = process_raw_asset(
        _raw_asset(source, "insta360"),
        output,
        frame_count=None,
        render_diagnostic=False,
    )

    assert observed["frame_count"] == 611
    assert observed["frame_rate"] == 25
    assert observed["source_sha256"] == sha256_file(source)
    assert observed["backend_version"] == "0.0.4"
    assert observed["codec"]
    assert receipt["dynamic_output"] is None
    assert receipt["rendered_frame_count"] == 611
    sidecar = json.loads((output / "sphere-1440.mp4.json").read_text(encoding="utf-8"))
    assert sidecar["descriptor"]["frame_count"] == 611
    assert sidecar["descriptor"]["frame_rate"] == 25.0
    assert sidecar["descriptor"]["sphere_sha256"] == sha256_file(output / "sphere-1440.mp4")


def test_insv_complete_raw_rejects_missing_probe_frame_count(monkeypatch, tmp_path):
    source = tmp_path / "source.insv"
    source.write_bytes(b"raw")

    monkeypatch.setattr(
        "uep.raw_workflow.probe_insv_studio",
        lambda path: {"backend_version": "0.0.4", "report_text": "Timing unavailable"},
    )
    monkeypatch.setattr(
        "uep.raw_workflow._render_insv_sphere",
        lambda *args: pytest.fail("must not silently render a 50-frame fallback"),
    )

    with pytest.raises(ValueError, match="frame count"):
        process_raw_asset(
            _raw_asset(source, "insta360"),
            tmp_path / "output",
            frame_count=None,
            render_diagnostic=False,
        )


def test_insv_frame_directories_are_isolated_cleaned_and_encoding_is_bounded(
    monkeypatch, tmp_path
):
    source_a = tmp_path / "a.insv"
    source_b = tmp_path / "b.insv"
    source_a.write_bytes(b"source-a")
    source_b.write_bytes(b"source-b")
    output = tmp_path / "output" / "sphere.mp4"
    rendered = []
    commands = []

    def fake_render_frame(source, frame_path, time_seconds, width):
        rendered.append((source, frame_path))
        frame_path.parent.mkdir(parents=True, exist_ok=True)
        frame_path.write_bytes(b"jpg")

    def fake_run(command, check):
        commands.append(command)

    monkeypatch.setattr("uep.raw_workflow.render_insv_sphere_frame", fake_render_frame)
    monkeypatch.setattr("uep.raw_workflow.subprocess.run", fake_run)
    monkeypatch.setattr("uep.raw_workflow._assert_encoded_frame_count", lambda output, count: None)

    _render_insv_sphere(
        source_a,
        output,
        4,
        25,
        source_sha256="a" * 64,
        backend_version="0.0.4",
    )
    frames_a = rendered[0][1].parent
    _render_insv_sphere(
        source_b,
        output,
        2,
        25,
        source_sha256="b" * 64,
        backend_version="0.0.4",
    )
    frames_b = rendered[4][1].parent
    _render_insv_sphere(
        source_a,
        output,
        4,
        25,
        source_sha256="a" * 64,
        backend_version="0.0.4",
    )
    frames_c = rendered[6][1].parent

    assert frames_a != frames_b
    assert frames_a != frames_c
    assert "a" * 64 in frames_a.name
    assert "b" * 64 in frames_b.name
    assert "insv-studio" in frames_a.name
    assert "0.0.4" in frames_a.name
    assert "-4-" in frames_a.name
    assert "-2-" in frames_b.name
    assert not frames_a.exists()
    assert not frames_b.exists()
    assert not frames_c.exists()
    assert not (frames_a / "9999.jpg").exists()
    assert len(commands) == 3
    for command, frame_count, frames in zip(commands, (4, 2, 4), (frames_a, frames_b, frames_c)):
        assert command[command.index("-frames:v") + 1] == str(frame_count)
        assert command[command.index("-t") + 1] == f"{frame_count / 25:.9f}"
        assert str(frames / "%04d.jpg") in command


def test_insv_missing_encoded_output_raises_and_keeps_frames(tmp_path, monkeypatch):
    source = tmp_path / "missing.insv"
    source.write_bytes(b"source")
    output = tmp_path / "output" / "sphere.mp4"
    rendered = []

    def fake_render_frame(source_path, frame_path, time_seconds, width):
        rendered.append(frame_path)
        frame_path.parent.mkdir(parents=True, exist_ok=True)
        frame_path.write_bytes(b"jpg")

    monkeypatch.setattr("uep.raw_workflow.render_insv_sphere_frame", fake_render_frame)
    monkeypatch.setattr("uep.raw_workflow.subprocess.run", lambda command, check: None)

    with pytest.raises(RuntimeError, match="encoded video output is missing"):
        _render_insv_sphere(
            source,
            output,
            1,
            25,
            source_sha256="c" * 64,
            backend_version="0.0.4",
        )

    assert rendered
    assert rendered[0].parent.is_dir()
    assert (rendered[0].parent / "0000.jpg").is_file()


def test_dji_raw_uses_matching_companion_proxy_without_stitching(monkeypatch, tmp_path):
    from uep.synthetic import create_synthetic_video

    source = tmp_path / "source.osv"
    source.write_bytes(b"raw")
    proxy = tmp_path / "source.lrf.mp4"
    create_synthetic_video(proxy, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    asset = _raw_asset(source, "dji").model_copy(
        update={"companion_uris": {"proxy": proxy.as_uri()}}
    )

    monkeypatch.setattr(
        "uep.raw_workflow.probe_openosv",
        lambda path: {
            "backend_version": "0.6.5",
            "report": {"frameCount": 25, "fps": {"num": 25, "den": 1, "value": 25.0}},
        },
    )
    monkeypatch.setattr(
        "uep.raw_workflow._render_openosv_sphere",
        lambda *args, **kwargs: pytest.fail("raw stitch must be skipped when a companion proxy matches"),
    )
    monkeypatch.setattr(
        "uep.raw_workflow.extract_openosv_imu",
        lambda source, path: path.write_text("imu"),
    )
    monkeypatch.setattr(
        "uep.raw_workflow.OpenOSVSensorStream.from_csv",
        lambda path: _FakeSensors(),
    )

    receipt = process_raw_asset(asset, tmp_path / "output", frame_count=None, render_diagnostic=False)

    assert receipt["analysis_source"] == "companion_proxy"
    assert Path(receipt["sphere"]) == proxy
    assert not (tmp_path / "output" / "sphere-1440.mp4").exists()
