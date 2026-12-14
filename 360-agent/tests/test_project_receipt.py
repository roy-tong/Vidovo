from __future__ import annotations

import json

from typer.testing import CliRunner

from agent360.cli import app


def test_project_receipt_reads_mapping_and_gates(tmp_path):
    receipt_path = tmp_path / "translation.json"
    receipt_path.write_text(
        json.dumps(
            {
                "schema": "uep.translation-receipt/1",
                "receipt_id": "receipt_demo",
                "mapping": {"clips": {"total": 2, "exact": 1, "approximated": 1}},
                "host_validation": "UNCHECKED",
                "overall": "PARTIAL",
            }
        ),
        encoding="utf-8",
    )
    result = CliRunner().invoke(app, ["project", "receipt", str(receipt_path)])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["receipt_id"] == "receipt_demo"
    assert payload["mapping"]["clips"]["approximated"] == 1
    assert payload["host_validation"] == "UNCHECKED"


def test_project_receipt_summary_compacts_mapping_and_gates(tmp_path):
    receipt_path = tmp_path / "translation.json"
    receipt_path.write_text(
        json.dumps(
            {
                "schema": "uep.translation-receipt/1",
                "receipt_id": "receipt_demo",
                "mapping": {"clips": {"total": 2, "exact": 1, "approximated": 1}},
                "media_relink": "PASS",
                "structural_validation": "PASS",
                "semantic_validation": "UNCHECKED",
                "host_validation": "UNCHECKED",
                "visual_parity": "UNCHECKED",
                "audio_parity": "UNCHECKED",
                "overall": "PARTIAL",
            }
        ),
        encoding="utf-8",
    )
    result = CliRunner().invoke(app, ["project", "receipt", str(receipt_path), "--summary"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["schema"] == "org.ovolab.vidovo.translation-receipt-summary/1"
    assert payload["overall"] == "PARTIAL"
    assert payload["gates"]["host_validation"] == "UNCHECKED"
    assert payload["mapping"][0]["kind"] == "clips"
    assert payload["mapping"][0]["approximated"] == 1
