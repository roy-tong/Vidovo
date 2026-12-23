import json
from pathlib import Path

import pytest

from agent360.jobs import ArtifactRef, JobManifest, OutputTarget
from agent360.runtime import JobService
from test_edit_pipeline import _controlled_asset_pipeline
from uep.project import UEPProject, sha256_file


NAMESPACE = "org.ovolab.vidovo"


def _initial_edit(
    tmp_path,
    monkeypatch,
    durations_ns,
    source_duration_ns=1_000_000_000,
    frame_rate=5,
    **job_kwargs,
):
    from agent360.edit_pipeline import execute_spatial_edit

    _controlled_asset_pipeline(
        tmp_path,
        monkeypatch,
        durations_ns,
        source_duration_ns=source_duration_ns,
        frame_rate=frame_rate,
    )
    workspace = tmp_path / "workspace"
    job = JobManifest(
        job_id="job_review",
        source_directory=str(tmp_path),
        task="Static highlight",
        preferences={"max_shots": "1"},
        **job_kwargs,
    )
    result = execute_spatial_edit(job, workspace, lambda: False, lambda *args: None)
    assert result["status"] == "DELIVERED"
    job.artifacts = result["artifacts"]
    job.receipt_refs = result["receipt_refs"]
    job.status = "DELIVERED"
    job.current_stage = "DELIVERED"
    return job, workspace


def _project_file_hashes(project_path):
    return {
        str(path.relative_to(project_path)): sha256_file(path)
        for path in project_path.rglob("*")
        if path.is_file()
    }


def test_review_renders_only_new_candidate_and_preserves_v1(tmp_path, monkeypatch):
    from agent360.edit_pipeline import execute_spatial_edit
    from agent360.review_pipeline import apply_candidate_review
    import agent360.spatial.workflows as workflows

    job, workspace = _initial_edit(
        tmp_path,
        monkeypatch,
        [[(0, 400_000_000), (600_000_000, 1_000_000_000)]],
    )
    v1 = workspace / "project.uep"
    v1_hashes = _project_file_hashes(v1)
    v1_reel_hash = sha256_file(workspace / "highlight_reel.mp4")
    v1_delivery = (workspace / "delivery.json").read_bytes()
    v1_pool = workspace / "assets" / "asset_0_001" / "candidate_pool.json"
    v1_pool_bytes = v1_pool.read_bytes()
    original_render = workflows.render_stream_shot
    render_calls = []

    def counted_render(stream, camera, recipe, output):
        render_calls.append(recipe)
        return original_render(stream, camera, recipe, output)

    monkeypatch.setattr(workflows, "render_stream_shot", counted_render)

    result = apply_candidate_review(
        job,
        workspace,
        {"candidate_0001": "REJECTED", "candidate_0002": "SELECTED"},
    )

    assert result["status"] == "DELIVERED", result
    assert result["selected_candidate_ids"] == ["candidate_0002"]
    assert [shot["candidate_id"] for shot in result["shots"]] == ["candidate_0002"]
    assert result["project_version"] == 2
    assert result["reel_sha256"] != v1_reel_hash
    assert len(render_calls) == 1
    assert render_calls[0].source_range_ns == (600_000_000, 1_000_000_000)
    assert _project_file_hashes(v1) == v1_hashes
    assert sha256_file(workspace / "highlight_reel.mp4") == v1_reel_hash
    assert (workspace / "delivery.json").read_bytes() == v1_delivery
    assert v1_pool.read_bytes() == v1_pool_bytes

    v2 = workspace / "versions" / "v2" / "project_v2.uep"
    assert result["project_path"] == str(v2)
    assert job.stage_refs["project_path"] == str(v2)
    assert job.stage_refs["shot_plans"] == str(
        v2 / "extensions" / NAMESPACE / "shot_plans.json"
    )
    v1_plans = UEPProject.open(v1).read_extension(NAMESPACE, "shot_plans")["candidates"]
    assert [value["plan"]["local_candidate_id"] for value in v1_plans if value["selected"]] == [
        "candidate_0001"
    ]
    v2_plans = UEPProject.open(v2).read_extension(NAMESPACE, "shot_plans")["candidates"]
    selected = [value for value in v2_plans if value["selected"]]
    assert len(selected) == 1
    assert selected[0]["plan"]["local_candidate_id"] == "candidate_0002"
    assert selected[0]["plan"]["camera_action"] == "Static"
    assert selected[0]["plan"]["status"] == "HUMAN_VERIFIED"
    assert all(
        not value["selected"]
        for value in v2_plans
        if value["plan"]["local_candidate_id"] == "candidate_0001"
    )
    assert all(
        not value["selected"]
        for value in v2_plans
        if value["plan"]["local_candidate_id"] == "candidate_0002"
        and value["plan"]["camera_action"] != "Static"
    )
    assert len(UEPProject.open(v2).shots()) == 1
    assert all(asset.projection_ref for asset in UEPProject.open(v2).assets())
    assert "candidate_0002" in UEPProject.open(v2).shots()[0].shot_id
    reviewed_pool = json.loads(
        (workspace / "versions" / "v2" / "assets" / "asset_0_001" / "candidate_pool.json").read_text()
    )
    assert [value["candidate_id"] for value in reviewed_pool["selected_highlights"]] == [
        "candidate_0002"
    ]
    pool_extension = UEPProject.open(v2).read_extension(NAMESPACE, "candidate_pool_asset_0_001")
    assert pool_extension == reviewed_pool
    assert job.status == "DELIVERED"
    assert Path(next(a.uri for a in job.artifacts if a.artifact_id == "highlight_reel")) == (
        workspace / "versions" / "v2" / "highlight_reel.mp4"
    )


def test_failed_review_render_keeps_active_job_and_v1_unchanged(tmp_path, monkeypatch):
    from agent360.review_pipeline import apply_candidate_review
    import agent360.spatial.workflows as workflows

    job, workspace = _initial_edit(
        tmp_path,
        monkeypatch,
        [[(0, 400_000_000), (600_000_000, 1_000_000_000)]],
    )
    before_job = job.model_dump(mode="json", by_alias=True)
    v1_hashes = _project_file_hashes(workspace / "project.uep")
    reel_hash = sha256_file(workspace / "highlight_reel.mp4")
    delivery_bytes = (workspace / "delivery.json").read_bytes()
    monkeypatch.setattr(
        workflows,
        "render_stream_shot",
        lambda *args: (_ for _ in ()).throw(RuntimeError("injected review render failure")),
    )

    result = apply_candidate_review(
        job,
        workspace,
        {"candidate_0001": "REJECTED", "candidate_0002": "SELECTED"},
    )

    assert result["status"] == "PARTIAL"
    assert "injected review render failure" in result["error"]
    assert job.model_dump(mode="json", by_alias=True) == before_job
    assert _project_file_hashes(workspace / "project.uep") == v1_hashes
    assert sha256_file(workspace / "highlight_reel.mp4") == reel_hash
    assert (workspace / "delivery.json").read_bytes() == delivery_bytes
    assert (workspace / "versions" / "v2" / "project_v2.uep" / "receipts" / "proof_bundle.json").is_file()
    assert not (workspace / "versions" / "v2" / "highlight_reel.mp4").exists()


def test_multi_asset_global_ids_do_not_change_other_pool_and_reuse_unchanged_shot(
    tmp_path,
    monkeypatch,
):
    from agent360.review_pipeline import apply_candidate_review
    import agent360.spatial.workflows as workflows

    job, workspace = _initial_edit(
        tmp_path,
        monkeypatch,
        [
            [(0, 400_000_000), (600_000_000, 1_000_000_000)],
            [(0, 400_000_000), (600_000_000, 1_000_000_000)],
        ],
    )
    original_render = workflows.render_stream_shot
    render_calls = []

    def counted_render(stream, camera, recipe, output):
        render_calls.append(recipe)
        return original_render(stream, camera, recipe, output)

    monkeypatch.setattr(workflows, "render_stream_shot", counted_render)

    result = apply_candidate_review(
        job,
        workspace,
        {"asset_0:candidate_0001": "REJECTED", "asset_0:candidate_0002": "SELECTED"},
    )

    assert result["status"] == "DELIVERED"
    assert len(render_calls) == 1
    assert len(result["shots"]) == 2
    assert result["reused_shot_ids"] == [
        shot["shot_id"]
        for shot in result["shots"]
        if shot["plan"]["asset_id"] == "asset_1"
    ]
    assert {shot["plan"]["review_id"] for shot in result["shots"]} == {
        "asset_0:candidate_0002",
        "asset_1:candidate_0001",
    }
    untouched_pool = json.loads(
        (
            workspace
            / "versions"
            / "v2"
            / "assets"
            / "asset_1_002"
            / "candidate_pool.json"
        ).read_text()
    )
    assert [value["review_id"] for value in untouched_pool["selected_highlights"]] == [
        "asset_1:candidate_0001"
    ]


def test_repair_forces_only_requested_render_and_preserves_previous_version(tmp_path, monkeypatch):
    from agent360.review_pipeline import apply_candidate_review
    import agent360.spatial.workflows as workflows
    from uep.project import UEPProject

    job, workspace = _initial_edit(
        tmp_path, monkeypatch, [[(0, 400_000_000)], [(0, 400_000_000)]],
    )
    previous = UEPProject.open(Path(job.stage_refs["project_path"]))
    first, second = (binding.shot_id for binding in previous.shots())
    original = workflows.render_stream_shot
    calls = []

    def counted(*args):
        calls.append(args[2])
        return original(*args)

    monkeypatch.setattr(workflows, "render_stream_shot", counted)
    service = JobService(tmp_path / "runtime", executor=None)
    service._write(job)
    with pytest.raises(ValueError, match="no failed shots"):
        service.repair_shots(job.job_id)
    checkpoint = previous.read_extension(NAMESPACE, "shot_plans")
    checkpoint["shot_results"][0]["render_status"] = "FAILED"
    previous.save_extension(NAMESPACE, "shot_plans", checkpoint)
    job.status = "PARTIAL"
    service._write(job)
    before = _project_file_hashes(previous.path)
    result = service.repair_shots(job.job_id)
    assert result["status"] == "DELIVERED"
    assert result["requested_repair_shot_ids"] == [first]
    assert result["reused_shot_ids"] == [second]
    assert len(calls) == 1
    assert _project_file_hashes(previous.path) == before

    job = service.get_job(job.job_id)
    assert not job.stage_refs.get("reviewed")
    service.close()
    active = Path(job.stage_refs["project_path"])
    calls.clear()
    monkeypatch.setattr(workflows, "_reusable_shot", lambda *args: None)
    failed = apply_candidate_review(job, workspace, {}, repair_shot_ids=frozenset({first}))
    assert failed["status"] == "PARTIAL"
    assert len(calls) == 1
    assert Path(job.stage_refs["project_path"]) == active


def test_human_added_candidate_uses_remaining_global_target_budget(tmp_path, monkeypatch):
    from agent360.review_pipeline import apply_candidate_review

    job, workspace = _initial_edit(
        tmp_path,
        monkeypatch,
        [[(0, 800_000_000), (800_000_000, 1_600_000_000)]],
        source_duration_ns=2_000_000_000,
        output=OutputTarget(target_duration_seconds=1),
    )

    result = apply_candidate_review(job, workspace, {"candidate_0002": "SELECTED"})

    assert result["status"] == "DELIVERED"
    assert len(result["shots"]) == 2
    durations = [
        shot["recipe"]["source_range_ns"][1] - shot["recipe"]["source_range_ns"][0]
        for shot in result["shots"]
    ]
    assert durations == [800_000_000, 200_000_000]
    delivery = json.loads(
        (workspace / "versions" / "v2" / "delivery.json").read_text()
    )
    assert delivery["reel_duration_ns"] == 1_000_000_000


def test_discovery_review_is_pool_only_and_does_not_render(tmp_path, monkeypatch):
    def executor(job, workspace, cancelled, report):
        workspace.mkdir(parents=True, exist_ok=True)
        pool = workspace / "candidate_pool.json"
        pool.write_text(json.dumps({
            "schema": "uep.candidate-pool/1",
            "candidates": [{"candidate_id": "candidate_0001", "status": "UNVERIFIED"}],
            "selected_highlights": [],
        }))
        return {
            "status": "DELIVERED",
            "artifacts": [
                ArtifactRef(
                    artifact_id="pool",
                    kind="candidate_pool",
                    uri=str(pool),
                    status="AVAILABLE",
                )
            ],
        }

    def unexpected_review(*args):
        raise AssertionError("discovery review must not enter the edit pipeline")

    monkeypatch.setattr("agent360.review_pipeline.apply_candidate_review", unexpected_review)
    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "discover", mode="discovery")
    service.close()

    result = service.review_candidates(job.job_id, {"candidate_0001": "SELECTED"})

    assert result["render_status"] == "NOT_REQUESTED"
    assert result["candidates"][0]["status"] == "SELECTED"
    assert not (tmp_path / "runtime" / job.job_id / "project.uep").exists()
    assert not (tmp_path / "runtime" / job.job_id / "versions").exists()


NON_DELIVERED_STATUSES = ["QUEUED", "RUNNING", "PARTIAL", "BLOCKED", "FAILED", "CANCELLED"]


@pytest.mark.parametrize("status", NON_DELIVERED_STATUSES)
def test_edit_review_rejects_non_delivered_job_without_side_effects(
    tmp_path,
    monkeypatch,
    status,
):
    from agent360.review_pipeline import apply_candidate_review

    job, workspace = _initial_edit(
        tmp_path,
        monkeypatch,
        [[(0, 400_000_000), (600_000_000, 1_000_000_000)]],
    )
    job.status = status
    before_job = job.model_dump(mode="json", by_alias=True)
    before_files = _project_file_hashes(workspace)

    with pytest.raises(ValueError, match="DELIVERED") as raised:
        apply_candidate_review(job, workspace, {"candidate_0001": "REJECTED"})

    assert status in str(raised.value)
    assert job.model_dump(mode="json", by_alias=True) == before_job
    assert _project_file_hashes(workspace) == before_files
    assert not (workspace / "versions").exists()


@pytest.mark.parametrize("status", NON_DELIVERED_STATUSES)
def test_discovery_review_rejects_non_delivered_job_without_changing_pool(
    tmp_path,
    status,
):
    def executor(job, workspace, cancelled, report):
        workspace.mkdir(parents=True, exist_ok=True)
        pool = workspace / "candidate_pool.json"
        pool.write_text(json.dumps({
            "schema": "uep.candidate-pool/1",
            "candidates": [{"candidate_id": "candidate_0001", "status": "UNVERIFIED"}],
            "selected_highlights": [],
        }))
        return {
            "status": "DELIVERED",
            "artifacts": [
                ArtifactRef(
                    artifact_id="pool",
                    kind="candidate_pool",
                    uri=str(pool),
                    status="AVAILABLE",
                )
            ],
        }

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "discover", mode="discovery")
    service.close()
    service._update(job.job_id, status=status)
    workspace = tmp_path / "runtime" / job.job_id
    before_job = service.get_job(job.job_id).model_dump(mode="json", by_alias=True)
    before_files = _project_file_hashes(workspace)

    with pytest.raises(ValueError, match="DELIVERED") as raised:
        service.review_candidates(job.job_id, {"candidate_0001": "SELECTED"})

    assert status in str(raised.value)
    assert service.get_job(job.job_id).model_dump(mode="json", by_alias=True) == before_job
    assert _project_file_hashes(workspace) == before_files
    assert not (workspace / "versions").exists()


def test_review_nle_exports_are_recorded_by_render_without_finalize_duplicate(
    tmp_path,
    monkeypatch,
):
    import agent360.job_executor as job_executor
    from agent360.review_pipeline import apply_candidate_review
    import agent360.spatial.workflows as workflows

    job, workspace = _initial_edit(
        tmp_path,
        monkeypatch,
        [[(0, 400_000_000), (600_000_000, 1_000_000_000)]],
        frame_rate=25,
        output=OutputTarget(include_uep=True),
    )
    export_calls = []
    render_export = workflows.export_project_delivery
    finalize_export = job_executor.export_project_delivery

    def counted_render_export(project, output_directory):
        export_calls.append(("render", output_directory))
        return render_export(project, output_directory)

    def counted_finalize_export(project, output_directory):
        export_calls.append(("finalize", output_directory))
        return finalize_export(project, output_directory)

    monkeypatch.setattr(workflows, "export_project_delivery", counted_render_export)
    monkeypatch.setattr(job_executor, "export_project_delivery", counted_finalize_export)

    result = apply_candidate_review(
        job,
        workspace,
        {"candidate_0001": "REJECTED", "candidate_0002": "SELECTED"},
    )

    assert result["status"] == "DELIVERED", result
    version_workspace = workspace / "versions" / "v2"
    assert export_calls == [("render", version_workspace / "renders" / "exports")]
    receipt = json.loads(
        (
            version_workspace
            / "project_v2.uep"
            / "receipts"
            / "spatial_render_delivery.json"
        ).read_text()
    )
    assert receipt["include_nle"] is True
    assert set(receipt["exports"]) == {"premiere", "resolve"}
    artifacts = {artifact.artifact_id: artifact for artifact in job.artifacts}
    assert artifacts["premiere_project"].uri == receipt["exports"]["premiere"]
    assert artifacts["resolve_project"].uri == receipt["exports"]["resolve"]
    assert all(Path(path).is_file() for path in receipt["exports"].values())


def test_full_project_validation_runs_once_for_multiple_reused_shots(
    tmp_path,
    monkeypatch,
):
    import agent360.spatial.workflows as workflows
    import agent360.spatial.workflow_checkpoints as workflow_checkpoints
    from test_edit_pipeline import _selected_project

    previous, _ = _selected_project(tmp_path)
    payload = previous.read_extension(NAMESPACE, "shot_plans")
    for candidate in payload["candidates"]:
        candidate["selected"] = True
    previous.save_extension(NAMESPACE, "shot_plans", payload)
    initial = workflows.render_selected_project_shots(previous, tmp_path / "initial-renders")
    assert initial["status"] == "DELIVERED"
    assert len(initial["shots"]) == 3

    project = UEPProject.create(tmp_path / "reused.uep", "Reused shots")
    project.save_extension(
        NAMESPACE,
        "spatial_graph_r1",
        previous.read_extension(NAMESPACE, "spatial_graph_r1"),
    )
    project.save_extension(
        NAMESPACE,
        "shot_plans",
        previous.read_extension(NAMESPACE, "shot_plans"),
    )
    validate = workflow_checkpoints.validate_project
    validation_calls = []

    def counted_validation(project, measured_shots=None):
        validation_calls.append(project.path)
        return validate(project, measured_shots=measured_shots)

    monkeypatch.setattr(workflow_checkpoints, "validate_project", counted_validation)
    monkeypatch.setattr(
        workflows,
        "render_stream_shot",
        lambda *args: (_ for _ in ()).throw(AssertionError("reused shots must not render")),
    )

    result = workflows.render_selected_project_shots(
        project,
        tmp_path / "reused-renders",
        reuse_from_project=previous,
    )

    assert result["status"] == "DELIVERED"
    assert len(result["reused_shot_ids"]) == 3
    assert validation_calls == [project.path]
    assert result["proof"]["gates"]["technical_qa"] == "PASS"
    assert result["proof"]["gates"]["visual_parity"] == "PASS"


def test_review_v2_copies_candidate_contact_sheets_and_links_them(tmp_path, monkeypatch):
    from agent360.review_pipeline import apply_candidate_review

    job, workspace = _initial_edit(
        tmp_path,
        monkeypatch,
        [[(0, 400_000_000), (600_000_000, 1_000_000_000)]],
    )
    v1_pool_dir = workspace / "assets" / "asset_0_001"
    (v1_pool_dir / "candidate_0001.jpg").write_bytes(b"jpg-1")
    (v1_pool_dir / "candidate_0002.jpg").write_bytes(b"jpg-2")

    result = apply_candidate_review(
        job,
        workspace,
        {"candidate_0001": "REJECTED", "candidate_0002": "SELECTED"},
    )

    assert result["status"] == "DELIVERED", result
    v2 = workspace / "versions" / "v2"
    assert (v2 / "assets" / "asset_0_001" / "candidate_0002.jpg").read_bytes() == b"jpg-2"
    review = (v2 / "review.html").read_text(encoding="utf-8")
    assert "assets/asset_0_001/candidate_0002.jpg" in review
    assert "证据缺失" not in review


def test_repair_multiple_failed_shots_from_checkpoint(tmp_path, monkeypatch):
    import agent360.spatial.workflows as workflows

    job, workspace = _initial_edit(
        tmp_path, monkeypatch,
        [[(0, 400_000_000)], [(0, 400_000_000)]],
    )
    project = UEPProject.open(Path(job.stage_refs["project_path"]))
    checkpoint = project.read_extension(NAMESPACE, "shot_plans")
    failed_ids = [row["shot_id"] for row in checkpoint["shot_results"]]
    assert len(failed_ids) == 2
    for row in checkpoint["shot_results"]:
        row["render_status"] = "FAILED"
    project.save_extension(NAMESPACE, "shot_plans", checkpoint)
    job.status = "PARTIAL"
    service = JobService(tmp_path / "runtime", executor=None)
    service._write(job)

    original = workflows.render_stream_shot
    calls = []

    def counted(*args):
        calls.append(args[2])
        return original(*args)

    monkeypatch.setattr(workflows, "render_stream_shot", counted)
    result = service.repair_shots(job.job_id)

    assert result["status"] == "DELIVERED"
    assert sorted(result["requested_repair_shot_ids"]) == sorted(failed_ids)
    assert result["reused_shot_ids"] == []
    assert len(calls) == 2
    service.close()


def test_repair_forced_shot_id_reuses_unchanged_selected_shots(tmp_path, monkeypatch):
    import agent360.spatial.workflows as workflows

    job, workspace = _initial_edit(
        tmp_path, monkeypatch,
        [[(0, 400_000_000)], [(0, 400_000_000)]],
    )
    project = UEPProject.open(Path(job.stage_refs["project_path"]))
    first, second = (binding.shot_id for binding in project.shots())
    service = JobService(tmp_path / "runtime", executor=None)
    service._write(job)

    original = workflows.render_stream_shot
    calls = []

    def counted(*args):
        calls.append(args[2])
        return original(*args)

    monkeypatch.setattr(workflows, "render_stream_shot", counted)
    result = service.repair_shots(job.job_id, [first])

    assert result["status"] == "DELIVERED"
    assert result["requested_repair_shot_ids"] == [first]
    assert result["reused_shot_ids"] == [second]
    assert len(calls) == 1
    service.close()


def test_repair_rejects_unknown_or_unselected_shot_ids(tmp_path, monkeypatch):
    job, workspace = _initial_edit(
        tmp_path, monkeypatch, [[(0, 400_000_000)]],
    )
    service = JobService(tmp_path / "runtime", executor=None)
    service._write(job)

    with pytest.raises(ValueError, match="repair requires selected shot IDs"):
        service.repair_shots(job.job_id, ["missing_shot"])
    service.close()


def test_repair_requires_an_edit_job_with_a_saved_project(tmp_path):
    service = JobService(tmp_path / "runtime", executor=None)
    discovery = JobManifest(
        job_id="job_discovery", source_directory=str(tmp_path), task="discover",
        mode="discovery", status="DELIVERED", current_stage="DELIVERED",
    )
    service._write(discovery)
    with pytest.raises(ValueError, match="requires an edit job with a saved project"):
        service.repair_shots(discovery.job_id)

    queued = JobManifest(
        job_id="job_queued", source_directory=str(tmp_path), task="edit",
        status="QUEUED", current_stage="QUEUED",
    )
    service._write(queued)
    with pytest.raises(ValueError, match="delivered or partial"):
        service.repair_shots(queued.job_id)
    service.close()
