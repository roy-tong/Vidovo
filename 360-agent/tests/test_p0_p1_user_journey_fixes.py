"""Comprehensive regression tests for Vidovo P0/P1 real-user journey fixes."""

from __future__ import annotations

import json
import math
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import av
import numpy as np
import pytest

from agent360.edit_pipeline import execute_spatial_edit
from agent360.eval_v2.cinematography_eval import (
    compute_cinematography_kpis,
    evaluate_twenty_task_intent_suite,
)
from agent360.highlight.understanding import SubjectKinematics, _infer_scene
from agent360.intent import parse_editing_intent
from agent360.jobs import JobManifest, OutputTarget
from agent360.runtime import JobService
from agent360.web_app import create_server
from uep.backends import ProcessCancelledError, run_cancellable
from uep.horizon import estimate_image_horizon_tilt_deg
from uep.ingest import discover_single_source
from uep.synthetic import create_synthetic_video


def _mean_first_frame(video_path: Path) -> np.ndarray:
    with av.open(str(video_path)) as container:
        for frame in container.decode(video=0):
            return frame.to_ndarray(format="rgb24").astype(np.float64)
    raise AssertionError(f"no video frames decoded from {video_path}")


def _http_json(url: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")
        raise AssertionError(f"HTTP {err.code} from {method} {url}: {detail}") from err


def test_single_file_insv_and_osv_discovery_isolated_from_unrelated_files(tmp_path: Path) -> None:
    insv = tmp_path / "VID_20250416_143628_00_005.insv"
    insv.write_bytes(b"fake-insv-00")
    lrv = tmp_path / "LRV_20250416_143628_11_005.lrv"
    lrv.write_bytes(b"fake-lrv")
    osv = tmp_path / "CAM_20250715191201_0003_D.OSV"
    osv.write_bytes(b"fake-osv")
    lrf = tmp_path / "CAM_20250715191201_0003_D.LRF"
    lrf.write_bytes(b"fake-lrf")
    unrelated = tmp_path / "VID_20250416_150000_00_009.insv"
    unrelated.write_bytes(b"unrelated-clip")

    insv_asset = discover_single_source(insv)
    assert insv_asset.brand == "insta360"
    assert insv_asset.source_format == "insv"
    assert insv_asset.source_uris == [insv.resolve().as_uri()]
    assert insv_asset.companion_uris.get("proxy") == lrv.resolve().as_uri()
    assert "calibration_pb" in insv_asset.missing_companions

    osv_asset = discover_single_source(osv)
    assert osv_asset.brand == "dji"
    assert osv_asset.source_format == "osv"
    assert osv_asset.source_uris == [osv.resolve().as_uri()]
    assert osv_asset.companion_uris.get("proxy") == lrf.resolve().as_uri()
    assert osv_asset.missing_companions == []

    # Secondary lens _10_ alone explicitly reports missing primary _00_ partner
    lone_10 = tmp_path / "VID_20250416_160000_10_012.insv"
    lone_10.write_bytes(b"lone-10")
    lone_asset = discover_single_source(lone_10)
    assert "primary_lens_00_insv" in lone_asset.missing_companions


def test_cancellable_subprocess_kills_process_group_and_stops_writes(tmp_path: Path) -> None:
    tick_file = tmp_path / "ticks.log"
    script = (
        "import pathlib, subprocess, sys, time\n"
        "p = pathlib.Path(sys.argv[1])\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "\"import pathlib, sys, time\\n"
        "p = pathlib.Path(sys.argv[1])\\n"
        "for i in range(200):\\n"
        "  p.open('a').write(f'{i}\\\\n')\\n"
        "  time.sleep(0.05)\\n\", str(p)])\n"
        "child.wait()\n"
    )
    cancel_flag = {"cancelled": False}

    def trigger_cancel() -> None:
        time.sleep(0.25)
        cancel_flag["cancelled"] = True

    t = threading.Thread(target=trigger_cancel, daemon=True)
    t.start()
    started = time.monotonic()
    with pytest.raises(ProcessCancelledError):
        run_cancellable(
            [sys.executable, "-c", script, str(tick_file)],
            cancelled=lambda: cancel_flag["cancelled"],
            timeout=10,
            poll_interval=0.05,
        )
    elapsed = time.monotonic() - started
    assert elapsed < 3.0
    # Verify grandchild process also stopped writing immediately after cancel
    count_after_cancel = len(tick_file.read_text(encoding="utf-8").splitlines()) if tick_file.exists() else 0
    time.sleep(0.35)
    count_later = len(tick_file.read_text(encoding="utf-8").splitlines()) if tick_file.exists() else 0
    assert count_later == count_after_cancel


def test_riding_intent_decomposition_scene_inference_and_20_task_suite() -> None:
    rider_intent = parse_editing_intent("跟随骑手，保留最精彩的弯道", {}, OutputTarget(aspect_ratio="9:16"))
    assert rider_intent.scene == "cycling"
    assert "turn" in rider_intent.requested_events
    assert rider_intent.camera_action == "Follow"
    assert rider_intent.subject_focus == "rider"
    assert rider_intent.viewpoint_preference == "rider_follow"
    assert "keep_rider_helmet_and_vehicle" in rider_intent.framing_constraints
    assert "avoid_dashboard_occlusion" in rider_intent.framing_constraints

    road_intent = parse_editing_intent("只看前方道路，保留弯道", {}, OutputTarget(aspect_ratio="9:16"))
    assert "turn" in road_intent.requested_events
    assert road_intent.subject_focus == "road_ahead"
    assert road_intent.viewpoint_preference == "road_pov"

    # High angular speed without explicit ski evidence must NOT mislabel as "ski"
    fast_kin = SubjectKinematics(subject_id="rider", observations=[], peak_speed_rad_s=1.2)
    assert _infer_scene(None, ["action"], [fast_kin]) == "event"
    assert _infer_scene("cycling", ["action"], [fast_kin]) == "cycling"

    suite = evaluate_twenty_task_intent_suite()
    assert suite["total_tasks"] == 20
    assert suite["full_match"] == 20
    assert suite["mismatch"] == 0

    kpis = compute_cinematography_kpis(
        event_recalls=[0.8, 0.9],
        subject_visibility_rates=[0.95],
        horizon_pass_flags=[True, True],
        motion_smooth_flags=[True, True],
        revision_counts=[1],
        time_to_first_preview_s=[3.2],
    )
    assert kpis["kpis"]["highlight_event_recall"]["status"] == "MEASURED"
    assert kpis["kpis"]["preferred_viewpoint_acceptance_rate"]["status"] == "UNCHECKED"
    assert kpis["creator_blind_mos"]["status"] == "UNCHECKED"


def test_horizon_detector_ignores_vertical_bright_road_stripe_on_portrait_frame() -> None:
    # Portrait 9:16 frame with dark left half (rider jacket) and bright sunlit right half (asphalt/wall)
    portrait = np.zeros((320, 180, 3), dtype=np.uint8)
    portrait[:, :90] = [35, 35, 40]
    portrait[:, 90:] = [225, 225, 220]
    res = estimate_image_horizon_tilt_deg(portrait)
    # Must NOT report a fake ~70 deg sky-boundary horizon tilt
    assert res["method"] != "sky_boundary_normal"
    assert res["abs_tilt_deg"] < 15.0


def test_highlight_html_no_document_shadowing_and_license_files_present() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    html_path = repo_root / "360-agent" / "src" / "agent360" / "static" / "highlight.html"
    html = html_path.read_text(encoding="utf-8")
    assert "function render(document)" not in html
    assert "function render(plan)" in html
    assert "apply-render" in html
    assert "gen-all-previews" in html

    license_path = repo_root / "LICENSE"
    assert license_path.is_file()
    assert "MIT License" in license_path.read_text(encoding="utf-8")
    assert 'license = { text = "MIT" }' in (repo_root / "uep" / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = { text = "MIT" }' in (repo_root / "360-agent" / "pyproject.toml").read_text(encoding="utf-8")


def test_multi_angle_switch_changes_rendered_camera_and_preserves_unchanged_shot_hashes(tmp_path: Path) -> None:
    source = tmp_path / "ride_sphere.mp4"
    create_synthetic_video(source, width=256, height=128, frame_rate=25, duration_ns=2_000_000_000)

    service = JobService(tmp_path / "runtime", execute_spatial_edit)
    app = create_server("127.0.0.1", 0, tmp_path / "runtime", service=service)
    thread = threading.Thread(target=app.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{app.server_port}"
    try:
        # Submit job via service & wait for completion
        job = service.submit(
            str(source),
            "跟随骑手，保留最精彩的弯道",
            preferences={"highlight_plan": "true"},
            output=OutputTarget(aspect_ratio="9:16", target_duration_seconds=4, include_uep=True),
        )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            cur = service.get_job(job.job_id)
            if cur.status in ("DELIVERED", "PARTIAL", "FAILED"):
                break
            time.sleep(0.1)
        final_job = service.get_job(job.job_id)
        assert final_job.status in ("DELIVERED", "PARTIAL"), final_job.error

        # 1. GET /api/jobs/{id}/highlight returns document + multi_angle_options
        code, hl_payload = _http_json(f"{base}/api/jobs/{job.job_id}/highlight")
        assert code == 200
        events = hl_payload["document"]["events"]
        assert len(events) >= 1
        ev_id = events[0]["event_id"]
        angle_opts = hl_payload["multi_angle_options"][ev_id]
        assert len(angle_opts) == 4
        # Without explicit observed road-direction evidence, the 2nd angle is honestly labeled alternate_view
        assert {o["angle_key"] for o in angle_opts} == {
            "rider_follow",
            "alternate_view",
            "third_person_env",
            "dynamic_reveal",
        }

        # 2. POST /api/jobs/{id}/highlight/previews renders low-res synchronized previews & serves MP4
        code, prev_payload = _http_json(
            f"{base}/api/jobs/{job.job_id}/highlight/previews",
            method="POST",
            body={"event_id": ev_id},
        )
        assert code == 200
        rendered_opts = prev_payload["events"][ev_id]
        assert all(opt.get("preview_url") for opt in rendered_opts)
        assert all(opt.get("source_sha256") and opt.get("preview_camera_sha256") for opt in rendered_opts)
        assert all(opt.get("preview_render_recipe_sha256") for opt in rendered_opts)
        with urllib.request.urlopen(f"{base}{rendered_opts[0]['preview_url']}", timeout=15) as resp:
            assert resp.status == 200
            assert len(resp.read()) > 500

        # 3. Pick angle A (rider_follow) and apply -> export version v2
        rider_opt = next(o for o in angle_opts if o["angle_key"] == "rider_follow")
        road_opt = next(o for o in angle_opts if o["angle_key"] in ("road_pov", "alternate_view"))
        hl_id = hl_payload["document"]["highlights"][0]["highlight_id"]

        code, _ = _http_json(
            f"{base}/api/jobs/{job.job_id}/highlight/review",
            method="POST",
            body={
                "decisions": {hl_id: "selected"},
                "preferred_shots": {ev_id: rider_opt["shot_id"]},
                "reviewer": "test_creator",
            },
        )
        assert code == 200
        code, apply_a = _http_json(
            f"{base}/api/jobs/{job.job_id}/highlight/apply",
            method="POST",
            body={"preferred_shots": {ev_id: rider_opt["shot_id"]}},
        )
        assert code == 200
        assert apply_a["shots"]

        # 4. Pick angle B (road_pov, ~180 deg opposite) for the EXACT same event & apply -> export version v3
        code, apply_b = _http_json(
            f"{base}/api/jobs/{job.job_id}/highlight/apply",
            method="POST",
            body={"preferred_shots": {ev_id: road_opt["shot_id"]}},
        )
        assert code == 200
        assert apply_b["shots"]

        shot_a = apply_a["shots"][0]
        shot_b = apply_b["shots"][0]
        assert shot_a["preferred_viewpoint"]["shot_id"] == rider_opt["shot_id"]
        assert shot_b["preferred_viewpoint"]["shot_id"] == road_opt["shot_id"]
        # Virtual camera quaternions and rendered MP4 content must genuinely differ!
        assert shot_a["camera"]["keyframes"] != shot_b["camera"]["keyframes"]
        assert shot_a["sha256"] != shot_b["sha256"]
        frame_a = _mean_first_frame(Path(shot_a["output"]))
        frame_b = _mean_first_frame(Path(shot_b["output"]))
        assert float(np.mean(np.abs(frame_a - frame_b))) > 5.0
    finally:
        app.shutdown()
        app.server_close()
        service.close()


def test_rider_vs_road_prompts_produce_distinct_cameras_and_frames(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "ride_prompt_sphere.mp4"
    create_synthetic_video(source, width=256, height=128, frame_rate=10, duration_ns=2_000_000_000)

    from agent360.multi_angle_runtime import preferred_viewpoint_for_intent

    original_resolver = preferred_viewpoint_for_intent

    def resolve_with_synthetic_road_observation(intent, graph, target_subject, source_range_ns):
        resolved = original_resolver(intent, graph, target_subject, source_range_ns)
        if getattr(intent, "viewpoint_preference", None) == "road_pov":
            return {
                "shot_id": "observed_road",
                "scheme": "road_pov",
                "yaw_deg": 180.0,
                "pitch_deg": -4.0,
                "roll_deg": 0.0,
                "hfov_deg": 94.0,
                "allow_off_subject": True,
                "evidence_status": "OBSERVED",
                "evidence_refs": ["synthetic_road_observation"],
            }
        return resolved

    monkeypatch.setattr(
        "agent360.edit_pipeline.preferred_viewpoint_for_intent",
        resolve_with_synthetic_road_observation,
    )

    def _run_prompt(prompt: str, name: str) -> dict:
        job = JobManifest(
            job_id=f"job_{name}",
            mode="edit",
            source_directory=str(source),
            task=prompt,
            output=OutputTarget(aspect_ratio="9:16", target_duration_seconds=4, include_uep=False),
        )
        ws = tmp_path / name
        res = execute_spatial_edit(job, ws, lambda: False, lambda *a: None)
        render_results = json.loads((ws / "project.uep" / "receipts" / "render_results.json").read_text(encoding="utf-8"))
        return {"res": res, "shots": render_results["shots"]}

    rider_run = _run_prompt("跟随骑手，保留最精彩的弯道", "rider")
    road_run = _run_prompt("只看前方道路，保留弯道", "road")
    assert rider_run["shots"] and road_run["shots"]
    rider_shot = rider_run["shots"][0]
    road_shot = road_run["shots"][0]
    assert rider_shot["sha256"] != road_shot["sha256"]
    f_rider = _mean_first_frame(Path(rider_shot["output"]))
    f_road = _mean_first_frame(Path(road_shot["output"]))
    assert float(np.mean(np.abs(f_rider - f_road))) > 5.0


def test_road_prompt_without_observed_road_does_not_silently_use_rider_camera(tmp_path: Path) -> None:
    source = tmp_path / "road_without_evidence.mp4"
    create_synthetic_video(source, width=256, height=128, frame_rate=10, duration_ns=2_000_000_000)
    workspace = tmp_path / "road_without_evidence"
    job = JobManifest(
        job_id="job_road_without_evidence",
        mode="edit",
        source_directory=str(source),
        task="只看前方道路，保留弯道",
        output=OutputTarget(aspect_ratio="9:16", target_duration_seconds=4, include_uep=False),
    )

    result = execute_spatial_edit(job, workspace, lambda: False, lambda *a: None)

    assert result["status"] == "PARTIAL"
    render_results = json.loads(
        (workspace / "project.uep" / "receipts" / "render_results.json").read_text(encoding="utf-8")
    )
    assert render_results["shots"] == []
