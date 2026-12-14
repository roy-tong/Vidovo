from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def test_external_gate_harness_is_honest_without_inputs(tmp_path):
    output = tmp_path / "external-gates.json"
    root = Path(__file__).resolve().parents[2]
    env = {
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": f"{root}/360-agent/src:{root}/uep/src",
    }
    result = subprocess.run(
        [sys.executable, "360-agent/scripts/v2_1_external_gates.py", "--output", str(output)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2, result.stderr
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["schema"] == "org.ovolab.vidovo.external-gates/1"
    assert report["status"] == "BLOCKED"
    assert "VIDOVO_REAL_10MIN" in report["blocked_gates"]
    assert "VIDOVO_REAL_GOLD_SET" in report["blocked_gates"]
    assert "VIDOVO_GPU_REPORT" in report["blocked_gates"]
    assert "VIDOVO_USER_TASK" in report["blocked_gates"]
    assert "VIDOVO_DISTRIBUTION_LICENSE" in report["blocked_gates"]
    assert "VIDOVO_MOBILE_AMD" in report["blocked_gates"]
    assert report["format_matrix"]["schema"] == "org.ovolab.vidovo.format-matrix/1"
