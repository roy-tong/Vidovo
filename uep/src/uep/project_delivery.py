from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from uep.delivery import export_project
from uep.project import RenderRecipe, Representation, ShotBinding, UEPProject
from uep.receipts import GateStatus
from uep.spatial import VirtualCamera
from uep.timeline import build_timeline
from uep.validation import validate_project


def _upsert_registry(path: Path, collection: str, key: str, value) -> None:
    payload = json.loads(path.read_text(encoding="utf-8"))
    serialized = value.model_dump(mode="json", by_alias=True)
    values = payload[collection]
    for index, existing in enumerate(values):
        if existing[key] == serialized[key]:
            if existing != serialized:
                values[index] = serialized
                path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            return
    values.append(serialized)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def register_project_shots(project: UEPProject, shots: Iterable[dict]) -> list[dict]:
    registered_shots = []
    for shot in shots:
        source = Path(shot["spherical_source"]).resolve()
        original_recipe = RenderRecipe.model_validate(shot["recipe"])
        asset = next(
            (value for value in project.assets() if value.uri == source.as_uri()),
            None,
        )
        if asset is None:
            asset = project.register_asset(source)
        if asset.sha256 != original_recipe.asset_sha256:
            raise ValueError(f"shot source hash does not match registered asset: {shot['shot_id']}")
        camera = VirtualCamera.model_validate(shot["camera"])
        project.save_virtual_camera(camera)
        recipe = original_recipe.model_copy(update={"asset_id": asset.asset_id})
        project.save_render_recipe(recipe)
        output = Path(shot["output"]).resolve()
        representation = Representation(
            representation_id=f"representation_{shot['shot_id']}",
            asset_id=asset.asset_id,
            kind="rendered_shot",
            uri=output.as_uri(),
            sha256=shot["sha256"],
            duration_ns=recipe.rendered_duration_ns,
            width=recipe.output_width,
            height=recipe.output_height,
            frame_rate_num=recipe.frame_rate_num,
            frame_rate_den=recipe.frame_rate_den,
            render_recipe_sha256=recipe.content_sha256(),
        )
        sidecar_path = output.with_suffix(output.suffix + ".json")
        if sidecar_path.exists():
            sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
            sidecar["package_render_recipe_sha256"] = recipe.content_sha256()
            sidecar_path.write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
        _upsert_registry(
            project.path / "assets" / "representations.json",
            "representations",
            "representation_id",
            representation,
        )
        binding = ShotBinding(
            shot_id=shot["shot_id"],
            clip_instance_id=shot["clip_instance_id"],
            asset_id=asset.asset_id,
            representation_id=representation.representation_id,
            virtual_camera_id=camera.camera_id,
            render_recipe_sha256=recipe.content_sha256(),
            source_range_ns=recipe.source_range_ns,
            handle_before_ns=recipe.handle_before_ns,
            handle_after_ns=recipe.handle_after_ns,
        )
        _upsert_registry(
            project.path / "bindings" / "shot_media_map.json",
            "shots",
            "shot_id",
            binding,
        )
        registered_shots.append({**shot, "recipe": recipe.model_dump(mode="json", by_alias=True)})
    build_timeline(project)
    return registered_shots


def create_project_from_shots(path: Path, shots: Iterable[dict], name: str) -> UEPProject:
    project = UEPProject.create(path, name)
    register_project_shots(project, shots)
    return project


def export_project_delivery(project: UEPProject, output_directory: Path) -> dict:
    proof = validate_project(project)
    if proof["gates"]["schema_integrity"] == "FAIL" or proof["gates"]["structural_roundtrip"] == "FAIL":
        raise ValueError("project integrity gates must pass before NLE export")
    output_directory.mkdir(parents=True, exist_ok=True)
    exports = {}
    for target, suffix in (("premiere", "xml"), ("resolve", "otio")):
        output = output_directory / f"timeline_{target}.{suffix}"
        receipt = export_project(
            project,
            target,
            output,
            visual_status=GateStatus(proof["gates"]["visual_parity"]),
        )
        exports[target] = {
            "path": output,
            "receipt": receipt.model_dump(mode="json", by_alias=True),
        }
    return {"project": project, "proof": proof, "exports": exports}


def reconcile_project_shots(project: UEPProject, shot_ids: Iterable[str]) -> None:
    """Drop bindings/representations for replaced shots and rebuild the timeline."""
    keep = set(shot_ids)
    shot_map_path = project.path / "bindings" / "shot_media_map.json"
    payload = json.loads(shot_map_path.read_text(encoding="utf-8"))
    payload["shots"] = [shot for shot in payload.get("shots", []) if shot.get("shot_id") in keep]
    shot_map_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    representations_path = project.path / "assets" / "representations.json"
    payload = json.loads(representations_path.read_text(encoding="utf-8"))
    payload["representations"] = [
        rep
        for rep in payload.get("representations", [])
        if rep.get("kind") != "rendered_shot"
        or str(rep.get("representation_id", "")).removeprefix("representation_") in keep
    ]
    representations_path.write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    build_timeline(project)
