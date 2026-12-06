import json
from pathlib import Path

from jsonschema import Draft202012Validator

from uep.demo import create_demo_project


def test_versioned_schemas_validate_real_demo_documents(tmp_path):
    context = create_demo_project(
        tmp_path / "demo.uep",
        width=64,
        height=64,
        frame_rate=2,
        duration_ns=2_000_000_000,
    )
    specs = Path(__file__).parents[1] / "specs"
    documents = {
        "package/manifest.schema.json": context.project.path / "manifest.json",
        "package/asset.schema.json": None,
        "package/render-recipe.schema.json": context.project.path / "spatial" / "render_recipes" / "recipe_synthetic_001.json",
        "package/shot-binding.schema.json": None,
        "spatial/virtual-camera.schema.json": context.project.path / "spatial" / "virtual_cameras" / "vcam_synthetic_001.json",
    }
    asset = json.loads((context.project.path / "assets" / "registry.json").read_text())["assets"][0]
    shot = json.loads((context.project.path / "bindings" / "shot_media_map.json").read_text())["shots"][0]

    for schema_name, document_path in documents.items():
        schema = json.loads((specs / schema_name).read_text())
        Draft202012Validator.check_schema(schema)
        document = json.loads(document_path.read_text()) if document_path else (asset if "asset" in schema_name else shot)
        Draft202012Validator(schema).validate(document)
