from __future__ import annotations

import json

from typer.testing import CliRunner

from agent360.cli import app
from agent360.keyframe_editor import KeyframeEditor, KeyframeError, safe_area_guides, validate_plan

runner = CliRunner()


def _plan(yaw: float = 0.0) -> dict:
    return {
        "shot_id": "shot_1",
        "start_ns": 0,
        "end_ns": 10_000,
        "keyframes": [
            {
                "media_time_ns": 0,
                "yaw_deg": yaw,
                "pitch_deg": 0.0,
                "roll_deg": 0.0,
                "hfov_deg": 60.0,
            },
            {
                "media_time_ns": 1_000,
                "yaw_deg": yaw + 10.0,
                "pitch_deg": 5.0,
                "roll_deg": 0.0,
                "hfov_deg": 50.0,
            },
        ],
    }


def test_valid_plan_reports_grid_and_safe_area():
    report = validate_plan(_plan())
    assert report["status"] == "PASS"
    assert report["guides"]["grid"] == {"columns": 3, "rows": 3}
    assert report["guides"]["action_safe_pct"] == 90
    assert safe_area_guides("9:16")["aspect_ratio"] == "9:16"


def test_invalid_keyframes_report_specific_codes():
    plan = _plan()
    plan["keyframes"][1]["media_time_ns"] = 0
    plan["keyframes"][1]["pitch_deg"] = 120.0
    plan["keyframes"][1]["hfov_deg"] = 180.0
    report = validate_plan(plan)
    assert report["status"] == "FAIL"
    codes = {item["code"] for item in report["issues"]}
    assert {"non_monotonic_time", "pitch_out_of_range", "invalid_hfov"} <= codes


def test_editor_applies_undoes_and_recovers(tmp_path):
    journal = tmp_path / "shot_plan.jsonl"
    editor = KeyframeEditor(journal)
    editor.record(_plan(), actor="qa", reason="initial")
    edited = editor.apply(
        _plan(), 0, {"yaw_deg": 15.0, "hfov_deg": 70.0}, actor="qa", reason="adjust"
    )
    assert edited["keyframes"][0]["yaw_deg"] == 15.0
    assert editor.recover()["keyframes"][0]["hfov_deg"] == 70.0

    restored = editor.undo(actor="qa")
    assert restored["keyframes"][0]["yaw_deg"] == 0.0
    redone = editor.redo(actor="qa")
    assert redone["keyframes"][0]["yaw_deg"] == 15.0

    recovered = KeyframeEditor(journal).recover()
    assert recovered["keyframes"][0]["yaw_deg"] == 15.0


def test_editor_rejects_unsupported_fields_and_out_of_range_index(tmp_path):
    editor = KeyframeEditor(tmp_path / "shot_plan.jsonl")
    try:
        editor.apply(_plan(), 0, {"roll_deg": 0.0, "subject": "x"})
    except KeyframeError as error:
        assert "unsupported" in str(error)
    else:
        raise AssertionError("unsupported field was accepted")
    try:
        editor.apply(_plan(), 99, {"yaw_deg": 1.0})
    except KeyframeError as error:
        assert "out of range" in str(error)
    else:
        raise AssertionError("out-of-range index was accepted")


def test_keyframes_cli_validates_edits_and_recovers(tmp_path):
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(_plan()), encoding="utf-8")
    journal = tmp_path / "shot_plan.jsonl"
    validate_result = runner.invoke(app, ["keyframes", "validate", str(plan_path)])
    assert validate_result.exit_code == 0, validate_result.output
    assert "org.ovolab.vidovo.keyframe-validation/1" in validate_result.output

    edit_result = runner.invoke(
        app,
        [
            "keyframes",
            "edit",
            str(plan_path),
            str(journal),
            "--index",
            "0",
            "--yaw",
            "12",
            "--output",
            str(tmp_path / "edited.json"),
        ],
    )
    assert edit_result.exit_code == 0, edit_result.output
    edited = json.loads((tmp_path / "edited.json").read_text(encoding="utf-8"))
    assert edited["keyframes"][0]["yaw_deg"] == 12.0

    undo_result = runner.invoke(app, ["keyframes", "undo", str(journal)])
    assert undo_result.exit_code == 0, undo_result.output
    recovered = json.loads(undo_result.output)
    assert recovered["keyframes"][0]["yaw_deg"] == 0.0

    recover_result = runner.invoke(app, ["keyframes", "recover", str(journal)])
    assert recover_result.exit_code == 0, recover_result.output
    recovered = json.loads(recover_result.output)
    assert recovered["keyframes"][0]["yaw_deg"] == 0.0
