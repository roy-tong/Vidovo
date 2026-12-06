from agent360.skill_installer import install_codex_skill


def test_skill_install_is_repeatable_and_project_local(tmp_path):
    first = install_codex_skill(tmp_path / "skills")
    second = install_codex_skill(tmp_path / "skills")

    assert first == second
    assert first.exists()
    assert "submit_edit_job" in first.read_text()
    assert "submit_discovery_job" in first.read_text()
    assert "plan_shots" in first.read_text()
    assert "render_selected_shots" in first.read_text()
    assert "readback_project" in first.read_text()
    assert "reframe_shot" in first.read_text()
    assert "include_uep" in first.read_text()
    assert "no VLM" not in first.read_text().lower() or "UNAVAILABLE" in first.read_text()
