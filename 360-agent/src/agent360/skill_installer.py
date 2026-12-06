from pathlib import Path
import shutil


def install_codex_skill(destination: Path) -> Path:
    source = Path(__file__).resolve().parents[2] / "skills" / "360-editing" / "SKILL.md"
    target_directory = destination / "360-editing"
    target_directory.mkdir(parents=True, exist_ok=True)
    target = target_directory / "SKILL.md"
    shutil.copyfile(source, target)
    return target
