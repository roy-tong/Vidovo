from __future__ import annotations

import json

from typer.testing import CliRunner

from agent360.cli import app
from highlight_test_support import make_graph


def test_highlight_schema_command_prints_document_contract():
    result = CliRunner().invoke(app, ["highlight", "schema", "document"])
    assert result.exit_code == 0, result.output
    schema = json.loads(result.output)
    assert schema["title"] == "HighlightDocument"
    assert "events" in schema["properties"]
    assert "shots" in schema["properties"]


def test_highlight_demo_command_writes_plannable_document(tmp_path):
    output = tmp_path / "demo.json"
    result = CliRunner().invoke(app, ["highlight", "demo", "--output", str(output)])
    assert result.exit_code == 0, result.output
    document = json.loads(output.read_text(encoding="utf-8"))
    assert document["schema"] == "org.ovolab.vidovo.panoramic-highlight/1"
    assert document["events"]
    assert document["shots"]
    assert document["critic"]["status"] in ("PASS", "PASS_WITH_GAP", "FAIL")


def test_highlight_capabilities_are_honest_about_unchecked_gates():
    result = CliRunner().invoke(app, ["highlight", "capabilities"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["camera_directing"] == "STATIC_FOLLOW_REVEAL_LEAD_ZOOM"
    assert payload["real_gold_set"] == "UNCHECKED"
    assert payload["editorial_acceptance"] == "UNCHECKED"


def test_highlight_discover_reads_graph_and_signal_json(tmp_path):
    graph_path = tmp_path / "graph.json"
    signals_path = tmp_path / "signals.json"
    output = tmp_path / "document.json"
    graph_path.write_text(make_graph().model_dump_json(by_alias=True), encoding="utf-8")
    signals_path.write_text(
        json.dumps(
            {
                "candidates": [
                    {
                        "candidate_id": "motion",
                        "kind": "motion_peak",
                        "event_type": "jump",
                        "source_range_ns": [1_000_000_000, 5_000_000_000],
                        "signal_strength": 0.95,
                    },
                    {
                        "candidate_id": "scene",
                        "kind": "scene_change",
                        "event_type": "scenery_reveal",
                        "source_range_ns": [7_000_000_000, 10_000_000_000],
                        "signal_strength": 0.75,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    result = CliRunner().invoke(
        app,
        [
            "highlight",
            "discover",
            str(graph_path),
            str(signals_path),
            "--output",
            str(output),
            "--source-duration-ns",
            "12000000000",
            "--aspect-ratio",
            "16:9",
            "--scene",
            "ski",
            "--goal",
            "action",
            "--edit-goal",
            "sports_reel",
            "--target-duration-seconds",
            "30",
            "--source-width",
            "5760",
            "--source-height",
            "2880",
        ],
    )
    assert result.exit_code == 0, result.output
    document = json.loads(output.read_text(encoding="utf-8"))
    assert document["scene_profile"] == "ski"
    assert document["target_duration_ns"] == 30_000_000_000
    assert document["events"]


def test_highlight_review_records_human_decisions(tmp_path):
    demo = tmp_path / "demo.json"
    review = tmp_path / "review.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    document = json.loads(demo.read_text(encoding="utf-8"))
    highlight_id = document["highlights"][0]["highlight_id"]
    result = CliRunner().invoke(
        app,
        ["highlight", "review", str(demo), "--select", highlight_id, "--output", str(review)],
    )
    assert result.exit_code == 0, result.output
    updated = json.loads(review.read_text(encoding="utf-8"))
    selected = [
        item for item in updated["highlights"] if item["selection"] == "selected"
    ]
    assert selected
    assert selected[0]["highlight_id"] == highlight_id


def test_highlight_review_rejects_unknown_ids(tmp_path):
    demo = tmp_path / "demo.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    result = CliRunner().invoke(
        app,
        ["highlight", "review", str(demo), "--select", "missing"],
    )
    assert result.exit_code != 0
    assert "unknown highlight IDs" in result.output


def test_highlight_critique_round_trip(tmp_path):
    demo = tmp_path / "demo.json"
    output = tmp_path / "critique.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    result = CliRunner().invoke(
        app,
        ["highlight", "critique", str(demo), "--output", str(output)],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["critic"]["status"] in ("PASS", "PASS_WITH_GAP", "FAIL")


def test_highlight_rework_round_trip(tmp_path):
    demo = tmp_path / "demo.json"
    output = tmp_path / "reworked.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    result = CliRunner().invoke(
        app,
        ["highlight", "rework", str(demo), "--output", str(output)],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["critic"]["status"] in ("PASS", "PASS_WITH_GAP", "FAIL")
    assert payload["edit_plan"]["status"] in ("SATISFIED", "SHORTER_THAN_TARGET", "TRIMMED", "EMPTY")


def test_highlight_report_writes_html_and_json_sidecar(tmp_path):
    demo = tmp_path / "demo.json"
    report = tmp_path / "review.html"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    result = CliRunner().invoke(
        app,
        ["highlight", "report", str(demo), "--output", str(report)],
    )
    assert result.exit_code == 0, result.output
    assert report.is_file()
    assert report.with_suffix(".html.json").is_file()
    rendered = report.read_text(encoding="utf-8")
    assert "Vidovo Panoramic Highlight Review" in rendered
    assert "planning artifact" in rendered
    payload = json.loads(result.output)
    assert payload["events"] >= 1
