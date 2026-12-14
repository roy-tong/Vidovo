from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from uep.planar_transform import PlanarTransformGraph
from uep.projection import ProjectionDescriptorV2
from uep.spatial import VirtualCamera


class UEPModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _identifier(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, BaseModel):
        payload = value.model_dump(mode="json", by_alias=True)
    else:
        payload = value
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class Asset(UEPModel):
    schema_: Literal["uep.asset/1"] = Field(default="uep.asset/1", alias="schema")
    asset_id: str
    uri: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    media_type: str
    projection_ref: Optional[str] = None
    projection_sha256: Optional[str] = None


class Representation(UEPModel):
    schema_: Literal["uep.representation/1"] = Field(default="uep.representation/1", alias="schema")
    representation_id: str
    asset_id: str
    kind: Literal["original", "proxy", "spherical", "rendered_shot"]
    uri: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    duration_ns: int = Field(gt=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    frame_rate_num: int = Field(default=30, gt=0)
    frame_rate_den: int = Field(default=1, gt=0)
    render_recipe_sha256: Optional[str] = None


def model_sha256(model: BaseModel, exclude: Optional[Set[str]] = None) -> str:
    payload = model.model_dump(mode="json", by_alias=True, exclude=exclude)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class RenderRecipe(UEPModel):
    schema_: Literal["uep.render-recipe/1"] = Field(default="uep.render-recipe/1", alias="schema")
    recipe_id: str
    asset_id: str
    asset_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    camera_id: str
    virtual_camera_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    calibration_sha256: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    source_range_ns: Tuple[int, int]
    handle_before_ns: int = Field(default=0, ge=0)
    handle_after_ns: int = Field(default=0, ge=0)
    stitch: Dict = Field(default_factory=dict)
    stabilization: Dict = Field(default_factory=dict)
    color: Dict = Field(default_factory=dict)
    output_width: int = Field(gt=0)
    output_height: int = Field(gt=0)
    frame_rate_num: int = Field(gt=0)
    frame_rate_den: int = Field(gt=0)
    codec: str = "libx264"
    pixel_format: str = "yuv420p"
    backend: str
    backend_version: str
    source_revisions: Dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_range(self) -> "RenderRecipe":
        start, end = self.source_range_ns
        if start < 0 or end <= start:
            raise ValueError("render recipe source range must be positive and non-empty")
        if start - self.handle_before_ns < 0:
            raise ValueError("handle before cannot precede source media time zero")
        return self

    @property
    def rendered_range_ns(self) -> Tuple[int, int]:
        start, end = self.source_range_ns
        return start - self.handle_before_ns, end + self.handle_after_ns

    @property
    def rendered_duration_ns(self) -> int:
        start, end = self.rendered_range_ns
        return end - start

    def content_sha256(self) -> str:
        return model_sha256(self, exclude={"recipe_id"})


class ShotBinding(UEPModel):
    schema_: Literal["uep.shot-binding/1"] = Field(default="uep.shot-binding/1", alias="schema")
    shot_id: str
    clip_instance_id: str
    asset_id: str
    representation_id: str
    virtual_camera_id: str
    render_recipe_sha256: str
    source_range_ns: Tuple[int, int]
    handle_before_ns: int = Field(default=0, ge=0)
    handle_after_ns: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_range(self) -> "ShotBinding":
        start, end = self.source_range_ns
        if start < 0 or end <= start:
            raise ValueError("shot source range must be positive and non-empty")
        if start - self.handle_before_ns < 0:
            raise ValueError("shot handle cannot precede source media time zero")
        return self


class ProjectManifest(UEPModel):
    schema_: Literal["uep.project/1"] = Field(default="uep.project/1", alias="schema")
    project_id: str
    name: str
    uep_version: Literal["0.1.0"] = "0.1.0"
    created_at: str
    timeline: str = "timelines/main.otio"
    package_mode: Literal["reference", "portable", "archive"] = "reference"


class UEPProject:
    DIRECTORIES = (
        "assets",
        "assets/projections",
        "timelines",
        "spatial/geometries",
        "spatial/calibration",
        "spatial/clock_alignment",
        "spatial/sensor_streams",
        "spatial/camera_poses",
        "spatial/virtual_cameras",
        "spatial/stitch_graphs",
        "spatial/render_recipes",
        "planar/transforms",
        "semantics",
        "media/proxies",
        "media/spherical",
        "media/rendered_shots",
        "native/source_projects",
        "native/opaque_extensions",
        "operations",
        "extensions",
        "bindings",
        "receipts",
    )

    def __init__(self, path: Path, manifest: ProjectManifest):
        self.path = path
        self.manifest = manifest

    @classmethod
    def create(cls, path: Path, name: str) -> "UEPProject":
        path = path.resolve()
        if path.exists():
            raise FileExistsError(f"project package already exists: {path}")
        for directory in cls.DIRECTORIES:
            (path / directory).mkdir(parents=True, exist_ok=True)
        manifest = ProjectManifest(
            project_id=_identifier("project"),
            name=name,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        project = cls(path, manifest)
        _write_json(path / "manifest.json", manifest)
        _write_json(path / "assets" / "registry.json", {"schema": "uep.asset-registry/1", "assets": []})
        _write_json(path / "assets" / "representations.json", {"schema": "uep.representation-registry/1", "representations": []})
        _write_json(
            path / "spatial" / "frames.json",
            {
                "schema": "uep.frame-graph/1",
                "handedness": "right",
                "optical_axes": "RDF",
                "quaternion_order": "WXYZ",
                "quaternion_convention": "Hamilton",
                "orientation_convention": "parent_from_child",
                "transforms": [],
            },
        )
        _write_json(path / "semantics" / "effects.json", {"schema": "uep.effects/1", "effects": []})
        _write_json(path / "semantics" / "time_maps.json", {"schema": "uep.time-maps/1", "time_maps": []})
        _write_json(path / "bindings" / "shot_media_map.json", {"schema": "uep.shot-media-map/1", "shots": []})
        (path / "operations" / "edit_operations.jsonl").touch()
        return project

    @classmethod
    def open(cls, path: Path) -> "UEPProject":
        path = path.resolve()
        manifest = ProjectManifest.model_validate_json((path / "manifest.json").read_text(encoding="utf-8"))
        return cls(path, manifest)

    def register_asset(
        self,
        source: Path,
        *,
        projection: Optional[ProjectionDescriptorV2] = None,
    ) -> Asset:
        source = source.resolve()
        asset_id = _identifier("asset")
        projection_ref = None
        projection_sha = None
        if projection is not None:
            bound = projection.model_copy(update={"asset_id": asset_id})
            projection_ref = f"assets/projections/{asset_id}.json"
            _write_json(self.path / projection_ref, bound)
            projection_sha = sha256_file(self.path / projection_ref)
        asset = Asset(
            asset_id=asset_id,
            uri=source.as_uri(),
            sha256=sha256_file(source),
            media_type=source.suffix.lower().lstrip(".") or "unknown",
            projection_ref=projection_ref,
            projection_sha256=projection_sha,
        )
        registry_path = self.path / "assets" / "registry.json"
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        registry["assets"].append(asset.model_dump(mode="json", by_alias=True))
        _write_json(registry_path, registry)
        return asset

    def save_asset_projection(
        self,
        asset_id: str,
        descriptor: ProjectionDescriptorV2,
    ) -> str:
        """Persist ProjectionDescriptorV2 as the single authoritative record linked from Asset.projection_ref."""
        bound = descriptor.model_copy(update={"asset_id": asset_id})
        rel_ref = f"assets/projections/{asset_id}.json"
        target = self.path / rel_ref
        _write_json(target, bound)
        digest = sha256_file(target)
        registry_path = self.path / "assets" / "registry.json"
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        updated = False
        for item in registry["assets"]:
            if item.get("asset_id") == asset_id:
                item["projection_ref"] = rel_ref
                item["projection_sha256"] = digest
                updated = True
                break
        if not updated:
            raise KeyError(f"asset not found in registry: {asset_id}")
        _write_json(registry_path, registry)
        return rel_ref

    def get_asset_projection(self, asset_id: str) -> Optional[ProjectionDescriptorV2]:
        """Load the authoritative ProjectionDescriptorV2 via Asset.projection_ref with integrity verification."""
        asset = next((item for item in self.assets() if item.asset_id == asset_id), None)
        if asset is None or not asset.projection_ref:
            return None
        path = self.path / asset.projection_ref
        if not path.is_file():
            raise FileNotFoundError(f"missing projection descriptor referenced by {asset_id}: {asset.projection_ref}")
        if asset.projection_sha256 and sha256_file(path) != asset.projection_sha256:
            raise ValueError(f"projection descriptor sha256 mismatch for {asset_id}")
        return ProjectionDescriptorV2.model_validate_json(path.read_text(encoding="utf-8"))

    def save_planar_transform(self, graph: PlanarTransformGraph) -> Path:
        target = self.path / "planar" / "transforms" / f"{graph.transform_id}.json"
        _write_json(target, graph)
        return target

    def load_planar_transform(self, transform_id: str) -> Optional[PlanarTransformGraph]:
        target = self.path / "planar" / "transforms" / f"{transform_id}.json"
        if not target.is_file():
            return None
        return PlanarTransformGraph.model_validate_json(target.read_text(encoding="utf-8"))

    def assets(self) -> List[Asset]:
        payload = json.loads((self.path / "assets" / "registry.json").read_text(encoding="utf-8"))
        return [Asset.model_validate(item) for item in payload["assets"]]

    def add_representation(self, representation: Representation) -> None:
        registry_path = self.path / "assets" / "representations.json"
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        registry["representations"].append(representation.model_dump(mode="json", by_alias=True))
        _write_json(registry_path, registry)

    def representations(self) -> Dict[str, Representation]:
        payload = json.loads((self.path / "assets" / "representations.json").read_text(encoding="utf-8"))
        values = [Representation.model_validate(item) for item in payload["representations"]]
        return {value.representation_id: value for value in values}

    def _extension_path(self, namespace: str, document_id: str) -> Path:
        for value in (namespace, document_id):
            if not value or any(character not in "abcdefghijklmnopqrstuvwxyz0123456789_.-" for character in value):
                raise ValueError("extension namespace and document id must use lowercase safe characters")
        return self.path / "extensions" / namespace / f"{document_id}.json"

    def save_extension(self, namespace: str, document_id: str, payload: dict) -> None:
        _write_json(self._extension_path(namespace, document_id), payload)

    def read_extension(self, namespace: str, document_id: str) -> dict:
        return json.loads(self._extension_path(namespace, document_id).read_text(encoding="utf-8"))

    def save_virtual_camera(self, camera: VirtualCamera) -> None:
        _write_json(self.path / "spatial" / "virtual_cameras" / f"{camera.camera_id}.json", camera)

    def save_render_recipe(self, recipe: RenderRecipe) -> None:
        _write_json(self.path / "spatial" / "render_recipes" / f"{recipe.recipe_id}.json", recipe)

    def add_shot(self, shot: ShotBinding) -> None:
        binding_path = self.path / "bindings" / "shot_media_map.json"
        bindings = json.loads(binding_path.read_text(encoding="utf-8"))
        bindings["shots"].append(shot.model_dump(mode="json", by_alias=True))
        _write_json(binding_path, bindings)

    def shots(self) -> List[ShotBinding]:
        payload = json.loads((self.path / "bindings" / "shot_media_map.json").read_text(encoding="utf-8"))
        return [ShotBinding.model_validate(item) for item in payload["shots"]]
