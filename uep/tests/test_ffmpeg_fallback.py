from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest import mock

import pytest

from uep import ffmpeg_locator


def test_env_override_takes_priority(tmp_path: Path) -> None:
    fake = tmp_path / "custom-ffmpeg"
    fake.write_text("#!/bin/sh\necho fake\n", encoding="utf-8")
    fake.chmod(0o755)
    with mock.patch.dict(os.environ, {"VIDOVO_FFMPEG_BIN": str(fake)}):
        info = ffmpeg_locator.resolve_ffmpeg()
    assert info["source"] == "env:VIDOVO_FFMPEG_BIN"
    assert info["executable"] == str(fake.resolve())


def test_invalid_env_override_raises(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"
    with mock.patch.dict(os.environ, {"VIDOVO_FFMPEG_BIN": str(missing)}):
        with pytest.raises(FileNotFoundError, match="VIDOVO_FFMPEG_BIN"):
            ffmpeg_locator.resolve_ffmpeg()


def test_system_path_used_when_available(tmp_path: Path) -> None:
    fake = tmp_path / "ffmpeg"
    fake.write_text("#!/bin/sh\necho sys\n", encoding="utf-8")
    fake.chmod(0o755)
    with mock.patch.dict(os.environ, {"VIDOVO_FFMPEG_BIN": ""}):
        with mock.patch("shutil.which", return_value=str(fake)):
            info = ffmpeg_locator.resolve_ffmpeg()
    assert info["source"] == "system_path"
    assert info["executable"] == str(fake.resolve())


def test_falls_back_to_bundled_imageio_ffmpeg(tmp_path: Path) -> None:
    fake = tmp_path / "bundled-ffmpeg"
    fake.write_text("#!/bin/sh\necho bundled\n", encoding="utf-8")
    fake.chmod(0o755)
    fake_mod = mock.MagicMock()
    fake_mod.get_ffmpeg_exe.return_value = str(fake)
    with mock.patch.dict(os.environ, {"VIDOVO_FFMPEG_BIN": ""}):
        with mock.patch("shutil.which", return_value=None):
            with mock.patch.dict(sys.modules, {"imageio_ffmpeg": fake_mod}):
                info = ffmpeg_locator.resolve_ffmpeg()
    assert info["source"] == "bundled:imageio_ffmpeg"
    assert info["executable"] == str(fake.resolve())
