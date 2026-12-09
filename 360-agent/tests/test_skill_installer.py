from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path

from agent360.skill_installer import install_codex_skill


def _packaged_skill_text() -> str:
    return (
        resources.files("agent360")
        .joinpath("resources", "360-editing", "SKILL.md")
        .read_text(encoding="utf-8")
    )


def _packaged_follow_reference() -> str:
    return (
        resources.files("agent360")
        .joinpath("resources", "360-editing", "references", "follow-shot.md")
        .read_text(encoding="utf-8")
    )


def test_install_copies_packaged_skill_without_losing_content(tmp_path):
    target = install_codex_skill(tmp_path / "skills")
    text = target.read_text(encoding="utf-8")

    assert target.name == "SKILL.md"
    assert target.parent.name == "360-editing"
    assert text == _packaged_skill_text()
    for required in (
        "submit_edit_job",
        "submit_discovery_job",
        "plan_shots",
        "render_selected_shots",
        "readback_project",
        "reframe_shot",
        "include_uep",
        "UNAVAILABLE",
    ):
        assert required in text
    assert "no VLM" not in text.lower() or "UNAVAILABLE" in text


def test_install_contains_follow_shot_professional_contract(tmp_path):
    target = install_codex_skill(tmp_path / "skills")
    reference = target.parent / "references" / "follow-shot.md"

    assert reference.is_file()
    text = reference.read_text(encoding="utf-8")
    assert text == _packaged_follow_reference()
    assert "Preconditions" in text
    assert "Allowed tools" in text
    assert "Negative rules" in text
    assert "Validation" in text
    assert "render_selected_shots" in text
    assert "Lead" not in text and "Sweep" not in text


def test_install_uses_as_file_only_for_files_and_is_repeatable(tmp_path, monkeypatch):
    real_as_file = resources.as_file

    def file_only_as_file(resource):
        if resource.is_dir():
            raise TypeError("Python 3.10/3.11 as_file accepts files only")
        return real_as_file(resource)

    monkeypatch.setattr("agent360.skill_installer.resources.as_file", file_only_as_file)

    first = install_codex_skill(tmp_path / "skills")
    second = install_codex_skill(tmp_path / "skills")

    assert first == second
    assert (first.parent / "references" / "follow-shot.md").is_file()


def test_install_is_repeatable_and_repairs_a_stale_copy(tmp_path):
    first = install_codex_skill(tmp_path / "skills")
    first.write_text("stale", encoding="utf-8")

    second = install_codex_skill(tmp_path / "skills")

    assert first == second
    assert first.exists()
    assert first.read_text(encoding="utf-8") == _packaged_skill_text()
    assert not list((tmp_path / "skills").rglob("*.tmp"))


def test_install_works_from_an_installed_package_without_repository_skills(tmp_path):
    import agent360

    package_directory = Path(agent360.__file__).parent
    site_packages = tmp_path / "site-packages"
    installed_package = site_packages / "agent360"
    shutil.copytree(
        package_directory,
        installed_package,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    work_directory = tmp_path / "work"
    work_directory.mkdir()

    script = """
import json
from pathlib import Path

import agent360
from agent360.skill_installer import install_codex_skill

first = install_codex_skill(Path(".codex/skills"))
second = install_codex_skill(Path(".codex/skills"))
print(json.dumps({
    "module": agent360.__file__,
    "target": str(first),
    "same": first == second,
    "content": first.read_text(encoding="utf-8"),
}))
"""
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(site_packages)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=work_directory,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    module_path = Path(payload["module"]).resolve()
    assert module_path.is_relative_to(installed_package.resolve())
    assert not (site_packages.parent / "skills").exists()
    assert not (installed_package.parent / "skills").exists()
    assert payload["same"] is True
    assert payload["content"] == _packaged_skill_text()

    installed_target = work_directory / ".codex" / "skills" / "360-editing" / "SKILL.md"
    assert installed_target.read_text(encoding="utf-8") == _packaged_skill_text()
    installed_reference = installed_target.parent / "references" / "follow-shot.md"
    assert installed_reference.read_text(encoding="utf-8") == _packaged_follow_reference()


def test_pyproject_packages_static_page_and_skill_resource():
    repository = Path(__file__).resolve().parents[1]
    configuration = (repository / "pyproject.toml").read_text(encoding="utf-8")

    assert "[tool.setuptools.package-data]" in configuration
    assert "agent360 = [" in configuration
    assert '"static/*.html"' in configuration
    assert '"resources/360-editing/*.md"' in configuration
    assert '"resources/360-editing/references/*.md"' in configuration


def test_install_contains_repair_and_camera_profile_references(tmp_path):
    target = install_codex_skill(tmp_path / "skills")
    references = target.parent / "references"
    for name, required in (
        ("repair-and-recovery.md", ("repair_shots", "check_job_recovery", "recover_job")),
        ("camera-profiles.md", ("learn_camera_preference", "camera-profile", "delete")),
    ):
        reference = references / name
        assert reference.is_file()
        text = reference.read_text(encoding="utf-8")
        packaged = (
            resources.files("agent360")
            .joinpath("resources", "360-editing", "references", name)
            .read_text(encoding="utf-8")
        )
        assert text == packaged
        for item in required:
            assert item in text
