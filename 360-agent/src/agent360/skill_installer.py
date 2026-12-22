from __future__ import annotations

import shutil
from importlib import resources
from pathlib import Path

SKILL_RESOURCE = ("resources", "360-editing")
MODERN_SKILL_RESOURCES: dict[str, tuple[str, ...]] = {
    "vidovo": ("resources", "vidovo"),
    "uep-interop": ("resources", "uep-interop"),
    "editing-skills": ("resources", "editing-skills"),
}


def _copy_resource_directory(source, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for child in source.iterdir():
        target = destination / child.name
        if child.is_dir():
            _copy_resource_directory(child, target)
        else:
            with resources.as_file(child) as source_file:
                shutil.copy2(source_file, target)


def skill_text(skill_name: str = "360-editing") -> str:
    if skill_name == "360-editing":
        resource_tuple = SKILL_RESOURCE
    elif skill_name in MODERN_SKILL_RESOURCES:
        resource_tuple = MODERN_SKILL_RESOURCES[skill_name]
    else:
        raise KeyError(
            f"Unknown Vidovo skill {skill_name!r} (available: {sorted([*MODERN_SKILL_RESOURCES, '360-editing'])})"
        )
    return (
        resources.files("agent360")
        .joinpath(*resource_tuple, "SKILL.md")
        .read_text(encoding="utf-8")
    )


def install_codex_skill(destination: Path) -> Path:
    source = resources.files("agent360").joinpath(*SKILL_RESOURCE)
    target_directory = Path(destination) / "360-editing"
    _copy_resource_directory(source, target_directory)
    return target_directory / "SKILL.md"


def install_all_skills(destination: Path, *, include_legacy: bool = False) -> dict[str, Path]:
    """Install the modern `vidovo` and `uep-interop` skills into a host agent's skills directory."""
    installed: dict[str, Path] = {}
    for name, res_path in MODERN_SKILL_RESOURCES.items():
        source = resources.files("agent360").joinpath(*res_path)
        target_directory = Path(destination) / name
        _copy_resource_directory(source, target_directory)
        installed[name] = target_directory / "SKILL.md"
    if include_legacy:
        installed["360-editing"] = install_codex_skill(destination)
    return installed
