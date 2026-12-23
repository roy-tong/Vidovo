import json
from fractions import Fraction
from types import SimpleNamespace

import pytest

from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, SpatialGraph
from agent360.spatial.planning import generate_viewpoint_candidates
from uep.project import UEPProject, sha256_file


def _candidates():
    observation = Observation(
        observation_id="obs_001",
        media_time_ns=0,
        direction_xyz=[0, 0, 1],
        observation_type="DETECTION",
        status="OBSERVED",
        provenance={"source": "fixture", "analysis_recipe_version": "v1"},
    )
    graph = SpatialGraph(
        graph_id="graph_001",
        graph_revision=1,
        asset_id="asset_001",
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
        objects=[ObjectNode(object_id="person_001", tracks=[ObjectTrack(track_id="track_001", observations=[observation])])],
    )
    return generate_viewpoint_candidates(graph, "person_001")


def test_selection_is_the_only_render_gate():
    from agent360.review import apply_shot_decisions, plans_to_render

    reviewed = apply_shot_decisions(_candidates(), {"shot_follow_person_001_graph_001_r1": "SELECTED"})

    assert len(plans_to_render(reviewed)) == 1
    assert plans_to_render(reviewed)[0].plan.camera_action == "Follow"


def test_targeted_modification_does_not_rebuild_graph_or_other_plans():
    from agent360.review import modify_shot_candidate

    candidates = _candidates()
    modified = modify_shot_candidate(candidates, "shot_follow_person_001_graph_001_r1", {"aspect_ratio": "9:16"})

    target = next(candidate for candidate in modified if candidate.plan.camera_action == "Follow")
    other = next(candidate for candidate in modified if candidate.plan.camera_action == "Static")
    assert target.plan.aspect_ratio == "9:16"
    assert target.plan.plan_revision == 2
    assert target.plan.graph_revision == 1
    assert other.plan.model_dump() == candidates[0].plan.model_dump()


def test_camera_action_change_keeps_project_identity_and_refreshes_display_name():
    from agent360.review import modify_shot_candidate

    candidates = _candidates()
    original = next(candidate for candidate in candidates if candidate.plan.camera_action == "Follow")
    modified = modify_shot_candidate(
        candidates, original.plan.shot_id, {"camera_action": "Static"}
    )

    target = next(candidate for candidate in modified if candidate.plan.shot_id == original.plan.shot_id)
    assert target.plan.camera_action == "Static"
    assert target.plan.display_name == "Static · person_001"
    assert target.plan.plan_revision == original.plan.plan_revision + 1
    assert target.selected is False


@pytest.mark.parametrize(
    "changes",
    [
        {"camera_action": "Lead"},
        {"camera_action": "Sweep"},
        {"aspect_ratio": "4:3"},
        {"handle_before_ns": -1},
        {"handle_after_ns": -1},
    ],
)
def test_project_workflow_rejects_invalid_complete_plan_without_saving(tmp_path, changes):
    from agent360.spatial.workflows import review_project_shot_plans

    candidates = _candidates()
    follow_id = "shot_follow_person_001_graph_001_r1"
    project = UEPProject.create(tmp_path / "planning.uep", "Planning")
    original = {
        "schema": "org.ovolab.vidovo.shot-plan-set/1",
        "graph_document_id": "spatial_graph_r1",
        "candidates": [candidate.model_dump(mode="json", by_alias=True) for candidate in candidates],
        "review_path": str(project.path / "shot-plan-review.html"),
    }
    project.save_extension("org.ovolab.vidovo", "shot_plans", original)

    with pytest.raises(ValueError):
        review_project_shot_plans(project, {}, {follow_id: changes})

    assert project.read_extension("org.ovolab.vidovo", "shot_plans") == original


def test_project_workflow_modification_deselects_and_preserves_other_plans(tmp_path):
    from agent360.spatial.workflows import review_project_shot_plans

    candidates = _candidates()
    follow_id = "shot_follow_person_001_graph_001_r1"
    static_id = "shot_static_person_001_graph_001_r1"
    project = UEPProject.create(tmp_path / "planning.uep", "Planning")
    original = {
        "schema": "org.ovolab.vidovo.shot-plan-set/1",
        "graph_document_id": "spatial_graph_r1",
        "candidates": [candidate.model_dump(mode="json", by_alias=True) for candidate in candidates],
        "review_path": str(project.path / "shot-plan-review.html"),
    }
    project.save_extension("org.ovolab.vidovo", "shot_plans", original)

    reviewed = review_project_shot_plans(
        project,
        {follow_id: "SELECTED"},
        {follow_id: {"aspect_ratio": "9:16"}},
    )

    follow = next(candidate for candidate in reviewed["candidates"] if candidate["plan"]["shot_id"] == follow_id)
    static = next(candidate for candidate in reviewed["candidates"] if candidate["plan"]["shot_id"] == static_id)
    assert follow["plan"]["aspect_ratio"] == "9:16"
    assert follow["plan"]["plan_revision"] == 2
    assert follow["selected"] is True
    assert static["plan"] == original["candidates"][0]["plan"]
    assert static["selected"] is False
    assert reviewed["review_path"] == str(project.path / "shot-plan-review.html")


def test_render_selected_shots_hashes_derived_source_once(tmp_path, monkeypatch):
    from agent360.spatial import workflow_checkpoints, workflows

    source = tmp_path / "sphere.mp4"
    source.write_bytes(b"derived-sphere")
    observation = Observation(
        observation_id="obs_001",
        media_time_ns=0,
        direction_xyz=[0, 0, 1],
        observation_type="DETECTION",
        status="OBSERVED",
        provenance={"source": "fixture", "analysis_recipe_version": "v1"},
    )
    graph = SpatialGraph(
        graph_id="graph_001",
        graph_revision=1,
        asset_id="asset_001",
        source_asset_hash=sha256_file(source),
        source_uri=source.as_uri(),
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
        objects=[ObjectNode(object_id="person_001", tracks=[ObjectTrack(track_id="track_001", observations=[observation])])],
    )
    candidates = generate_viewpoint_candidates(graph, "person_001")
    for candidate in candidates:
        candidate.selected = True
    project = UEPProject.create(tmp_path / "planning.uep", "Planning")
    project.save_extension("org.ovolab.vidovo", "spatial_graph_r1", graph.model_dump(mode="json", by_alias=True))
    project.save_extension("org.ovolab.vidovo", "shot_plans", {
        "schema": "org.ovolab.vidovo.shot-plan-set/1",
        "graph_document_id": "spatial_graph_r1",
        "candidates": [candidate.model_dump(mode="json", by_alias=True) for candidate in candidates],
    })
    hash_calls = []

    def counted_hash(path):
        hash_calls.append(path)
        return sha256_file(path)

    class FakeStream:
        duration_ns = 1_000_000_000
        frame_rate = Fraction(25)
        has_audio = False

        def __init__(self, source):
            self.source_path = source

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    def fake_render(stream, camera, recipe, output):
        output.write_bytes(b"rendered")
        output.with_suffix(output.suffix + ".json").write_text(json.dumps({
            "render_recipe_sha256": recipe.content_sha256(),
            "output_sha256": "d" * 64,
            "frame_count": 5,
            "audio": "NOT_PRESENT",
        }))
        return SimpleNamespace(
            output_path=output,
            sha256="d" * 64,
            frame_count=5,
            cached=False,
        )

    monkeypatch.setattr(workflows, "sha256_file", counted_hash)
    monkeypatch.setattr(workflows, "EquirectangularSphericalStream", FakeStream)
    monkeypatch.setattr(workflows, "render_stream_shot", fake_render)
    monkeypatch.setattr(workflows, "validate_mp4_output", lambda *args, **kwargs: {"status": "PASS"})
    monkeypatch.setattr(
        workflows,
        "validate_stream_render",
        lambda *args, **kwargs: {
            "gate": "visual_parity",
            "status": "PASS",
            "mean_absolute_error": 0,
        },
    )
    monkeypatch.setattr(
        workflows,
        "evaluate_render_perceptual_qa",
        lambda *args, **kwargs: {
            "gate": "perceptual_qa",
            "status": "PASS",
            "delivery_blocking": False,
            "sharpness": {"minimum": 1.0, "mean": 1.0},
            "motion": {"max_angular_speed_rad_s": 0.0},
            "completeness": {"min_subject_completeness": 1.0},
        },
    )
    monkeypatch.setattr(
        workflow_checkpoints,
        "validate_project",
        lambda *args, **kwargs: {
            "gates": {
                "schema_integrity": "PASS",
                "structural_roundtrip": "PASS",
                "technical_qa": "PASS",
                "visual_parity": "PASS",
                "perceptual_qa": "PASS",
                "editorial_qa": "UNCHECKED",
                "host_verification": "UNCHECKED",
            }
        },
    )

    result = workflows.render_selected_project_shots(project, tmp_path / "renders")

    assert result["status"] == "DELIVERED", result
    assert len(result["shots"]) == 3
    assert hash_calls == [source]
