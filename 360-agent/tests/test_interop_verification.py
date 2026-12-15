"""Unit tests for VID-03 cross-platform NLE host detection, receipt audit, and roundtrip matrix."""

from __future__ import annotations

import json
from pathlib import Path

from agent360.interop_verification import (
    CANONICAL_HOSTS,
    HOST_VERIFICATION_SCHEMA,
    build_host_verification_report,
    detect_installed_nle_hosts,
    run_format_roundtrip_matrix,
    verify_host_receipts,
)


def test_detect_installed_nle_hosts_structure_cross_platform():
    home_str = str(Path.home())
    for plat in ("darwin", "win32", "linux"):
        info = detect_installed_nle_hosts(platform_name=plat)
        assert info["platform"] == plat
        assert set(info["hosts"].keys()) == set(CANONICAL_HOSTS)
        for host_data in info["hosts"].values():
            assert host_data["status"] in ("INSTALLED", "NOT_INSTALLED")
            assert isinstance(host_data["installed"], bool)
            for p in host_data["detected_paths"]:
                assert home_str not in p
        assert "ffmpeg" in info["media_tools"]
        assert "hardware_encoders" in info["media_tools"]


def test_verify_host_receipts_honest_states(tmp_path: Path):
    interop_dir = tmp_path / "interop-host-runs"
    interop_dir.mkdir(parents=True)

    # Full PASS receipt for capcut
    (interop_dir / "capcut_host_evidence.json").write_text(
        json.dumps([
            {"application": "capcut", "version": "9.9.0", "platform": "darwin", "operation": op, "status": "PASS"}
            for op in ("import", "open", "save", "reopen", "export", "visual", "audio")
        ]),
        encoding="utf-8",
    )
    # Partial receipt for insta360
    (interop_dir / "insta360_host_evidence.json").write_text(
        json.dumps([
            {"application": "insta360", "version": "6.0.8", "platform": "darwin", "operation": "import", "status": "PASS"},
            {"application": "insta360", "version": "6.0.8", "platform": "darwin", "operation": "open", "status": "UNCHECKED"},
        ]),
        encoding="utf-8",
    )
    # Long footage benchmark
    bench_dir = interop_dir / "long_11min_57k_e1"
    bench_dir.mkdir()
    (bench_dir / "benchmark_summary.json").write_text(
        json.dumps({
            "source_duration_s": 667.3,
            "source_size_mb": 2576.3,
            "visual_parity": {"status": "PASS"},
            "audio_parity": {"status": "PASS"},
        }),
        encoding="utf-8",
    )

    installed = {
        "hosts": {
            "capcut": {"installed": True, "version": "9.9.0"},
            "jianying": {"installed": True, "version": "11.9.3"},
            "premiere": {"installed": False, "version": None},
            "resolve": {"installed": False, "version": None},
            "final_cut": {"installed": False, "version": None},
            "insta360": {"installed": True, "version": "6.0.8"},
        }
    }
    report = verify_host_receipts(tmp_path, installed_hosts=installed)
    assert report["hosts"]["capcut"]["status"] == "PASS"
    assert report["hosts"]["insta360"]["status"] == "PASS_WITH_GAP"
    assert report["hosts"]["jianying"]["status"] == "UNCHECKED"
    assert report["hosts"]["premiere"]["status"] == "BLOCKED"
    assert report["hosts"]["resolve"]["status"] == "BLOCKED"
    assert report["hosts"]["final_cut"]["status"] == "BLOCKED"
    assert len(report["long_footage_benchmarks"]) == 1
    assert report["verdict"] == "UNPROVEN"


def test_run_format_roundtrip_matrix_real_uep_interchange(tmp_path: Path):
    matrix = run_format_roundtrip_matrix(tmp_path, run_ffmpeg_av_sync=True)
    by_target = {row["target"]: row for row in matrix["targets"]}

    for expected_pass in ("otio", "fcp7-xml", "final-cut", "capcut", "jianying", "premiere", "resolve"):
        assert by_target[expected_pass]["status"] == "PASS"
        assert by_target[expected_pass]["structural_status"] == "PASS"
        assert by_target[expected_pass]["host_status"] == "UNCHECKED"

    # AAF write is honestly reported as BLOCKED (not silently passed or crashed)
    assert by_target["aaf"]["status"] == "BLOCKED"
    assert matrix["summary"]["failed"] == 0
    assert matrix["ffmpeg_av_sync"]["status"] in ("PASS", "UNCHECKED")


def test_build_host_verification_report_schema_and_no_private_paths(tmp_path: Path):
    report = build_host_verification_report(
        tmp_path,
        work_dir=tmp_path / "rt",
        run_roundtrip=True,
        run_ffmpeg_av_sync=False,
    )
    assert report["schema"] == HOST_VERIFICATION_SCHEMA
    serialized = json.dumps(report)
    assert str(Path.home()) not in serialized
    assert report["format_roundtrip_matrix"]["summary"]["passed"] == 7
    assert report["verdict"] == "UNPROVEN"
