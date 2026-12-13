from __future__ import annotations

import json

from typer.testing import CliRunner

from agent360.cli import app


def test_highlight_metrics_reports_layers_separately(tmp_path):
    document_path = tmp_path / "document.json"
    references_path = tmp_path / "references.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(document_path)]).exit_code == 0
    document = json.loads(document_path.read_text(encoding="utf-8"))
    references = []
    for event in document["events"]:
        peak = next(phase for phase in event["phases"] if phase["phase"] == "peak")
        references.append(
            {
                "event_id": event["event_id"],
                "source_range_ns": event["source_range_ns"],
                "peak_range_ns": [peak["start_ns"], peak["end_ns"]],
                "categories": event["categories"],
                "acceptable_view_angles": ["front_side"],
                "acceptable_moves": ["follow_tracking"],
                "minimum_duration_ns": 1,
            }
        )
    references_path.write_text(
        json.dumps({"events": references}),
        encoding="utf-8",
    )
    result = CliRunner().invoke(
        app,
        ["highlight", "metrics", str(document_path), str(references_path)],
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["status"] == "UNCHECKED"
    assert report["candidate_recall"] == 1.0
    assert report["selected_precision"] == 1.0
    assert report["peak_alignment_ns"] is not None
    assert report["source_kind"] == "SYNTHETIC_FIXTURE"


def test_highlight_benchmark_scaffold_is_explicitly_unchecked(tmp_path):
    output = tmp_path / "D-S01.json"
    result = CliRunner().invoke(
        app,
        ["highlight", "benchmark-scaffold", "D-S01", "--output", str(output)],
    )
    assert result.exit_code == 0, result.output
    scaffold = json.loads(output.read_text(encoding="utf-8"))
    assert scaffold["dataset"] == "D-S01"
    assert scaffold["source_kind"] == "SYNTHETIC_FIXTURE"
    assert scaffold["events"] == []
    assert scaffold["status"] == "UNCHECKED"


def test_highlight_benchmark_rejects_unknown_dataset(tmp_path):
    result = CliRunner().invoke(
        app,
        [
            "highlight",
            "benchmark-scaffold",
            "D-S99",
            "--output",
            str(tmp_path / "bad.json"),
        ],
    )
    assert result.exit_code != 0
