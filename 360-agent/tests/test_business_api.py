from __future__ import annotations

import json

from typer.testing import CliRunner

from agent360 import business_api, preferences
from agent360.cli import app
from agent360.highlight.engine import synthetic_demo_document
from highlight_test_support import make_graph


def _signals(tmp_path):
    path = tmp_path / "signals.json"
    path.write_text(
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
    return path


def _graph(tmp_path):
    path = tmp_path / "graph.json"
    path.write_text(make_graph().model_dump_json(by_alias=True), encoding="utf-8")
    return path


def test_discover_and_review_share_the_business_result_contract(tmp_path):
    graph = _graph(tmp_path)
    signals = _signals(tmp_path)
    output = tmp_path / "document.json"
    result = business_api.discover_highlights(
        graph,
        signals,
        output=output,
        source_duration_ns=12_000_000_000,
    )
    assert result["schema"] == business_api.RESULT_SCHEMA
    assert result["operation"] == "discover_highlights"
    assert result["status"] == "OK"
    assert result["receipt"]["highlights"] >= 1
    assert output.is_file()

    document = json.loads(output.read_text(encoding="utf-8"))
    highlight_id = document["highlights"][0]["highlight_id"]
    reviewed = business_api.review_highlights(
        output,
        {highlight_id: "rejected"},
        reasons={highlight_id: "wrong peak"},
        reviewer="tester",
        note="batch one",
    )
    assert reviewed["receipt"]["decisions"][0]["reason"] == "wrong peak"
    sidecar = output.with_suffix(output.suffix + ".review.json")
    assert sidecar.is_file()
    state = json.loads(sidecar.read_text(encoding="utf-8"))
    assert state["schema"] == business_api.REVIEW_SCHEMA
    assert state["decisions"][0]["highlight_id"] == highlight_id


def test_viewpoints_direct_shot_and_edit_sequence(tmp_path):
    document = synthetic_demo_document()
    path = tmp_path / "demo.json"
    path.write_text(
        json.dumps(document.model_dump(mode="json", by_alias=True)),
        encoding="utf-8",
    )
    viewpoints = business_api.plan_viewpoints(path)
    assert viewpoints["receipt"]["events"]
    assert viewpoints["receipt"]["events"][0]["recommended"] is not None

    highlight_id = document.highlights[0].highlight_id
    directed = business_api.direct_shot(path, highlight_id)
    assert directed["status"] == "OK"
    assert directed["receipt"]["shot"]["shot_id"]
    assert directed["receipt"]["shot"]["camera_path"]["keyframes"]

    edited = business_api.build_edit_sequence(
        path,
        edit_goal="highlight_reel",
        target_duration_seconds=12,
        output=tmp_path / "edited.json",
    )
    assert edited["receipt"]["shot_count"] >= 1
    assert edited["receipt"]["edit_goal"] == "highlight_reel"


def test_unknown_ids_are_rejected_not_silently_ignored(tmp_path):
    path = tmp_path / "demo.json"
    path.write_text(
        json.dumps(synthetic_demo_document().model_dump(mode="json", by_alias=True)),
        encoding="utf-8",
    )
    try:
        business_api.review_highlights(path, {"missing": "selected"})
    except business_api.BusinessError as error:
        assert "unknown highlight" in str(error)
    else:  # pragma: no cover - the assertion is the contract
        raise AssertionError("unknown highlight was accepted")


def test_preferences_keep_long_term_and_task_overrides_separate(tmp_path):
    root = tmp_path / "runtime"
    preferences.update_long_term({"edit_goal": "balanced"}, owner="alice", root=root)
    preferences.set_task_overrides(
        "task_1", {"edit_goal": "cinematic"}, owner="alice", root=root
    )
    loaded = preferences.load_preferences(root)
    assert loaded["long_term"]["edit_goal"] == "balanced"
    assert preferences.effective_preferences("task_1", root)["edit_goal"] == "cinematic"
    assert preferences.effective_preferences("task_2", root)["edit_goal"] == "balanced"


def test_external_action_is_blocked_until_confirmation(tmp_path):
    root = tmp_path / "runtime"
    gate = preferences.require_confirmation("task_1", "publish", root=root)
    assert gate["allowed"] is False
    assert gate["required"] is True

    denied = preferences.record_confirmation(
        "task_1", "publish", approved=False, owner="alice", root=root
    )
    assert denied["approved"] is False
    assert preferences.require_confirmation("task_1", "publish", root=root)["allowed"] is False

    approved = preferences.record_confirmation(
        "task_1", "publish", approved=True, owner="alice", root=root
    )
    assert approved["approved"] is True
    assert preferences.require_confirmation("task_1", "publish", root=root)["allowed"] is True
    assert preferences.require_confirmation("task_2", "publish", root=root)["allowed"] is False


def test_render_blocks_external_action_without_confirmation(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(tmp_path / "runtime"))
    source = tmp_path / "source"
    source.mkdir()
    result = business_api.render_video(
        source,
        "edit the clip",
        task_id="task_1",
        confirmation_action="publish",
    )
    assert result["status"] == "BLOCKED"
    assert result["receipt"]["reason"] == "confirmation_required"


def test_cli_business_and_preferences_surfaces(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(tmp_path / "runtime"))
    runner = CliRunner()
    help_result = runner.invoke(app, ["business", "--help"])
    assert help_result.exit_code == 0, help_result.output
    assert "discover" in help_result.output
    assert "review-output" in help_result.output

    set_result = runner.invoke(
        app, ["preferences", "set", "edit_goal", "cinematic", "--owner", "alice", "--json"]
    )
    assert set_result.exit_code == 0, set_result.output
    show_result = runner.invoke(app, ["preferences", "show", "--json"])
    assert show_result.exit_code == 0, show_result.output
    payload = json.loads(show_result.output)
    assert payload["receipt"]["long_term"]["edit_goal"] == "cinematic"


def test_mcp_exposes_business_and_preference_tools():
    from agent360 import mcp_server

    for name in (
        "discover_highlights",
        "review_highlights",
        "plan_highlight_viewpoints",
        "direct_highlight_shot",
        "build_highlight_sequence",
        "review_job_output",
        "get_preferences",
        "set_preferences",
        "set_task_preferences",
        "record_user_confirmation",
    ):
        assert hasattr(mcp_server, name)
