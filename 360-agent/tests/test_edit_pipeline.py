import json
from fractions import Fraction
from pathlib import Path

import opentimelineio as otio
import pytest

from agent360.jobs import JobManifest, OutputTarget
from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, SpatialGraph
from uep.ingest import SourceAsset
from uep.project import UEPProject, sha256_file
from uep.synthetic import create_synthetic_video


def _graph(source=None, with_subject=True):
    objects = []
    if with_subject:
        observations = [
            Observation(
                observation_id=f"obs_{index}",
                media_time_ns=index * 200_000_000,
                direction_xyz=[0, 0, 1] if index % 2 == 0 else [1, 0, 0],
                observation_type="DETECTION",
                status="OBSERVED",
                provenance={"source": "fixture", "analysis_recipe_version": "v1"},
            )
            for index in range(6)
        ]
        objects = [
            ObjectNode(
                object_id="person_001",
                tracks=[ObjectTrack(track_id="track_001", observations=observations)],
            )
        ]
    return SpatialGraph(
        graph_id="graph_001",
        graph_revision=1,
        asset_id="asset_001",
        source_asset_hash=sha256_file(source) if source else "a" * 64,
        source_uri=source.as_uri() if source else None,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
        objects=objects,
    )


def test_candidate_plans_use_candidate_range_instead_of_entire_track():
    from agent360.spatial.planning import generate_viewpoint_candidates

    candidates = generate_viewpoint_candidates(
        _graph(),
        "person_001",
        source_range_ns=(400_000_000, 600_000_000),
        candidate_id="candidate_0007",
    )

    assert len(candidates) == 3
    assert {candidate.plan.source_range_ns for candidate in candidates} == {
        (400_000_000, 600_000_000)
    }
    assert {candidate.plan.candidate_id for candidate in candidates} == {"candidate_0007"}
    assert all(candidate.plan.status == "INFERRED" for candidate in candidates)
    assert all(not candidate.selected for candidate in candidates)


def test_no_subject_uses_unknown_candidate_scene_anchor():
    from agent360.spatial.planning import compile_camera_trajectory, generate_viewpoint_candidates

    graph = _graph(with_subject=False)
    candidates = generate_viewpoint_candidates(
        graph,
        "scene_anchor",
        source_range_ns=(200_000_000, 600_000_000),
        candidate_id="candidate_scene",
    )

    assert not graph.objects
    for candidate in candidates:
        plan = candidate.plan
        assert plan.target_subject == "scene_anchor"
        assert plan.anchor_type == "scene_anchor"
        assert plan.anchor_status == "UNKNOWN"
        assert plan.anchor_provenance == "candidate_anchor"
        camera = compile_camera_trajectory(plan, graph)
        assert camera.keyframes
        assert camera.stabilization_ref is None


def test_recipe_clamps_to_complete_frames_and_records_target_trim(tmp_path):
    from agent360.spatial.planning import ShotIntent, build_shot_plan, compile_camera_trajectory
    from agent360.spatial.render import build_render_recipe_for_plan

    graph = _graph(with_subject=False)
    plan = build_shot_plan(
        graph,
        ShotIntent(target_subject="scene_anchor", camera_action="Static"),
        source_range_ns=(40_000_000, 4_000_000_000),
        candidate_id="candidate_trim",
        target_duration_ns=1_000_000_000,
    )
    camera = compile_camera_trajectory(plan, graph)
    source = tmp_path / "sphere.mp4"
    source.write_bytes(b"fixture")

    recipe = build_render_recipe_for_plan(
        plan,
        camera,
        source,
        "a" * 64,
        source_duration_ns=1_010_000_000,
        frame_rate=Fraction(25),
    )

    assert plan.source_range_ns == (40_000_000, 1_040_000_000)
    assert plan.requested_source_range_ns == (40_000_000, 4_000_000_000)
    assert recipe.rendered_range_ns[1] <= 1_010_000_000
    assert recipe.rendered_range_ns[1] == 1_000_000_000
    assert recipe.rendered_duration_ns % 40_000_000 == 0
    assert recipe.source_revisions["downstream_trim_applied"] == "true"
    assert recipe.source_revisions["frame_tail_clamped"] == "true"


def _selected_project(tmp_path, source_range_ns=(0, 600_000_000), with_subject=False):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(
        source,
        width=128,
        height=64,
        frame_rate=25,
        duration_ns=1_000_000_000,
        cut_frame_index=12,
    )
    graph = _graph(source, with_subject=with_subject)
    project = UEPProject.create(tmp_path / "selected.uep", "Selected")
    project.save_extension(
        "org.ovolab.vidovo",
        "spatial_graph_r1",
        graph.model_dump(mode="json", by_alias=True),
    )
    from agent360.spatial.planning import generate_viewpoint_candidates

    candidates = generate_viewpoint_candidates(
        graph,
        "person_001" if with_subject else "scene_anchor",
        aspect_ratio="16:9",
        source_range_ns=source_range_ns,
        candidate_id="candidate_real",
    )
    candidates = [
        candidate.model_copy(update={"selected": candidate.plan.camera_action == "Follow"})
        for candidate in candidates
    ]
    project.save_extension(
        "org.ovolab.vidovo",
        "shot_plans",
        {
            "schema": "org.ovolab.vidovo.shot-plan-set/1",
            "graph_document_id": "spatial_graph_r1",
            "candidates": [
                candidate.model_dump(mode="json", by_alias=True) for candidate in candidates
            ],
        },
    )
    return project, source


def test_real_stream_render_registers_complete_project_and_is_idempotent(tmp_path):
    from agent360.spatial.workflows import render_selected_project_shots

    project, source = _selected_project(tmp_path)
    result = render_selected_project_shots(
        project,
        tmp_path / "renders",
        include_nle=True,
    )

    assert result["status"] == "DELIVERED"
    assert len(result["shots"]) == 1
    shot = result["shots"][0]
    assert {
        "candidate_id",
        "clip_instance_id",
        "spherical_source",
        "camera",
        "recipe",
        "output",
        "sha256",
        "quality",
    } <= set(shot)
    assert shot["candidate_id"] == "candidate_real"
    assert shot["plan"]["anchor_type"] == "scene_anchor"
    assert shot["plan"]["anchor_status"] == "UNKNOWN"
    assert shot["plan"]["anchor_provenance"] == "candidate_anchor"
    assert shot["spherical_source"] == str(source.resolve())
    assert shot["quality"]["status"] == "PASS"
    assert shot["quality"]["technical"]["status"] == "PASS"
    assert shot["quality"]["visual"]["gate"] == "visual_parity"
    assert shot["quality"]["visual"]["status"] == "PASS"
    assert shot["quality"]["visual"]["mean_absolute_error"] <= 20.0
    assert shot["quality"]["perceptual"]["status"] == "PASS"
    assert shot["quality"]["perceptual"]["motion"]["status"] == "PASS"
    assert shot["quality"]["perceptual"]["completeness"]["status"] == "PASS"
    assert shot["quality"]["perceptual"]["sharpness"]["minimum"] >= 0.5
    assert result["proof"]["gates"]["perceptual_qa"] == "PASS"
    assert result["proof"]["gates"]["editorial_qa"] == "UNCHECKED"
    sidecar = json.loads(Path(shot["output"]).with_suffix(".mp4.json").read_text())
    assert sidecar["perceptual_qa"] == shot["quality"]["perceptual"]
    assert (project.path / "receipts" / "proof_bundle.json").is_file()
    assert (project.path / "timelines" / "main.otio").is_file()
    assert (tmp_path / "renders" / "exports" / "timeline_resolve.otio").is_file()
    timeline = otio.adapters.read_from_file(str(project.path / "timelines" / "main.otio"))
    assert len(list(timeline.find_clips())) == 1

    before = project.path.joinpath("bindings", "shot_media_map.json").read_text()
    repeated = render_selected_project_shots(project, tmp_path / "renders")
    assert repeated["status"] == "DELIVERED"
    assert repeated["shots"][0]["output"] == shot["output"]
    assert project.path.joinpath("bindings", "shot_media_map.json").read_text() == before
    assert len(project.assets()) == 1
    assert len(project.representations()) == 1
    assert len(project.shots()) == 1


def test_visual_failure_is_not_delivered(tmp_path, monkeypatch):
    from agent360.spatial.workflows import render_selected_project_shots

    project, _ = _selected_project(tmp_path)
    monkeypatch.setattr(
        "agent360.spatial.workflows.validate_stream_render",
        lambda *args: {"gate": "visual_parity", "status": "FAIL", "error": "injected"},
    )

    result = render_selected_project_shots(project, tmp_path / "renders")

    assert result["status"] == "PARTIAL"
    assert result["shots"][0]["quality"]["technical"]["status"] == "PASS"
    assert result["shots"][0]["quality"]["visual"]["status"] == "FAIL"

    from agent360.job_executor import finalize_delivery

    delivery = finalize_delivery(
        JobManifest(job_id="job_visual_failure", source_directory=str(tmp_path), task="edit"),
        tmp_path / "delivery",
        result["shots"],
        [],
        project=project,
        render_result=result,
    )
    assert delivery["status"] == "PARTIAL"
    assert not (tmp_path / "delivery" / "review.html").exists()
    receipt = json.loads((tmp_path / "delivery" / "delivery.json").read_text())
    assert receipt["status"] == "FAIL"
    assert receipt["shot_count"] == 0


def test_real_render_perceptual_constraint_failure_blocks_delivery(tmp_path):
    from agent360.spatial.workflows import render_selected_project_shots

    project, _ = _selected_project(tmp_path, with_subject=True)
    payload = project.read_extension("org.ovolab.vidovo", "shot_plans")
    selected = next(candidate for candidate in payload["candidates"] if candidate["selected"])
    selected["plan"]["quality_constraints"]["max_angular_speed_rad_s"] = 0.5
    project.save_extension("org.ovolab.vidovo", "shot_plans", payload)

    result = render_selected_project_shots(project, tmp_path / "renders")

    assert result["status"] == "PARTIAL"
    assert result["shots"][0]["quality"]["technical"]["status"] == "PASS"
    assert result["shots"][0]["quality"]["visual"]["status"] == "PASS"
    assert result["shots"][0]["quality"]["perceptual"]["status"] == "FAIL"
    assert result["shots"][0]["quality"]["perceptual"]["delivery_blocking"]
    assert result["proof"]["gates"]["perceptual_qa"] == "FAIL"
    assert result["proof"]["render_status"] == "PARTIAL"


def _raw_asset(source, asset_id="asset_001", brand="dji"):
    return SourceAsset(
        asset_id=asset_id,
        brand=brand,
        source_format="osv" if brand == "dji" else "insv",
        source_uris=[source.as_uri()],
        size_bytes=source.stat().st_size,
    )


def test_default_edit_runs_real_spatial_pipeline_without_legacy(tmp_path, monkeypatch):
    from agent360.job_executor import execute_edit_job

    raw = tmp_path / "source.osv"
    raw.write_bytes(b"raw")
    workspace = tmp_path / "workspace"
    sphere = tmp_path / "continuous-sphere.mp4"
    create_synthetic_video(
        sphere,
        width=128,
        height=64,
        frame_rate=5,
        duration_ns=1_000_000_000,
        cut_frame_index=2,
    )
    asset = _raw_asset(raw)
    monkeypatch.setattr("agent360.job_executor.discover_media", lambda path: [asset])
    monkeypatch.setattr(
        "agent360.job_executor.process_raw_asset",
        lambda *args, **kwargs: {"sphere": str(sphere), "source_sha256": "a" * 64},
    )
    monkeypatch.setattr("agent360.job_executor._sensors_for_asset", lambda *args: object())
    monkeypatch.setattr("agent360.job_executor.motion_candidates", lambda sensors: [])
    monkeypatch.setattr("agent360.job_executor.merge_candidate_events", lambda values: values)

    def fail_legacy(*args, **kwargs):
        raise AssertionError("legacy planning/rendering must not be called")

    monkeypatch.setattr("uep.editing.build_shot_plan", fail_legacy)
    monkeypatch.setattr("uep.editing.render_shot", fail_legacy)
    monkeypatch.setattr("agent360.job_executor.viewpoint_candidates", fail_legacy, raising=False)
    job = JobManifest(
        job_id="job_spatial",
        source_directory=str(tmp_path),
        task="Static highlight",
        preferences={"max_shots": "1"},
        output=OutputTarget(include_uep=False),
    )

    result = execute_edit_job(job, workspace, lambda: False, lambda *args: None)

    assert result["status"] == "DELIVERED"
    project_path = workspace / "project.uep"
    assert job.stage_refs["project_path"] == str(project_path)
    assert job.stage_refs["stage_trace"].endswith("stage_trace.json")
    stage_trace = json.loads(Path(job.stage_refs["stage_trace"]).read_text())
    assert stage_trace["entries"]
    assert stage_trace["entries"][0]["stage"] == "ANALYZE"
    assert (project_path / "bindings" / "shot_media_map.json").is_file()
    assert (project_path / "timelines" / "main.otio").is_file()
    proof = json.loads((project_path / "receipts" / "proof_bundle.json").read_text())
    assert proof["gates"]["technical_qa"] == "PASS"
    assert proof["gates"]["visual_parity"] == "PASS"
    assert proof["visual_metrics"][0]["mean_absolute_error"] <= 20.0
    project = UEPProject.open(project_path)
    assert len(project.shots()) == 1
    assert len(project.assets()) == 1
    shot_plan_set = project.read_extension("org.ovolab.vidovo", "shot_plans")
    assert len(shot_plan_set["candidates"]) == 3
    assert sum(candidate["selected"] for candidate in shot_plan_set["candidates"]) == 1
    selected = next(candidate for candidate in shot_plan_set["candidates"] if candidate["selected"])
    assert selected["plan"]["camera_action"] == "Static"
    assert selected["plan"]["status"] == "INFERRED"
    assert selected["intent_match"] == 1.0
    assert shot_plan_set["candidates"][0]["plan"]["camera_action"] == "Static"
    artifact_kinds = {artifact.kind for artifact in result["artifacts"]}
    assert {"candidate_pool", "spatial_graph", "shot_plans", "mp4"} <= artifact_kinds
    assert "uep_project" not in artifact_kinds
    assert "resolve_otio" not in artifact_kinds
    assert (workspace / "highlight_reel.mp4").is_file()


def test_multiple_assets_have_distinct_graph_and_plan_documents(tmp_path, monkeypatch):
    from agent360.edit_pipeline import execute_spatial_edit

    raw = tmp_path / "source.osv"
    raw.write_bytes(b"raw")
    workspace = tmp_path / "workspace"
    sphere = tmp_path / "sphere.mp4"
    create_synthetic_video(
        sphere,
        width=128,
        height=64,
        frame_rate=5,
        duration_ns=1_000_000_000,
    )
    assets = [
        _raw_asset(raw, "asset_one", "dji"),
        _raw_asset(raw, "asset_two", "insta360"),
    ]
    empty_analysis = {
        "status": "DELIVERED",
        "pool": {
            "asset_id": "unused",
            "candidates": [],
            "selected_highlights": [],
        },
        "tracking": {"tracks": []},
        "coverage": {"planned_temporal_coverage": 1.0, "status": "DELIVERED"},
    }
    monkeypatch.setattr("agent360.job_executor.discover_media", lambda path: assets)
    monkeypatch.setattr(
        "agent360.job_executor.process_raw_asset",
        lambda asset, *args, **kwargs: {
            "sphere": str(sphere),
            "source_sha256": "a" * 64,
        },
    )
    monkeypatch.setattr(
        "agent360.job_executor.analyze_spherical_asset",
        lambda *args, **kwargs: empty_analysis,
    )
    monkeypatch.setattr("agent360.job_executor._sensors_for_asset", lambda *args: object())
    monkeypatch.setattr("agent360.job_executor.motion_candidates", lambda sensors: [])
    monkeypatch.setattr("agent360.job_executor.merge_candidate_events", lambda values: values)
    job = JobManifest(job_id="job_multi", source_directory=str(tmp_path), task="edit")

    result = execute_spatial_edit(job, workspace, lambda: False, lambda *args: None)

    assert result["status"] == "PARTIAL"
    project = UEPProject.open(workspace / "project.uep")
    extension_dir = project.path / "extensions" / "org.ovolab.vidovo"
    graph_paths = sorted(extension_dir.glob("spatial_graph_*_r1.json"))
    plan_paths = sorted(extension_dir.glob("shot_plans_*.json"))
    assert len(graph_paths) == 2
    assert len(plan_paths) == 2
    assert len({path.name for path in graph_paths}) == 2
    assert len({path.name for path in plan_paths}) == 2


def test_same_brand_assets_isolate_workspaces_and_use_global_review_ids(tmp_path, monkeypatch):
    from agent360.edit_pipeline import execute_spatial_edit

    raw = tmp_path / "source.osv"
    raw.write_bytes(b"raw")
    sources = []
    for index, cut_frame_index in enumerate((1, 3), start=1):
        source = tmp_path / f"sphere-{index}.mp4"
        create_synthetic_video(
            source,
            width=128,
            height=64,
            frame_rate=5,
            duration_ns=1_000_000_000,
            cut_frame_index=cut_frame_index,
        )
        sources.append(source)
    assets = [
        _raw_asset(raw, "asset_one", "dji"),
        _raw_asset(raw, "asset_two", "dji"),
    ]
    sensor_workspaces = []

    def fake_process(asset, output_directory, **kwargs):
        import shutil

        output_directory.mkdir(parents=True, exist_ok=True)
        source = sources[0] if asset.asset_id == "asset_one" else sources[1]
        sphere = output_directory / f"{asset.asset_id}-sphere.mp4"
        shutil.copy2(source, sphere)
        (output_directory / "workflow-receipt.json").write_text("{}")
        return {"sphere": str(sphere), "source_sha256": "a" * 64}

    monkeypatch.setattr("agent360.job_executor.discover_media", lambda path: assets)
    monkeypatch.setattr("agent360.job_executor.process_raw_asset", fake_process)
    monkeypatch.setattr(
        "agent360.job_executor._sensors_for_asset",
        lambda asset, workspace: sensor_workspaces.append(workspace) or object(),
    )
    monkeypatch.setattr("agent360.job_executor.motion_candidates", lambda sensors: [])
    monkeypatch.setattr("agent360.job_executor.merge_candidate_events", lambda values: values)
    workspace = tmp_path / "workspace"
    job = JobManifest(
        job_id="job_same_brand",
        source_directory=str(tmp_path),
        task="Static highlight",
        preferences={"max_shots": "1"},
        output=OutputTarget(highlight_reel=False),
    )

    result = execute_spatial_edit(job, workspace, lambda: False, lambda *args: None)

    assert result["status"] == "DELIVERED"
    asset_workspaces = [workspace / "assets" / "asset_one_001", workspace / "assets" / "asset_two_002"]
    assert sensor_workspaces == asset_workspaces
    for asset_workspace, asset_id in zip(asset_workspaces, ("asset_one", "asset_two")):
        assert (asset_workspace / f"{asset_id}-sphere.mp4").is_file()
        assert (asset_workspace / "analysis-checkpoint.json").is_file()
        assert (asset_workspace / "candidate_pool.json").is_file()
        assert (asset_workspace / "subject_tracking.json").is_file()
        assert (asset_workspace / "workflow-receipt.json").is_file()
        pool = json.loads((asset_workspace / "candidate_pool.json").read_text())
        selected = pool["selected_highlights"][0]
        assert selected["candidate_id"] == "candidate_0001"
        assert selected["local_candidate_id"] == "candidate_0001"
        assert selected["review_id"] == f"{asset_id}:candidate_0001"

    project = UEPProject.open(workspace / "project.uep")
    assert len(project.shots()) == 2
    assert len(project.assets()) == 2
    assert len({asset.sha256 for asset in project.assets()}) == 2
    from agent360.selection import apply_human_candidate_review

    reviewed = apply_human_candidate_review(
        asset_workspaces[0] / "candidate_pool.json",
        {"asset_one:candidate_0001": "REJECTED"},
    )
    reviewed_candidate = next(
        candidate for candidate in reviewed["candidates"] if candidate["review_id"] == "asset_one:candidate_0001"
    )
    assert reviewed_candidate["review_kind"] == "HUMAN_VERIFIED"
    plans = project.read_extension("org.ovolab.vidovo", "shot_plans")["candidates"]
    selected_plans = [candidate["plan"] for candidate in plans if candidate["selected"]]
    assert {plan["review_id"] for plan in selected_plans} == {
        "asset_one:candidate_0001",
        "asset_two:candidate_0001",
    }
    assert {plan["local_candidate_id"] for plan in selected_plans} == {"candidate_0001"}
    outputs = [project.representations()[shot.representation_id].uri for shot in project.shots()]
    assert len(set(outputs)) == 2


def test_reel_trims_handles_to_match_otio_content_with_and_without_audio(tmp_path):
    import av
    import imageio_ffmpeg
    import numpy as np
    import subprocess

    from agent360.spatial.workflows import render_selected_project_shots
    from uep.editing import assemble_reel

    project, _ = _selected_project(tmp_path, source_range_ns=(200_000_000, 600_000_000))
    rendered = render_selected_project_shots(project, tmp_path / "renders")
    shot = rendered["shots"][0]
    assert shot["recipe"]["handle_before_ns"] == 200_000_000
    assert shot["recipe"]["handle_after_ns"] == 400_000_000

    reel = assemble_reel([shot], tmp_path / "reel.mp4")

    assert reel.duration_ns == 400_000_000
    assert reel.shot_count == 1
    timeline = otio.adapters.read_from_file(str(project.path / "timelines" / "main.otio"))
    clip = timeline.find_clips()[0]
    assert clip.source_range.duration.to_seconds() == 0.4

    def decoded_frames(path):
        with av.open(str(path)) as container:
            return [frame.to_ndarray(format="rgb24") for frame in container.decode(video=0)]

    shot_frames = decoded_frames(shot["output"])
    reel_frames = decoded_frames(reel.output_path)
    assert len(reel_frames) == 10
    mae = np.mean(np.abs(shot_frames[5].astype(float) - reel_frames[0].astype(float)))
    assert mae <= 20.0

    no_audio = tmp_path / "without-audio.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            shot["output"],
            "-an",
            "-c:v",
            "copy",
            str(no_audio),
        ],
        check=True,
    )
    no_audio_reel = assemble_reel(
        [{**shot, "output": str(no_audio)}],
        tmp_path / "without-audio-reel.mp4",
    )
    assert no_audio_reel.duration_ns == 400_000_000
    with av.open(str(no_audio_reel.output_path)) as container:
        assert not container.streams.audio


def _controlled_asset_pipeline(
    tmp_path,
    monkeypatch,
    durations_ns,
    source_duration_ns=1_000_000_000,
    frame_rate=5,
):
    raw = tmp_path / "source.osv"
    raw.write_bytes(b"raw")
    assets = [_raw_asset(raw, f"asset_{index}", "dji") for index in range(len(durations_ns))]
    sources = []
    for index in range(len(durations_ns)):
        source = tmp_path / f"controlled-{index}.mp4"
        create_synthetic_video(
            source,
            width=128,
            height=64,
            frame_rate=frame_rate,
            duration_ns=source_duration_ns,
            cut_frame_index=1,
        )
        sources.append(source)

    def fake_process(asset, output_directory, **kwargs):
        import shutil

        output_directory.mkdir(parents=True, exist_ok=True)
        index = int(asset.asset_id.rsplit("_", 1)[1])
        sphere = output_directory / "sphere.mp4"
        shutil.copy2(sources[index], sphere)
        return {"sphere": str(sphere), "source_sha256": "a" * 64}

    def fake_analysis(source, asset_id, *args, **kwargs):
        index = int(asset_id.rsplit("_", 1)[1])
        ranges = durations_ns[index]
        if isinstance(ranges, int):
            ranges = [(0, ranges)]
        candidates = [
            {
                "candidate_id": f"candidate_{candidate_index:04d}",
                "asset_id": asset_id,
                "source_range_ns": [start_ns, end_ns],
                "event": {"type": "visual_change", "description": "fixture"},
                "subjects": [],
                "signal_strength": 1.0,
                "evidence_refs": [f"candidate_{candidate_index:04d}.jpg"],
                "status": "UNVERIFIED",
            }
            for candidate_index, (start_ns, end_ns) in enumerate(ranges, start=1)
        ]
        return {
            "status": "DELIVERED",
            "pool": {
                "asset_id": asset_id,
                "candidates": candidates,
                "selected_highlights": [],
            },
            "tracking": {"tracks": []},
            "coverage": {"planned_temporal_coverage": 1.0, "status": "DELIVERED"},
        }

    monkeypatch.setattr("agent360.job_executor.discover_media", lambda path: assets)
    monkeypatch.setattr("agent360.job_executor.process_raw_asset", fake_process)
    monkeypatch.setattr("agent360.job_executor.analyze_spherical_asset", fake_analysis)
    monkeypatch.setattr("agent360.job_executor._sensors_for_asset", lambda *args: object())
    monkeypatch.setattr("agent360.job_executor.motion_candidates", lambda sensors: [])
    monkeypatch.setattr("agent360.job_executor.merge_candidate_events", lambda values: values)


def test_target_duration_is_shared_across_assets_without_dropping_shots(tmp_path, monkeypatch):
    from agent360.edit_pipeline import execute_spatial_edit

    _controlled_asset_pipeline(tmp_path, monkeypatch, [800_000_000, 800_000_000])
    workspace = tmp_path / "workspace"
    job = JobManifest(
        job_id="job_shared_target",
        source_directory=str(tmp_path),
        task="Static highlight",
        output=OutputTarget(target_duration_seconds=1),
    )

    result = execute_spatial_edit(job, workspace, lambda: False, lambda *args: None)

    assert result["status"] == "DELIVERED"
    project = UEPProject.open(workspace / "project.uep")
    bindings = project.shots()
    assert len(bindings) == 2
    durations = [shot.source_range_ns[1] - shot.source_range_ns[0] for shot in bindings]
    assert durations == [800_000_000, 200_000_000]
    delivery = json.loads((workspace / "delivery.json").read_text())
    assert delivery["shot_count"] == 2
    assert delivery["reel_duration_ns"] <= 1_000_000_000
    assert delivery["reel_duration_ns"] == sum(durations)


def test_first_candidate_longer_than_target_is_trimmed_not_dropped(tmp_path, monkeypatch):
    from agent360.edit_pipeline import execute_spatial_edit

    _controlled_asset_pipeline(
        tmp_path,
        monkeypatch,
        [2_000_000_000],
        source_duration_ns=2_000_000_000,
    )
    workspace = tmp_path / "workspace"
    job = JobManifest(
        job_id="job_first_too_long",
        source_directory=str(tmp_path),
        task="Static highlight",
        output=OutputTarget(target_duration_seconds=1),
    )

    result = execute_spatial_edit(job, workspace, lambda: False, lambda *args: None)

    assert result["status"] == "DELIVERED"
    project = UEPProject.open(workspace / "project.uep")
    assert len(project.shots()) == 1
    binding = project.shots()[0]
    assert binding.source_range_ns[1] - binding.source_range_ns[0] <= 1_000_000_000
    delivery = json.loads((workspace / "delivery.json").read_text())
    assert delivery["shot_count"] == 1
    assert delivery["reel_duration_ns"] <= 1_000_000_000
    assert delivery["reel_duration_ns"] == binding.source_range_ns[1] - binding.source_range_ns[0]


def test_second_shot_failure_persists_partial_state_before_next_render(tmp_path, monkeypatch):
    import agent360.spatial.workflows as workflows

    project, _ = _selected_project(tmp_path)
    payload = project.read_extension("org.ovolab.vidovo", "shot_plans")
    for candidate in payload["candidates"]:
        candidate["selected"] = True
    project.save_extension("org.ovolab.vidovo", "shot_plans", payload)
    original_render = workflows.render_stream_shot
    calls = 0

    def fail_second(stream, camera, recipe, output):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected second shot failure")
        if calls == 3:
            receipt = json.loads(
                (project.path / "receipts" / "spatial_render_delivery.json").read_text()
            )
            assert receipt["status"] == "PARTIAL"
            assert receipt["shot_count"] == 1
            assert receipt["failed_shot_count"] == 1
            shot_plans = project.read_extension("org.ovolab.vidovo", "shot_plans")
            assert shot_plans["render_status"] == "PARTIAL"
            assert len(shot_plans["shot_results"]) == 2
            proof = json.loads((project.path / "receipts" / "proof_bundle.json").read_text())
            assert proof["render_status"] == "PARTIAL"
            assert proof["gates"]["schema_integrity"] == "UNCHECKED"
            assert proof["gates"]["structural_roundtrip"] == "UNCHECKED"
            assert proof["gates"]["technical_qa"] == "FAIL"
            assert proof["gates"]["visual_parity"] == "FAIL"
            assert len(proof["technical_metrics"]) == 2
            assert len(proof["visual_metrics"]) == 2
        return original_render(stream, camera, recipe, output)

    monkeypatch.setattr(workflows, "render_stream_shot", fail_second)
    result = workflows.render_selected_project_shots(project, tmp_path / "renders")

    assert result["status"] == "PARTIAL"
    assert calls == 3
    assert [shot["render_status"] for shot in result["shots"]] == [
        "RENDERED",
        "FAILED",
        "RENDERED",
    ]
    assert "injected second shot failure" in result["shots"][1]["error"]
    assert len(project.shots()) == 2
    assert len(result["successful_shots"]) == 2
    receipt = json.loads((project.path / "receipts" / "spatial_render_delivery.json").read_text())
    assert receipt["status"] == "PARTIAL"
    assert receipt["shot_count"] == 2
    assert receipt["failed_shot_count"] == 1


@pytest.mark.parametrize("failure_stage", ["render", "visual"])
def test_failed_rerender_preserves_existing_output_and_binding(tmp_path, monkeypatch, failure_stage):
    import agent360.spatial.workflows as workflows

    project, _ = _selected_project(tmp_path)
    output_directory = tmp_path / "renders"
    first = workflows.render_selected_project_shots(project, output_directory)
    old_shot = first["shots"][0]
    old_output = Path(old_shot["output"])
    old_sidecar = old_output.with_suffix(old_output.suffix + ".json")
    old_output_hash = sha256_file(old_output)
    old_sidecar_bytes = old_sidecar.read_bytes()
    old_binding = project.shots()[0].model_dump(mode="json", by_alias=True)
    old_representation = project.representations()[project.shots()[0].representation_id].model_dump(
        mode="json", by_alias=True
    )
    payload = project.read_extension("org.ovolab.vidovo", "shot_plans")
    selected = next(candidate for candidate in payload["candidates"] if candidate["selected"])
    selected["plan"]["handle_after_ns"] = 0
    selected["plan"]["plan_revision"] += 1
    project.save_extension("org.ovolab.vidovo", "shot_plans", payload)
    if failure_stage == "render":
        monkeypatch.setattr(
            workflows,
            "render_stream_shot",
            lambda *args: (_ for _ in ()).throw(RuntimeError("injected rerender failure")),
        )
    else:
        monkeypatch.setattr(
            workflows,
            "validate_stream_render",
            lambda *args: {"gate": "visual_parity", "status": "FAIL", "error": "injected QA failure"},
        )

    second = workflows.render_selected_project_shots(project, output_directory)

    assert second["status"] == "PARTIAL"
    assert second["shots"][0]["render_status"] == "FAILED"
    assert second["shots"][0]["error"]
    assert sha256_file(old_output) == old_output_hash
    assert old_sidecar.read_bytes() == old_sidecar_bytes
    assert project.shots()[0].model_dump(mode="json", by_alias=True) == old_binding
    current_representation = project.representations()[project.shots()[0].representation_id]
    assert current_representation.model_dump(mode="json", by_alias=True) == old_representation
    proof = json.loads((project.path / "receipts" / "proof_bundle.json").read_text())
    assert proof["render_status"] == "PARTIAL"
    receipt = json.loads((project.path / "receipts" / "spatial_render_delivery.json").read_text())
    assert receipt["status"] == "PARTIAL"
    assert not list(output_directory.glob("*.tmp*"))


def test_metadata_commit_failure_rolls_back_new_recipe_and_output(tmp_path, monkeypatch):
    import agent360.spatial.workflows as workflows

    project, _ = _selected_project(tmp_path)
    output_directory = tmp_path / "renders"
    first = workflows.render_selected_project_shots(project, output_directory)
    old_output = Path(first["shots"][0]["output"])
    old_output_hash = sha256_file(old_output)
    old_binding = project.shots()[0].model_dump(mode="json", by_alias=True)
    payload = project.read_extension("org.ovolab.vidovo", "shot_plans")
    selected = next(candidate for candidate in payload["candidates"] if candidate["selected"])
    selected["plan"]["handle_after_ns"] = 0
    selected["plan"]["plan_revision"] += 1
    project.save_extension("org.ovolab.vidovo", "shot_plans", payload)
    original_register = workflows.register_project_shots

    def fail_after_register(project, shots):
        registered = original_register(project, shots)
        raise RuntimeError("injected metadata commit failure")

    monkeypatch.setattr(workflows, "register_project_shots", fail_after_register)
    second = workflows.render_selected_project_shots(project, output_directory)

    assert second["status"] == "PARTIAL"
    assert second["shots"][0]["render_status"] == "FAILED"
    assert "injected metadata commit failure" in second["shots"][0]["error"]
    assert not Path(second["shots"][0]["output"]).exists()
    assert sha256_file(old_output) == old_output_hash
    assert project.shots()[0].model_dump(mode="json", by_alias=True) == old_binding
    assert not list((project.path / "spatial" / "render_recipes").glob("*_r2.json"))
    assert not list(output_directory.glob("*.rollback*"))
    proof = json.loads((project.path / "receipts" / "proof_bundle.json").read_text())
    assert proof["render_status"] == "PARTIAL"


def test_frame_alignment_never_exceeds_target_budget(tmp_path):
    from agent360.spatial.planning import ShotIntent, build_shot_plan, compile_camera_trajectory
    from agent360.spatial.render import build_render_recipe_for_plan, source_range_for_plan

    graph = _graph(with_subject=False)
    plan = build_shot_plan(
        graph,
        ShotIntent(target_subject="scene_anchor", camera_action="Static"),
        source_range_ns=(30_000_000, 1_030_000_000),
        candidate_id="candidate_fractional",
        target_duration_ns=1_000_000_000,
    )
    source_range = source_range_for_plan(plan, 2_000_000_000, Fraction(25))

    assert source_range[1] - source_range[0] <= 1_000_000_000
    assert source_range == (0, 1_000_000_000)

    source = tmp_path / "sphere.mp4"
    source.write_bytes(b"fixture")
    recipe = build_render_recipe_for_plan(
        plan,
        compile_camera_trajectory(plan, graph),
        source,
        "a" * 64,
        2_000_000_000,
        Fraction(25),
    )
    assert recipe.source_range_ns == source_range


@pytest.mark.parametrize("highlight_reel", [True, False])
def test_candidate_budget_is_decremented_after_each_aligned_range(
    tmp_path,
    monkeypatch,
    highlight_reel,
):
    from agent360.edit_pipeline import execute_spatial_edit

    _controlled_asset_pipeline(
        tmp_path,
        monkeypatch,
        [[(30_000_000, 510_000_000), (550_000_000, 1_030_000_000)]],
        source_duration_ns=2_000_000_000,
        frame_rate=25,
    )
    workspace = tmp_path / "workspace"
    job = JobManifest(
        job_id=f"job_candidate_budget_{highlight_reel}",
        source_directory=str(tmp_path),
        task="Static highlight",
        output=OutputTarget(target_duration_seconds=1, highlight_reel=highlight_reel),
    )

    result = execute_spatial_edit(job, workspace, lambda: False, lambda *args: None)

    assert result["status"] == "DELIVERED"
    project = UEPProject.open(workspace / "project.uep")
    durations = [
        shot.source_range_ns[1] - shot.source_range_ns[0]
        for shot in project.shots()
    ]
    assert durations == [520_000_000, 480_000_000]
    assert sum(durations) == 1_000_000_000
    delivery = json.loads((workspace / "delivery.json").read_text())
    assert delivery["shot_count"] == 2
    if highlight_reel:
        assert delivery["reel_duration_ns"] == 1_000_000_000
    else:
        assert delivery["reel_duration_ns"] is None
    plans = project.read_extension("org.ovolab.vidovo", "shot_plans")["candidates"]
    assert all(candidate["budget_status"] == "INCLUDED" for candidate in plans)


def test_remaining_budget_below_one_frame_excludes_candidate_without_rendering(tmp_path, monkeypatch):
    from agent360.edit_pipeline import execute_spatial_edit

    _controlled_asset_pipeline(
        tmp_path,
        monkeypatch,
        [[(0, 990_000_000), (1_000_000_000, 1_010_000_000)]],
        source_duration_ns=2_000_000_000,
        frame_rate=25,
    )
    workspace = tmp_path / "workspace"
    job = JobManifest(
        job_id="job_subframe_budget",
        source_directory=str(tmp_path),
        task="Static highlight",
        output=OutputTarget(target_duration_seconds=1),
    )

    result = execute_spatial_edit(job, workspace, lambda: False, lambda *args: None)

    assert result["status"] == "DELIVERED"
    project = UEPProject.open(workspace / "project.uep")
    assert len(project.shots()) == 1
    assert project.shots()[0].source_range_ns == (0, 1_000_000_000)
    plans = project.read_extension("org.ovolab.vidovo", "shot_plans")["candidates"]
    excluded = [
        candidate
        for candidate in plans
        if candidate["plan"]["local_candidate_id"] == "candidate_0002"
    ]
    assert len(excluded) == 3
    assert all(candidate["budget_status"] == "EXCLUDED" for candidate in excluded)
    assert all(not candidate["selected"] for candidate in excluded)
    assert all("TARGET_BUDGET_EXHAUSTED" in candidate["exclusion_reason"] for candidate in excluded)
    render_receipt = json.loads(
        (project.path / "receipts" / "spatial_render_delivery.json").read_text()
    )
    assert {candidate["plan"]["shot_id"] for candidate in excluded}.isdisjoint(
        render_receipt["shot_ids"]
    )
    delivery = json.loads((workspace / "delivery.json").read_text())
    assert delivery["shot_count"] == 1
    assert delivery["reel_duration_ns"] == 1_000_000_000


def test_perceptual_warning_is_delivered_and_preserved_in_final_receipt(tmp_path, monkeypatch):
    from agent360.job_executor import finalize_delivery
    from agent360.spatial.workflows import render_selected_project_shots

    monkeypatch.setattr("agent360.spatial.critic.compute_sharpness", lambda frame: 0.0)
    project, _ = _selected_project(tmp_path)
    rendered = render_selected_project_shots(project, tmp_path / "renders")

    assert rendered["status"] == "DELIVERED"
    assert rendered["shots"][0]["quality"]["status"] == "WARNING"
    assert rendered["proof"]["gates"]["perceptual_qa"] == "WARNING"
    assert rendered["proof"]["perceptual_metrics"][0]["status"] == "WARNING"

    final_workspace = tmp_path / "final"
    final_workspace.mkdir()
    job = JobManifest(
        job_id="job_perceptual_warning",
        source_directory=str(tmp_path),
        task="edit",
        output=OutputTarget(highlight_reel=False),
    )
    delivered = finalize_delivery(
        job,
        final_workspace,
        rendered["shots"],
        [],
        project=project,
        render_result=rendered,
    )
    receipt = json.loads((final_workspace / "delivery.json").read_text())

    assert delivered["status"] == "DELIVERED"
    assert receipt["status"] == "PASS"
    assert receipt["proof_gates"]["perceptual_qa"] == "WARNING"
    assert receipt["perceptual_metrics"][0]["status"] == "WARNING"
    assert receipt["perceptual_warnings"]


def test_rendered_plan_replaces_stale_qa_with_actual_compiled_results(tmp_path):
    from agent360.spatial.workflows import render_selected_project_shots

    project, _ = _selected_project(tmp_path)
    payload = project.read_extension("org.ovolab.vidovo", "shot_plans")
    selected = next(candidate for candidate in payload["candidates"] if candidate["selected"])
    selected["plan"]["constraint_status"] = "UNSATISFIED"
    selected["plan"]["constraint_issues"] = ["stale constraint"]
    selected["plan"]["motion_qa"] = {"status": "FAIL", "max_angular_speed_rad_s": 999.0}
    selected["plan"]["completeness_qa"] = {"status": "FAIL", "min_subject_completeness": 0.0}
    project.save_extension("org.ovolab.vidovo", "shot_plans", payload)

    rendered = render_selected_project_shots(project, tmp_path / "renders")
    shot = rendered["shots"][0]
    sidecar = json.loads(Path(shot["output"]).with_suffix(".mp4.json").read_text())

    assert rendered["status"] == "DELIVERED"
    assert shot["plan"]["constraint_status"] == "SATISFIED"
    assert shot["plan"]["constraint_issues"] == []
    assert shot["plan"]["motion_qa"] == shot["quality"]["perceptual"]["motion"]
    assert shot["plan"]["completeness_qa"] == sidecar["perceptual_qa"]["completeness"]
    assert shot["plan"]["motion_qa"]["max_angular_speed_rad_s"] < 999.0


def test_default_edit_preserves_ranking_constraint_exclusion(tmp_path, monkeypatch):
    from agent360.edit_pipeline import execute_spatial_edit

    raw = tmp_path / "source.osv"
    raw.write_bytes(b"raw")
    sphere = tmp_path / "sphere.mp4"
    create_synthetic_video(
        sphere,
        width=128,
        height=64,
        frame_rate=5,
        duration_ns=1_000_000_000,
    )
    asset = _raw_asset(raw)
    candidate = {
        "candidate_id": "candidate_0001",
        "source_range_ns": [0, 600_000_000],
        "signal_strength": 1.0,
    }
    analysis = {
        "status": "DELIVERED",
        "pool": {
            "asset_id": asset.asset_id,
            "candidates": [candidate],
            "selected_highlights": [candidate],
        },
        "tracking": {
            "tracks": [
                {
                    "subject_id": "person_001",
                    "subject_hint": "person",
                    "detection_count": 1,
                    "observations": [
                        {
                            "media_time_ns": 0,
                            "direction_xyz": [0, 0, 1],
                            "angular_radius_rad": 3.13,
                            "observation_type": "DETECTION",
                        }
                    ],
                }
            ]
        },
        "coverage": {"planned_temporal_coverage": 1.0, "status": "DELIVERED"},
    }
    monkeypatch.setattr("agent360.job_executor.discover_media", lambda path: [asset])
    monkeypatch.setattr(
        "agent360.job_executor.process_raw_asset",
        lambda *args, **kwargs: {"sphere": str(sphere), "source_sha256": "a" * 64},
    )
    monkeypatch.setattr("agent360.job_executor.analyze_spherical_asset", lambda *args, **kwargs: analysis)
    monkeypatch.setattr("agent360.job_executor._sensors_for_asset", lambda *args: object())
    monkeypatch.setattr("agent360.job_executor.motion_candidates", lambda sensors: [])
    monkeypatch.setattr("agent360.job_executor.merge_candidate_events", lambda values: values)
    job = JobManifest(
        job_id="job_constraint_exclusion",
        source_directory=str(tmp_path),
        task="Follow highlight",
        output=OutputTarget(highlight_reel=False),
    )

    result = execute_spatial_edit(job, tmp_path / "workspace", lambda: False, lambda *args: None)

    assert result["status"] == "PARTIAL"
    project = UEPProject.open(tmp_path / "workspace" / "project.uep")
    plans = project.read_extension("org.ovolab.vidovo", "shot_plans")["candidates"]
    assert len(plans) == 3
    assert all(candidate["constraint_status"] == "UNSATISFIED" for candidate in plans)
    assert all(candidate["budget_status"] == "EXCLUDED" for candidate in plans)
    assert all(candidate["exclusion_reason"].startswith("CONSTRAINT_UNSATISFIED:") for candidate in plans)


def test_director_selection_is_authoritative_for_render_order():
    from agent360.director import apply_sequence_selection, direct_shot_sequence
    from agent360.review import plans_to_render
    from agent360.spatial.planning import ShotCandidatePlan, generate_viewpoint_candidates

    graph = _graph()
    ranges = [
        (0, 200_000_000),
        (400_000_000, 600_000_000),
        (800_000_000, 1_000_000_000),
    ]
    groups = []
    for index, source_range in enumerate(ranges):
        candidates = generate_viewpoint_candidates(
            graph,
            "person_001",
            source_range_ns=source_range,
            candidate_id=f"event_{index + 1}",
        )
        for candidate in candidates:
            candidate.constraint_status = "SATISFIED"
        chosen = next(candidate for candidate in candidates if candidate.plan.camera_action == "Follow")
        chosen.selected = True
        groups.append(candidates)

    original_third = next(candidate for candidate in groups[2] if candidate.selected)
    ordered, sequence_plan = direct_shot_sequence(
        groups,
        edit_goal="sports_reel",
        scene="sports",
    )

    assert [cut.source_range_ns for cut in sequence_plan.cuts] == sorted(
        cut.source_range_ns for cut in sequence_plan.cuts
    )
    candidate_dicts = [
        candidate.model_dump(mode="json", by_alias=True)
        for group in groups
        for candidate in group
    ]
    apply_sequence_selection(candidate_dicts, ordered)
    selected_ids = {
        candidate["plan"]["shot_id"] for candidate in candidate_dicts if candidate["selected"]
    }
    assert selected_ids == {candidate.plan.shot_id for candidate in ordered}
    assert not next(
        candidate
        for candidate in candidate_dicts
        if candidate["plan"]["shot_id"] == original_third.plan.shot_id
    )["selected"]

    rendered = plans_to_render(
        [ShotCandidatePlan.model_validate(candidate) for candidate in candidate_dicts],
        sequence_plan,
    )
    assert [candidate.plan.shot_id for candidate in rendered] == [
        cut.shot_id for cut in sequence_plan.cuts
    ]


def _two_subject_graph():
    def observations(prefix, count):
        return [
            Observation(
                observation_id=f"{prefix}_obs_{index}",
                media_time_ns=index * 100_000_000,
                direction_xyz=[0, 0, 1],
                observation_type="DETECTION",
                status="OBSERVED",
                provenance={"source": "fixture", "analysis_recipe_version": "v1"},
            )
            for index in range(count)
        ]

    return SpatialGraph(
        graph_id="graph_two",
        graph_revision=1,
        asset_id="asset_two",
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
        objects=[
            ObjectNode(
                object_id="subject_primary",
                tracks=[ObjectTrack(track_id="track_primary", observations=observations("primary", 2))],
                status="OBSERVED",
            ),
            ObjectNode(
                object_id="subject_secondary",
                tracks=[ObjectTrack(track_id="track_secondary", observations=observations("secondary", 6))],
                status="OBSERVED",
            ),
        ],
    )


def test_target_candidate_prefers_declared_event_subject_order():
    from agent360.edit_pipeline_highlight import _target_for_candidate

    graph = _two_subject_graph()
    target = _target_for_candidate(
        graph,
        {
            "source_range_ns": [0, 600_000_000],
            "editorial": {"subject_ids": ["subject_primary", "subject_secondary"]},
        },
    )

    assert target == "subject_primary"


def test_shot_plan_anchor_status_uses_observed_track():
    from agent360.spatial.planning import ShotIntent, build_shot_plan

    plan = build_shot_plan(
        _two_subject_graph(),
        ShotIntent(target_subject="subject_primary", camera_action="Follow"),
        source_range_ns=(0, 600_000_000),
    )

    assert plan.anchor_status == "OBSERVED"
