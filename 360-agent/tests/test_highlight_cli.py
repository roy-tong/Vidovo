from __future__ import annotations

import json

from typer.testing import CliRunner

from agent360.cli import app
from agent360.highlight.engine import synthetic_demo_document
from agent360.highlight.review import apply_review_state
from highlight_test_support import make_graph


def _invoke(args):
    return CliRunner().invoke(app, args, env={"COLUMNS": "200", "TERM": "dumb"})


def test_edit_cli_exposes_reviewed_highlight_document_option():
    result = _invoke(["edit", "--help"])
    assert result.exit_code == 0, result.output
    assert "--highlight-docu" in result.output
    assert "--discovery-onl" in result.output
    assert "--reframe-only" in result.output


def test_edit_cli_rejects_mutually_exclusive_product_modes(tmp_path):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"not-a-real-video")
    result = CliRunner().invoke(
        app,
        ["edit", str(source), "--discovery-only", "--reframe-only"],
    )
    assert result.exit_code != 0
    assert "mutually exclusive" in result.output


def test_apply_review_state_reapplies_selection_to_new_document():
    document = synthetic_demo_document()
    highlight_id = document.highlights[0].highlight_id
    updated = apply_review_state(
        document,
        {"decisions": [{"highlight_id": highlight_id, "decision": "rejected"}]},
    )
    changed = next(item for item in updated.highlights if item.highlight_id == highlight_id)
    assert changed.selection == "rejected"
    assert document.highlights[0].selection != "rejected"


def test_from_job_cli_exposes_review_state_option():
    result = _invoke(["highlight", "from-job", "--help"])
    assert result.exit_code == 0, result.output
    assert "--review-state" in result.output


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


def test_highlight_discover_excludes_event_types(tmp_path):
    graph_path = tmp_path / "graph.json"
    signals_path = tmp_path / "signals.json"
    output = tmp_path / "document.json"
    graph_path.write_text(make_graph().model_dump_json(by_alias=True), encoding="utf-8")
    signals_path.write_text(
        json.dumps(
            {
                "candidates": [
                    {
                        "candidate_id": "jump",
                        "event_type": "jump",
                        "source_range_ns": [1_000_000_000, 2_000_000_000],
                        "signal_strength": 0.9,
                    },
                    {
                        "candidate_id": "scene",
                        "event_type": "scenery_reveal",
                        "source_range_ns": [3_000_000_000, 4_000_000_000],
                        "signal_strength": 0.7,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    result = CliRunner().invoke(
        app,
        [
            "highlight", "discover", str(graph_path), str(signals_path),
            "--output", str(output), "--source-duration-ns", "6000000000",
            "--exclude-event", "jump",
        ],
    )
    assert result.exit_code == 0, result.output
    document = json.loads(output.read_text(encoding="utf-8"))
    assert all("jump" not in event.get("categories", []) for event in document["events"])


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


def test_highlight_review_writes_reason_and_sidecar(tmp_path):
    demo = tmp_path / "demo.json"
    review = tmp_path / "review.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    document = json.loads(demo.read_text(encoding="utf-8"))
    highlight_id = document["highlights"][0]["highlight_id"]
    result = CliRunner().invoke(
        app,
        [
            "highlight",
            "review",
            str(demo),
            "--reject",
            highlight_id,
            "--reject-reason",
            f"{highlight_id}=wrong focus",
            "--reviewer",
            "qa-1",
            "--output",
            str(review),
        ],
    )
    assert result.exit_code == 0, result.output
    sidecar = review.with_suffix(".json.review.json")
    assert sidecar.is_file()
    state = json.loads(sidecar.read_text(encoding="utf-8"))
    assert state["schema"] == "org.ovolab.vidovo.highlight-review/1"
    assert state["reviewer"] == "qa-1"
    assert state["decisions"][0]["decision"] == "rejected"
    assert state["decisions"][0]["reason"] == "wrong focus"
    assert state["decisions"][0]["source_range_ns"]
    second = CliRunner().invoke(
        app,
        [
            "highlight",
            "review",
            str(demo),
            "--accept",
            highlight_id,
            "--reviewer",
            "qa-2",
            "--output",
            str(review),
        ],
    )
    assert second.exit_code == 0, second.output
    state = json.loads(sidecar.read_text(encoding="utf-8"))
    assert state["decisions"][0]["decision"] == "selected"
    assert len(state["history"]) == 1
    assert state["history"][0]["reviewer"] == "qa-1"


def test_highlight_review_reject_reason_requires_matching_reject(tmp_path):
    demo = tmp_path / "demo.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    document = json.loads(demo.read_text(encoding="utf-8"))
    highlight_id = document["highlights"][0]["highlight_id"]
    result = _invoke(
        ["highlight", "review", str(demo), "--reject-reason", f"{highlight_id}=wrong focus"]
    )
    assert result.exit_code != 0
    assert "requires --reject" in result.output


def test_highlight_review_undo_restores_previous_batch(tmp_path):
    demo = tmp_path / "demo.json"
    review = tmp_path / "review.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    document = json.loads(demo.read_text(encoding="utf-8"))
    highlight_id = document["highlights"][0]["highlight_id"]
    assert CliRunner().invoke(
        app,
        ["highlight", "review", str(demo), "--reject", highlight_id, "--output", str(review)],
    ).exit_code == 0
    assert CliRunner().invoke(
        app,
        ["highlight", "review", str(demo), "--accept", highlight_id, "--output", str(review)],
    ).exit_code == 0
    result = CliRunner().invoke(
        app,
        ["highlight", "review", str(demo), "--undo", "--output", str(review)],
    )
    assert result.exit_code == 0, result.output
    updated = json.loads(review.read_text(encoding="utf-8"))
    restored = next(item for item in updated["highlights"] if item["highlight_id"] == highlight_id)
    assert restored["selection"] == "rejected"
    sidecar = review.with_suffix(".json.review.json")
    state = json.loads(sidecar.read_text(encoding="utf-8"))
    assert state["history"] == []


def test_highlight_review_undo_without_history_fails(tmp_path):
    demo = tmp_path / "demo.json"
    review = tmp_path / "review.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    result = CliRunner().invoke(
        app,
        ["highlight", "review", str(demo), "--undo", "--output", str(review)],
    )
    assert result.exit_code != 0
    assert "no review history" in result.output


def test_highlight_review_rejects_unknown_ids(tmp_path):
    demo = tmp_path / "demo.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    result = CliRunner().invoke(
        app,
        ["highlight", "review", str(demo), "--select", "missing"],
    )
    assert result.exit_code != 0
    assert "unknown highlight IDs" in result.output


def test_highlight_retime_preserves_shots_and_changes_cuts(tmp_path):
    demo = tmp_path / "demo.json"
    output = tmp_path / "retimed.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    original = json.loads(demo.read_text(encoding="utf-8"))
    result = CliRunner().invoke(
        app,
        [
            "highlight", "retime", str(demo), "--target-duration-seconds", "15",
            "--output", str(output),
        ],
    )
    assert result.exit_code == 0, result.output
    retimed = json.loads(output.read_text(encoding="utf-8"))
    assert retimed["target_duration_ns"] == 15_000_000_000
    assert [shot["shot_id"] for shot in retimed["shots"]] == [
        shot["shot_id"] for shot in original["shots"]
    ]
    assert [shot["camera_path"]["path_id"] for shot in retimed["shots"]] == [
        shot["camera_path"]["path_id"] for shot in original["shots"]
    ]
    assert retimed["edit_plan"]["total_duration_ns"] <= 15_000_000_000


def test_highlight_metrics_writes_calibration_receipt_and_requires_real_gold(tmp_path):
    demo = tmp_path / "demo.json"
    refs = tmp_path / "refs.json"
    receipt = tmp_path / "calibration.json"
    assert CliRunner().invoke(app, ["highlight", "demo", "--output", str(demo)]).exit_code == 0
    refs.write_text(json.dumps({"events": []}), encoding="utf-8")
    result = CliRunner().invoke(
        app,
        [
            "highlight", "metrics", str(demo), str(refs),
            "--source-kind", "SYNTHETIC_FIXTURE",
            "--require-real-gold",
            "--output", str(receipt),
        ],
    )
    assert result.exit_code == 1
    payload = json.loads(receipt.read_text(encoding="utf-8"))
    assert payload["schema"] == "org.ovolab.vidovo.highlight-calibration/1"
    assert payload["status"] == "UNCHECKED"
    assert payload["gates"]["require_real_gold"] is True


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
