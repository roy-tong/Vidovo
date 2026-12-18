"""Comprehensive tests for v1.18 Agent Experience & Autonomous Delivery (AG-001 ~ AG-008)."""

from __future__ import annotations

import json
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import imageio_ffmpeg
import pytest

from agent360 import mcp_server
from agent360.comparison_review import ProposalComparisonStore, WORKFLOW_MODES
from agent360.creative_memory import PersonalCreativeMemoryStore
from agent360.discovery_v2 import build_discovery_v2_report
from agent360.eval_v2.e2e_nl_tasks import run_e2e_natural_language_task_suite
from agent360.eval_v2.long_video_bench import run_long_video_benchmark
from agent360.fast_preview import execute_incremental_shot_renders, render_fast_lowres_preview
from agent360.qa.incremental import IncrementalRenderDAG
from agent360.revision_engine import apply_semantic_revision, parse_revision_instruction
from agent360.runtime import create_job_service
from agent360.task_versions import TaskVersionStore
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe
from agent360.web_app import create_server


def _sp_shot(sid: str, eid: str, subjects: list[str], speed: float = 25.0, ev_val: float = 85.0) -> CandidateShotV2:
    vp = ViewpointRecipe(recipe_id=f"vp_{sid}", viewpoint_type="subject_view", hfov_deg=84.0)
    tr = QuaternionTrajectory(
        motion_id=f"q_{sid}",
        motion_type="follow",
        keyframes=[QuaternionKeyframe(media_time_ns=0)],
        max_angular_speed_deg_s=speed,
    )
    return CandidateShotV2(
        shot_id=sid,
        asset_id="a1",
        projection_ref="assets/projections/a1.json",
        engine="SPATIAL",
        event_id=eid,
        source_range=TimeRangeV2(start_ns=0, end_ns=4_000_000_000),
        event_value=ev_val,
        shot_quality=88.0,
        shot_roles=["ACTION", "PEAK"],
        categories=["action"],
        subject_ids=subjects,
        framing_recipe_ref=vp.recipe_id,
        motion_recipe_ref=tr.motion_id,
        framing_recipe=vp,
        motion_recipe=tr,
    )


def test_ag001_ag002_semantic_revision_version_undo_redo_and_mcp_tool(tmp_path: Path, monkeypatch):
    """AG-001/002: Complex Chinese NL revision parses cleanly, executes, versions, undoes/restores, and works via MCP."""
    prompt = "把刚才滑雪的视频剪得更有速度感，但不要有大幅旋转。保留我女儿挥手的画面，把其他重复的滑行镜头删掉，最后输出一个 30 秒的竖屏版本。"
    plan = parse_revision_instruction(prompt)
    assert plan.pace == "fast"
    assert plan.max_angular_speed_deg_s == 28.0
    assert "daughter" in plan.keep_subjects
    assert plan.deduplicate_strong is True
    assert plan.target_duration_seconds == 30
    assert plan.aspect_ratio == "9:16"

    pool = [
        _sp_shot("s_ski_1", "ev_ski", ["skier"], speed=70.0, ev_val=92.0),
        _sp_shot("s_ski_dup", "ev_ski", ["skier"], speed=65.0, ev_val=82.0),
        _sp_shot("s_daughter", "ev_daughter", ["daughter"], speed=15.0, ev_val=86.0),
    ]
    ws = tmp_path / "job_ws"
    r1 = apply_semantic_revision(workspace=ws, instruction="先出一个 15 秒横屏版", candidate_pool=pool)
    r2 = apply_semantic_revision(workspace=ws, instruction=prompt, candidate_pool=pool)
    assert r1["version_id"] == "v1"
    assert r2["version_id"] == "v2"
    assert "s_daughter" in r2["selected_shot_ids"]
    assert r2["output_config"]["aspect_ratio"] == "9:16"

    vstore = TaskVersionStore(ws)
    assert len(vstore.list_versions()) == 2
    assert vstore.undo()["version_id"] == "v1"
    assert vstore.redo()["version_id"] == "v2"
    assert vstore.restore("v1")["version_id"] == "v1"
    diff = vstore.diff_versions("v1", "v2")
    assert diff["aspect_ratio_after"] == "9:16"

    # Also test MCP revise_task directly against real JobService
    svc = create_job_service(tmp_path / "rt")
    job = svc.submit(str(tmp_path), "test edit", mode="discovery")
    monkeypatch.setattr(mcp_server, "_service", svc)
    mcp_res = mcp_server.revise_task(
        job.job_id,
        prompt,
        candidate_shots=[s.model_dump(mode="json", by_alias=True) for s in pool],
    )
    assert mcp_res["version_id"] == "v1"
    assert "s_daughter" in mcp_res["selected_shot_ids"]


def test_ag003_discovery_v2_all_seven_capabilities():
    """AG-003: Discovery 2.0 surfaces hidden moments, best viewpoints, stories, scenes, alternatives, search & collections."""
    events = [
        {
            "event_id": "ev_hidden",
            "start_ns": 0,
            "end_ns": 4_000_000_000,
            "what_happened": "Friend waves behind camera while cycling",
            "subjects": ["friend"],
            "categories": ["emotion", "discovery"],
            "is_off_axis": True,
            "direction_name": "back",
            "yaw_deg": 180.0,
            "six_dim_value": {"emotion_value": 0.90},
        },
        {
            "event_id": "ev_sunset",
            "start_ns": 5_000_000_000,
            "end_ns": 10_000_000_000,
            "what_happened": "Golden ridge sunset panorama",
            "subjects": ["landscape"],
            "categories": ["visual", "scenery"],
            "six_dim_value": {"visual_value": 0.96},
        },
    ]
    report = build_discovery_v2_report(events, scene_profile="travel", query="sunset")
    assert report["standalone_mode"] is True
    assert report["edit_required"] is False
    assert len(report["hidden_moments"]) == 1
    assert len(report["best_viewpoints"]) == 2
    assert len(report["subject_stories"]) == 2
    assert len(report["scene_discovery"]) == 1
    assert len(report["alternative_shots"]["ev_hidden"]) == 2
    assert {item["expressive_style"] for item in report["alternative_shots"]["ev_hidden"]} == {
        "environmental_expression", "action_expression"
    }
    assert report["visual_search"]["hit_count"] == 1
    assert len(report["smart_collections"]) >= 2


def test_ag004_personal_creative_memory_strict_isolation(tmp_path: Path):
    """AG-004: Separates objective quality, long-term memory & task overrides; unselected != dislike."""
    mem = PersonalCreativeMemoryStore(tmp_path)

    # Unauthorized person registration is rejected
    with pytest.raises(ValueError, match="user_authorized"):
        mem.register_authorized_person("p1", display_name="Kid", user_authorized=False)

    mem.register_authorized_person("p1", display_name="Daughter", relationship="family", user_authorized=True)
    mem.update_domain_preferences("cinematography_preferences", {"preferred_scale": "MS", "max_motion": "smooth"})
    mem.set_task_override("task_42", {"cinematography": {"preferred_scale": "CU"}})

    # Unselected shot WITHOUT explicit_long_term_dislike MUST NOT pollute negative_preferences
    r_not_picked = mem.record_shot_decision(
        task_id="task_42",
        shot_id="s_good_not_used",
        selected=False,
        objective_quality_score=91.5,
        explicit_long_term_dislike=False,
        dislike_tag="fast_spin",
    )
    assert r_not_picked["added_to_negative_preferences"] is False

    # Explicit long-term dislike IS recorded
    r_disliked = mem.record_shot_decision(
        task_id="task_42",
        shot_id="s_dizzy",
        selected=False,
        objective_quality_score=55.0,
        explicit_long_term_dislike=True,
        dislike_tag="little_planet_spin",
    )
    assert r_disliked["added_to_negative_preferences"] is True

    eff_task = mem.resolve_effective_profile("task_42")
    eff_other = mem.resolve_effective_profile("task_99")
    assert eff_task["effective_cinematography"]["preferred_scale"] == "CU"
    assert eff_other["effective_cinematography"]["preferred_scale"] == "MS"
    assert eff_other["negative_preferences"] == ["little_planet_spin"]
    assert eff_task["preference_provenance"]["cinematography_preferences"]["preferred_scale"] == "task_override"
    assert eff_task["preference_provenance"]["cinematography_preferences"]["max_motion"] == "long_term_memory"

    assert mem.clear_task_override("task_42") is True
    assert mem.resolve_effective_profile("task_42")["effective_cinematography"]["preferred_scale"] == "MS"
    assert mem.remove_domain_preference("cinematography_preferences", "preferred_scale") is True
    assert "preferred_scale" not in mem.resolve_effective_profile("task_99")["effective_cinematography"]
    assert mem.delete_authorized_person("p1") is True
    assert mem.load()["long_term_memory"]["people_memory"] == {}


def test_ag005_four_modes_proposal_comparison_and_web_api(tmp_path: Path):
    """AG-005: Four creative task paths, proposal comparison and live HTTP endpoints."""
    assert {m["mode"] for m in WORKFLOW_MODES} == {"discover", "reframe", "story", "direct"}

    svc = create_job_service(tmp_path / "rt")
    job = svc.submit(str(tmp_path), "ski edit", mode="discovery")
    ws = Path(job.stage_refs["workspace"])
    ProposalComparisonStore(ws).build_for_events(
        [{"event_id": "ev1", "start_ns": 0, "end_ns": 4_000_000_000, "what_happened": "Ski jump",
          "pov_direction_xyz": [0.0, 0.0, -1.0], "reveal_direction_xyz": [1.0, 0.0, 0.0],
          "secondary_direction_xyz": [-0.7, 0.0, -0.7]}]
    )

    server = create_server(runtime_root=tmp_path / "rt", host="127.0.0.1", port=0, service=svc)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(f"{base}/api/workflow-modes") as resp:
            modes_data = json.loads(resp.read().decode("utf-8"))
        assert len(modes_data["modes"]) == 4

        with urllib.request.urlopen(f"{base}/api/jobs/{job.job_id}/proposals") as resp:
            props = json.loads(resp.read().decode("utf-8"))
        ev1_props = props["comparison"]["events"]["ev1"]["proposals"]
        assert len(ev1_props) >= 4

        # POST /api/jobs/{id}/revise
        pool = [_sp_shot("s1", "ev1", ["daughter"], speed=60.0)]
        req = urllib.request.Request(
            f"{base}/api/jobs/{job.job_id}/revise",
            data=json.dumps(
                {
                    "instruction": "不要大幅旋转，输出 20 秒竖屏版",
                    "candidate_shots": [s.model_dump(mode="json", by_alias=True) for s in pool],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            rev = json.loads(resp.read().decode("utf-8"))
        assert rev["version_id"] == "v1"
        assert rev["output_config"]["aspect_ratio"] == "9:16"

        with urllib.request.urlopen(f"{base}/api/jobs/{job.job_id}/creative") as resp:
            creative = json.loads(resp.read().decode())["creative_project"]
        assert "take_s1" in creative["takes"]

        lock_req = urllib.request.Request(
            f"{base}/api/jobs/{job.job_id}/revise",
            data=json.dumps({"instruction": "这个镜头很好", "target_shot_id": "s1", "lock": True, "lock_owner": "founder"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(lock_req, timeout=10) as resp:
            assert json.loads(resp.read().decode())["action"] == "locked"

        dry_req = urllib.request.Request(
            f"{base}/api/jobs/{job.job_id}/revise",
            data=json.dumps(
                {
                    "instruction": "延长2秒",
                    "candidate_shots": [s.model_dump(mode="json", by_alias=True) for s in pool],
                    "target_shot_id": "s1",
                    "base_version_id": "v1",
                    "dry_run": True,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as lock_error:
            urllib.request.urlopen(dry_req, timeout=10)
        assert lock_error.value.code == 409

        unlock_req = urllib.request.Request(
            f"{base}/api/jobs/{job.job_id}/revise",
            data=json.dumps({"instruction": "解锁", "target_shot_id": "s1", "unlock": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(unlock_req, timeout=10) as resp:
            assert json.loads(resp.read().decode())["action"] == "unlocked"
        with urllib.request.urlopen(dry_req, timeout=10) as resp:
            dry_receipt = json.loads(resp.read().decode())
        assert dry_receipt["rework_outcome"] == "DRY_RUN"
        assert dry_receipt["version_id"] is None

        bad_req = urllib.request.Request(
            f"{base}/api/jobs/{job.job_id}/revise",
            data=json.dumps(
                {
                    "instruction": "第99个镜头延长2秒",
                    "candidate_shots": [s.model_dump(mode="json", by_alias=True) for s in pool],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(bad_req, timeout=10)
        assert exc_info.value.code == 400

        with urllib.request.urlopen(f"{base}/api/jobs/{job.job_id}/versions") as resp:
            vers = json.loads(resp.read().decode("utf-8"))
        assert len(vers["versions"]) == 1
    finally:
        server.shutdown()
        server.server_close()


def test_ag006_fast_lowres_preview_and_incremental_render_reuse(tmp_path: Path):
    """AG-006: Fast 480p preview renders cleanly; modifying 1 shot reuses all unchanged shots."""
    src = tmp_path / "src.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=25:duration=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        check=True,
    )
    prev = render_fast_lowres_preview(src, tmp_path / "preview.mp4", duration_s=1.0, aspect_ratio="16:9")
    assert prev["status"] == "PREVIEW_READY"
    assert (tmp_path / "preview.mp4").is_file()

    s1 = _sp_shot("s1", "ev1", ["skier"])
    s2 = _sp_shot("s2", "ev2", ["daughter"])
    dag = IncrementalRenderDAG()
    calls: list[str] = []

    def _render(shot: CandidateShotV2) -> str:
        calls.append(shot.shot_id)
        output = tmp_path / f"{shot.shot_id}.mp4"
        output.write_bytes(f"rendered {shot.shot_id}".encode())
        return str(output)

    r1 = execute_incremental_shot_renders([s1, s2], dag, _render, output_config={"aspect_ratio": "16:9"})
    assert r1["recomputed_count"] == 2
    assert r1["reused_count"] == 0

    # Modify ONLY s2 -> s1 MUST be reused without recomputing!
    s2_mod = s2.model_copy(update={"framing_recipe": s2.framing_recipe.model_copy(update={"hfov_deg": 72.0})})
    r2 = execute_incremental_shot_renders([s1, s2_mod], dag, _render, output_config={"aspect_ratio": "16:9"})
    assert r2["reused_shot_ids"] == ["s1"]
    assert r2["recomputed_shot_ids"] == ["s2"]
    assert r2["cache_hit_ratio"] == 0.5


def test_ag007_ag008_long_video_10m_1h_and_e2e_nl_task_suite(tmp_path: Path):
    """AG-007/008: 10-min & 1-hour segmented resume benchmarks + full E2E NL task suite pass cleanly."""
    b10 = run_long_video_benchmark(duration_seconds=600, workspace=tmp_path / "bench_10m")
    b60 = run_long_video_benchmark(duration_seconds=3600, workspace=tmp_path / "bench_1h")
    assert b10["target_tier"] == "10_min"
    assert b10["completed_segment_count"] == b10["segment_count"]
    assert b10["checkpoint_resume_verified"] is True
    assert b10["real_footage_gate_status"] == "UNCHECKED"

    assert b60["target_tier"] == "1_hour"
    assert b60["completed_segment_count"] == b60["segment_count"] == 12
    assert b60["checkpoint_resume_verified"] is True

    e2e = run_e2e_natural_language_task_suite(tmp_path / "e2e")
    assert e2e["all_checks_passed"] is True, e2e["checks"]
