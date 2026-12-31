"""License and third-party distribution boundary guards."""
from __future__ import annotations

from pathlib import Path

from agent360.diagnostics import doctor_report

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_license_file_and_pyproject_metadata_are_mit():
    license_text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in license_text
    for rel in ("uep/pyproject.toml", "360-agent/pyproject.toml"):
        pyproject = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert 'license = { text = "MIT" }' in pyproject, rel


def test_ffmpeg_build_script_enforces_lgpl_gpg_and_rejects_gpl_flags():
    script = (REPO_ROOT / "tools" / "ffmpeg" / "build-macos-lgpl.sh").read_text(encoding="utf-8")
    assert "--disable-gpl" in script
    assert "gpg" in script and "VALIDSIG" in script
    assert "--enable-gpl" in script and "--enable-nonfree" in script
    assert "forbidden GPL/nonfree configure flag" in script


def test_doctor_licensing_block_matches_third_party_boundaries(tmp_path):
    report = doctor_report(tmp_path)
    licensing = report["licensing"]
    assert licensing["code_license"] == "MIT"
    assert licensing["bundled_third_party_binaries"] is False
    assert licensing["osv_backend"]["license"] == "Apache-2.0"
    assert licensing["insv_backend"]["license"] == "GPL-3.0-or-later"
    assert "GPL-3.0" not in licensing["code_license"]
    assert "disable-gpl" in licensing["ffmpeg_policy"]["repo_build_script"]
