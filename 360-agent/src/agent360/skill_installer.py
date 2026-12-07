from __future__ import annotations

import shutil
from importlib import resources
from pathlib import Path

SKILL_RESOURCE = ("resources", "360-editing")


def _copy_resource_directory(source, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for child in source.iterdir():
        target = destination / child.name
        if child.is_dir():
            _copy_resource_directory(child, target)
        else:
            with resources.as_file(child) as source_file:
                shutil.copy2(source_file, target)


def skill_text() -> str:
    return (
        resources.files("agent360")
        .joinpath(*SKILL_RESOURCE, "SKILL.md")
        .read_text(encoding="utf-8")
    )


def install_codex_skill(destination: Path) -> Path:
    source = resources.files("agent360").joinpath(*SKILL_RESOURCE)
    target_directory = Path(destination) / "360-editing"
    _copy_resource_directory(source, target_directory)
    return target_directory / "SKILL.md"
