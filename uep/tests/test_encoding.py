import json
import sys
from pathlib import Path

import pytest

from uep.encoding import default_video_codec, video_encoder_arguments
from uep.project import RenderRecipe


def test_default_video_codec_uses_videotoolbox_on_macos(monkeypatch):
    monkeypatch.delenv("VIDOVO_VIDEO_CODEC", raising=False)

    assert default_video_codec(platform_name="darwin") == "h264_videotoolbox"


def test_default_video_codec_preserves_libx264_on_other_platforms(monkeypatch):
    monkeypatch.delenv("VIDOVO_VIDEO_CODEC", raising=False)

    assert default_video_codec(platform_name="linux") == "libx264"


def test_video_codec_override_takes_precedence(monkeypatch):
    monkeypatch.setenv("VIDOVO_VIDEO_CODEC", "libx264")

    assert default_video_codec(platform_name="darwin") == "libx264"


def test_video_codec_override_rejects_unsupported_codec(monkeypatch):
    monkeypatch.setenv("VIDOVO_VIDEO_CODEC", "unknown")

    with pytest.raises(ValueError, match="VIDOVO_VIDEO_CODEC"):
        default_video_codec(platform_name="darwin")


def test_libx264_arguments_preserve_existing_quality_behavior():
    assert video_encoder_arguments("libx264") == [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
    ]


def test_libx264_arguments_allow_synthetic_fast_preset():
    assert video_encoder_arguments("libx264", preset="veryfast") == [
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
    ]


def test_videotoolbox_arguments_use_hardware_encoder_and_bitrate():
    assert video_encoder_arguments("h264_videotoolbox") == [
        "-c:v",
        "h264_videotoolbox",
        "-b:v",
        "8M",
    ]


def _recipe(codec=None):
    values = dict(
        recipe_id="recipe_encoding",
        asset_id="asset_encoding",
        asset_sha256="a" * 64,
        camera_id="camera_encoding",
        virtual_camera_sha256="b" * 64,
        source_range_ns=(0, 1_000_000_000),
        output_width=64,
        output_height=64,
        frame_rate_num=1,
        frame_rate_den=1,
        backend="cpu-reference",
        backend_version="0.1.0",
    )
    if codec is not None:
        values["codec"] = codec
    return RenderRecipe(**values)


@pytest.mark.parametrize(
    ("platform_name", "override"),
    [
        ("darwin", None),
        ("linux", None),
        ("darwin", "libx264"),
        ("darwin", "h264_videotoolbox"),
        ("linux", "h264_videotoolbox"),
    ],
)
def test_missing_codec_deserialization_is_legacy_stable(monkeypatch, platform_name, override):
    monkeypatch.setattr(sys, "platform", platform_name)
    if override is None:
        monkeypatch.delenv("VIDOVO_VIDEO_CODEC", raising=False)
    else:
        monkeypatch.setenv("VIDOVO_VIDEO_CODEC", override)
    payload = {
        "schema": "uep.render-recipe/1",
        "recipe_id": "recipe_legacy_001",
        "asset_id": "asset_legacy_001",
        "asset_sha256": "a" * 64,
        "camera_id": "vcam_legacy_001",
        "virtual_camera_sha256": "b" * 64,
        "source_range_ns": [0, 1_000_000_000],
        "output_width": 1920,
        "output_height": 1080,
        "frame_rate_num": 25,
        "frame_rate_den": 1,
        "backend": "cpu-stream-reference",
        "backend_version": "0.1.0",
    }

    recipe = RenderRecipe.model_validate_json(json.dumps(payload))

    assert recipe.codec == "libx264"
    assert recipe.content_sha256() == "5cb3cd63925d7b6ac27ace039f8e7c9f150443dc25993dffb39f9d33a2b79a2c"


def test_render_recipe_cache_identity_covers_codec():
    assert _recipe("libx264").content_sha256() != _recipe("h264_videotoolbox").content_sha256()


def test_ffmpeg_build_pins_the_official_signing_fingerprint():
    script = (Path(__file__).parents[2] / "tools" / "ffmpeg" / "build-macos-lgpl.sh").read_text()

    assert 'FFMPEG_SIGNING_FINGERPRINT="FCF986EA15E6E293A5644F10B4322F04D67658D8"' in script
    assert "--status-fd" in script
    assert "VALIDSIG" in script
