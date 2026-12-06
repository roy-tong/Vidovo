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


def create_project_from_shots(path: Path, shots: Iterable[dict], name: str) -> UEPProject:
    project = UEPProject.create(path, name)
    assets_by_source = {}
    for shot in shots:
        source = Path(shot["spherical_source"]).resolve()
        if source not in assets_by_source:
            assets_by_source[source] = project.register_asset(source)
        asset = assets_by_source[source]
        camera = VirtualCamera.model_validate(shot["camera"])
        project.save_virtual_camera(camera)
        original_recipe = RenderRecipe.model_validate(shot["recipe"])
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
        project.add_representation(representation)
        project.add_shot(
            ShotBinding(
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
        )
    build_timeline(project)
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
