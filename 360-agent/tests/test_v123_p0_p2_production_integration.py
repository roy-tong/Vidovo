"""End-to-end verification for Vidovo v1.23 P0-P2 Production Integration, Performance, Audio, Pixel Verifier & Direct UX."""

from __future__ import annotations

from fractions import Fraction
import json
import math
from pathlib import Path
import struct
import subprocess
import threading
import urllib.request
import wave

import imageio_ffmpeg
import numpy as np
import pytest

from agent360 import mcp_server
from agent360.cinematography.fov_optimizer import NADIR_SAFE_MIN_PITCH_DEG, optimize_fov_and_framing
from agent360.director_v2.audio_renderer import mux_six_layer_sound_into_reel
from agent360.director_v2.rhythm_and_sound import plan_five_axis_rhythm_timeline
from agent360.eval_v2.director_benchmarks import build_e01_e16_positive_negative_corpus
from agent360.jobs import JobManifest, OutputTarget
from agent360.mixed_pipeline import _build_virtual_camera_from_candidate, execute_mixed_edit
from agent360.qa import (
    evaluate_film_critic_l4,
    inject_post_render_findings_into_candidates,
    verify_rendered_mp4_pixels,
    verify_rendered_sequence_pixels,
)
from agent360.qa.incremental import IncrementalRenderDAG
from agent360.revision_engine import apply_semantic_revision, parse_revision_instruction
from agent360.runtime import JobService
from agent360.understanding.shot_selection import measure_clip_complexity_and_motion_energy
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe
from agent360.web_app import create_server
from uep.color import compute_cross_shot_color_match
from uep.editing import assemble_reel, validate_reel
from uep.media import EquirectangularSphericalStream
from uep.project import RenderRecipe, model_sha256, sha256_file
from uep.projection import apply_projection_override, detect_projection
from uep.reproject import clear_reprojection_caches, direction_field, render_projection, reprojection_cache_stats
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler
from uep.stream_render import SpeedCurve, render_stream_shot
from uep.synthetic import create_synthetic_video


def _write_wav(path: Path, duration_s: float = 2.0, freq_hz: float = 330.0, amp: int = 12000) -> Path:
    sr = 16000
    n = int(round(sr * duration_s))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        buf = bytearray()
        for i in range(n):
            v = int(amp * math.sin(2.0 * math.pi * freq_hz * (i / sr)))
            buf.extend(struct.pack("<h", v))
        wf.writeframes(bytes(buf))
    return path


def _mux_audio_into_mp4(video_mp4: Path, wav_path: Path, out_mp4: Path) -> Path:
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(video_mp4),
            "-i",
            str(wav_path),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-shortest",
            str(out_mp4),
        ],
        check=True,
    )
    return out_mp4


def test_p1_4_reprojection_stationary_lut_cache_and_pixel_accuracy() -> None:
    clear_reprojection_caches()
    erp = direction_field(512, 256)
    q = quaternion_from_euler(yaw_rad=0.35, pitch_rad=-0.1).tolist()

    frames = [
        render_projection(erp, 192, 108, math.radians(100.0), q, projection="panini")
        for _ in range(15)
    ]
    stats = reprojection_cache_stats()
    assert stats["lut_cache_misses"] == 1
    assert stats["lut_cache_hits"] == 14
    assert frames[0].shape == (108, 192, 3)
    assert np.array_equal(frames[0], frames[-1])


def test_p0_2_speed_ramp_preserves_audio_and_six_layer_reel_mixing(tmp_path: Path) -> None:
    raw_mp4 = tmp_path / "raw_sphere.mp4"
    create_synthetic_video(raw_mp4, width=128, height=64, frame_rate=10, duration_ns=1_000_000_000)
    wav_p = _write_wav(tmp_path / "tone.wav", duration_s=1.5)
    src_with_audio = _mux_audio_into_mp4(raw_mp4, wav_p, tmp_path / "sphere_audio.mp4")

    cam = VirtualCamera(
        camera_id="cam_slow_audio",
        projection="panini",
        keyframes=[
            VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1.0, 0.0, 0.0, 0.0], hfov_rad=math.radians(95.0), easing="hold"),
            VirtualCameraKeyframe(media_time_ns=800_000_000, quaternion_wxyz=[1.0, 0.0, 0.0, 0.0], hfov_rad=math.radians(95.0), easing="hold"),
        ],
    )
    rec = RenderRecipe(
        recipe_id="rec_slow_audio",
        asset_id="a1",
        asset_sha256=sha256_file(src_with_audio),
        camera_id=cam.camera_id,
        virtual_camera_sha256=model_sha256(cam),
        source_range_ns=(0, 800_000_000),
        output_width=96,
        output_height=54,
        frame_rate_num=10,
        frame_rate_den=1,
        codec="libx264",
        backend="uep_stream",
        backend_version="1.23.0",
    )
    out_slow = tmp_path / "slow_out.mp4"
    with EquirectangularSphericalStream(src_with_audio) as stream:
        render_stream_shot(stream, cam, rec, out_slow, speed_curve=SpeedCurve.constant(0.5))

    sidecar = json.loads(out_slow.with_suffix(".mp4.json").read_text(encoding="utf-8"))
    assert sidecar["audio"] == "RETIMED_ATEMPO_AAC"

    # Assemble a 2-shot reel and mix 6-layer sound + BGM bed while keeping frame-accurate A/V sync
    corpus = build_e01_e16_positive_negative_corpus()["E01"]
    rhy_plan, _ = plan_five_axis_rhythm_timeline(corpus["pool"][:2], corpus["brief"])
    shot_dicts = [
        {"shot_id": "s1", "output": str(src_with_audio), "quality": {"video_duration_ns": 1_000_000_000}},
        {"shot_id": "s2", "output": str(src_with_audio), "quality": {"video_duration_ns": 1_000_000_000}},
    ]
    reel_path = tmp_path / "highlight_reel.mp4"
    reel = assemble_reel(shot_dicts, reel_path)
    bgm_wav = _write_wav(tmp_path / "bgm.wav", duration_s=3.0, freq_hz=220.0, amp=8000)
    mix_res = mux_six_layer_sound_into_reel(
        reel.output_path,
        shot_dicts,
        rhythm_sound_plan=rhy_plan,
        music_bed_path=bgm_wav,
    )
    assert mix_res["status"] == "MIXED"
    assert mix_res["has_music_bed"] is True
    assert mix_res["av_duration_delta_ns"] is not None and mix_res["av_duration_delta_ns"] <= 100_000_000


def test_p0_3_post_render_pixel_verifier_catches_black_frames_and_vetoes_critic(tmp_path: Path) -> None:
    good_mp4 = tmp_path / "good.mp4"
    create_synthetic_video(good_mp4, width=160, height=80, frame_rate=10, duration_ns=800_000_000)
    good_rep = verify_rendered_mp4_pixels(good_mp4, shot_id="good_1")
    assert good_rep.verdict == "PASS"
    assert good_rep.technical_hard_error is False

    # Generate an all-black corrupt MP4 via FFmpeg lavfi color=black
    black_mp4 = tmp_path / "black.mp4"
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
            "color=c=black:s=128x72:r=10:d=0.6",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(black_mp4),
        ],
        check=True,
    )
    seq_rep = verify_rendered_sequence_pixels([{"shot_id": "pool_peak", "output": str(black_mp4)}])
    assert seq_rep.verdict == "FAIL"
    assert seq_rep.has_technical_hard_error is True

    corpus = build_e01_e16_positive_negative_corpus()["E01"]
    cands = inject_post_render_findings_into_candidates([corpus["pool"][2]], seq_rep)
    assert "corrupt_black_frames" in cands[0].risk_flags
    fc = evaluate_film_critic_l4(cands, corpus["brief"], has_technical_hard_error=seq_rep.has_technical_hard_error)
    assert fc.verdict == "FAIL"
    assert fc.mos9.hard_fail_veto is True


def test_p0_1_virtual_camera_fidelity_and_mixed_pipeline_director_integration(tmp_path: Path) -> None:
    corpus = build_e01_e16_positive_negative_corpus()["E01"]
    cand = corpus["pool"][0]
    assert isinstance(cand.framing_recipe, ViewpointRecipe)
    assert isinstance(cand.motion_recipe, QuaternionTrajectory)
    custom_cand = cand.model_copy(
        update={
            "framing_recipe": cand.framing_recipe.model_copy(update={"projection_mode": "panini", "hfov_deg": 102.0}),
            "motion_recipe": cand.motion_recipe.model_copy(
                update={
                    "reference_frame": "direction_lock",
                    "keyframes": [
                        QuaternionKeyframe(media_time_ns=0, quaternion_wxyz=(1.0, 0.0, 0.0, 0.0), hfov_deg=102.0, easing="hold"),
                        QuaternionKeyframe(media_time_ns=2_000_000_000, quaternion_wxyz=(0.98, 0.0, 0.19, 0.0), hfov_deg=92.0, easing="ease_in_out"),
                        QuaternionKeyframe(media_time_ns=4_000_000_000, quaternion_wxyz=(0.95, 0.0, 0.31, 0.0), hfov_deg=88.0, easing="hold"),
                    ],
                }
            ),
        }
    )
    vcam = _build_virtual_camera_from_candidate("shot_fidelity", custom_cand, "16:9", 0, 4_000_000_000)
    assert vcam.projection == "panini"
    assert vcam.reference_frame == "direction_lock"
    assert vcam.fov_interpolation == "eased"
    assert [k.easing for k in vcam.keyframes] == ["hold", "ease_in_out", "hold"]

    # Run real mixed_pipeline execution with 1 flat 16:9 clip + 1 spherical 2:1 clip
    media_dir = tmp_path / "mixed_in"
    media_dir.mkdir()
    flat_mp4 = media_dir / "flat_clip.mp4"
    sph_mp4 = media_dir / "sphere_clip.mp4"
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
            "testsrc2=s=160x90:r=10:d=2.0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=2.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(flat_mp4),
        ],
        check=True,
    )
    create_synthetic_video(sph_mp4, width=256, height=128, frame_rate=10, duration_ns=2_000_000_000)

    job = JobManifest(
        job_id="job_mixed_v123",
        source_directory=str(media_dir),
        task="制作周末旅行混合成片",
        preferences={
            "projection_overrides": json.dumps(
                {
                    "flat_clip.mp4": {"projection_type": "RECTILINEAR", "reason": "test flat"},
                    "sphere_clip.mp4": {"projection_type": "EQUIRECTANGULAR", "reason": "test 360"},
                }
            )
        },
        output=OutputTarget(aspect_ratio="16:9", target_duration_seconds=6, include_uep=False),
    )
    ws = tmp_path / "ws_mixed"
    # Patch route_assets via explicit projection overrides if needed; route_assets falls back to is_equirectangular_video
    # Inject spherical metadata tag or monkeypatch is_equirectangular_video for synthetic 2:1 test clip
    import agent360.mixed_pipeline as mp_mod

    orig_eq = mp_mod.is_equirectangular_video
    mp_mod.is_equirectangular_video = lambda p: Path(p).name == "sphere_clip.mp4"
    try:
        res = execute_mixed_edit(job, ws, lambda: False, lambda *a: None)
    finally:
        mp_mod.is_equirectangular_video = orig_eq

    assert res["status"] in ("DELIVERED", "PARTIAL")
    for expected_json in (
        "creative_brief.json",
        "shot_group_plan.json",
        "rhythm_sound_plan.json",
        "pixel_verification.json",
        "film_critic_report.json",
        "color_match_plan.json",
    ):
        assert (ws / "renders" / expected_json).is_file(), f"Missing {expected_json}"
    assert (ws / "creative_project.json").is_file()
    assert (ws / "creative_project.json").read_text(encoding="utf-8")


def test_p1_5_conversational_local_director_revise_task(tmp_path: Path) -> None:
    p1 = parse_revision_instruction("第2个镜头不要跟着我，转过去看看海")
    assert p1.target_shot_ordinal == 2
    assert p1.yaw_delta_deg is None
    assert p1.environment_query == "sea"
    assert p1.requires_spatial_evidence is True
    assert p1.viewpoint_role == "environment_view"

    p2 = parse_revision_instruction("这个运镜很好，但是转得太快，多停一会儿，延长2秒")
    assert p2.motion_adjustment == "slow_down_motion"
    assert p2.shot_duration_delta_sec == 2.0
    assert p2.target_duration_seconds is None  # NOT misinterpreted as 2s global total duration!

    p3 = parse_revision_instruction("前面太平了，增加一点节奏，换成两短一长，别用花哨的转场，别用小行星")
    assert p3.pace == "fast"
    assert p3.rhythm_formula_override == "two_short_one_long"
    assert p3.disable_tiny_planet is True
    assert p3.minimal_transitions is True

    # Surgical single-shot revision leaves sibling shots in reused_shot_ids!
    pool = list(build_e01_e16_positive_negative_corpus()["E01"]["pool"][:3])
    cfg = {"aspect_ratio": "16:9"}
    dag = IncrementalRenderDAG()
    for s in pool:
        output = tmp_path / f"{s.shot_id}.mp4"
        output.write_bytes(f"rendered {s.shot_id}".encode())
        dag.mark_rendered(s, str(output), output_config=cfg)
    prior_nodes = dag._prior
    rev_out = apply_semantic_revision(
        workspace=tmp_path / "rev_ws",
        instruction="第2个镜头不要跟着我，转过去看看海",
        candidate_pool=pool,
        prior_render_nodes=prior_nodes,
        base_output_config=cfg,
        spatial_evidence={
            pool[1].event_id: {
                "sea": {"yaw_deg": pool[1].framing_recipe.yaw_deg + 75.0, "evidence_refs": ["observed_sea"]}
            }
        },
    )
    assert rev_out["rework_outcome"] == "SURGICAL_LOCAL_APPLIED"
    assert pool[1].shot_id in rev_out["dirty_shot_ids"]
    assert pool[0].shot_id in rev_out["reused_shot_ids"]
    assert pool[2].shot_id in rev_out["reused_shot_ids"]


def test_p1_6_p1_7_p2_8_nadir_guard_dynamics_color_match_mcp_and_web(tmp_path: Path) -> None:
    # P1-6: Nadir selfie-stick guard clamps steep downward -54 deg pitch to >= -42 deg
    fov_res = optimize_fov_and_framing(
        [{"yaw_deg": 10.0, "pitch_deg": -54.0, "angular_radius_rad": 0.08}],
        subject_is_human=True,
    )
    assert fov_res["pitch_deg"] >= NADIR_SAFE_MIN_PITCH_DEG
    assert fov_res["nadir_guarded"] is True

    vid = tmp_path / "dyn.mp4"
    create_synthetic_video(vid, width=160, height=80, frame_rate=10, duration_ns=1_000_000_000)
    dyn = measure_clip_complexity_and_motion_energy(vid, 0, 1_000_000_000)
    assert 0.05 <= dyn["information_complexity"] <= 1.0
    assert 0.02 <= dyn["motion_energy"] <= 1.0

    # P2-8: Cross-shot color & luma match between dark warm shot & bright cool shot
    dark_warm = np.zeros((32, 32, 3), dtype=np.uint8)
    dark_warm[..., 0], dark_warm[..., 1], dark_warm[..., 2] = 90, 55, 40
    bright_cool = np.zeros((32, 32, 3), dtype=np.uint8)
    bright_cool[..., 0], bright_cool[..., 1], bright_cool[..., 2] = 150, 175, 220
    normal_mid = np.full((32, 32, 3), 128, dtype=np.uint8)
    cm = compute_cross_shot_color_match({"s_dark": dark_warm, "s_mid": normal_mid, "s_bright": bright_cool})
    assert cm["s_dark"]["brightness_shift"] > 0
    assert cm["s_bright"]["brightness_shift"] < 0
    assert "eq=brightness=" in cm["s_dark"]["ffmpeg_vf"]

    # P1-7: MCP tools & Web routes
    v_mcp = mcp_server.preview_director_variants(duration_seconds=30)
    assert v_mcp["variant_count"] == 5
    sk_mcp = mcp_server.list_editing_skills(category="sequencing", context_tags="stylized_contrast")
    assert sk_mcp["total_catalog_skills"] == 31
    fv_mcp = mcp_server.record_freeview_trajectory(
        "shot_fv1",
        [
            {"media_time_ns": 0, "yaw_deg": 0.0, "pitch_deg": 0.0, "hfov_deg": 90.0},
            {"media_time_ns": 500_000_000, "yaw_deg": 25.0, "pitch_deg": 4.0, "hfov_deg": 85.0},
        ],
    )
    assert fv_mcp["keyframe_count"] == 2

    service = JobService(tmp_path / "web_rt", lambda *a: {"status": "DELIVERED", "artifacts": [], "receipt_refs": []})
    srv = create_server("127.0.0.1", 0, tmp_path / "web_rt", service=service)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        with urllib.request.urlopen(f"{base}/api/editing-skills", timeout=10) as resp:
            assert resp.status == 200
            assert json.loads(resp.read().decode("utf-8"))["total_skills"] == 31
    finally:
        srv.shutdown()
        srv.server_close()
