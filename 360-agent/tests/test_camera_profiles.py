import json
import stat

import pytest

from agent360 import camera_profiles


def _profile(action="Follow"):
    return {
        "schema": camera_profiles.SCHEMA,
        "owner": "editor", "camera_action": action,
        "examples": [{"job_id": "job_1", "camera_action": action}],
        "source_jobs": ["job_1", "job_2"],
    }


def test_saved_profile_can_be_listed_and_resolved(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDOVO_HOME", str(tmp_path))
    profile = {
        "owner": "editor", "camera_action": "Follow",
        "examples": [{"job_id": "job_1", "camera_action": "Follow"}],
        "source_jobs": ["job_1", "job_2"],
    }
    path = camera_profiles.save("my-doc", profile)
    assert path == tmp_path / "camera-profiles.json"
    listed = camera_profiles.list_all()
    assert listed["profiles"]["my-doc"]["camera_action"] == "Follow"
    loaded = camera_profiles.resolve("my-doc")
    assert loaded["owner"] == "editor"
    assert loaded["source_jobs"] == ["job_1", "job_2"]


def test_existing_profile_needs_force_to_replace(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDOVO_HOME", str(tmp_path))
    profile = {"owner": "editor", "camera_action": "Static",
               "examples": [], "source_jobs": ["job_1"]}
    camera_profiles.save("doc", profile)
    profile["camera_action"] = "Reveal"
    try:
        camera_profiles.save("doc", profile)
    except ValueError as error:
        assert "--force" in str(error)
    else:
        raise AssertionError("expected an overwrite refusal")
    camera_profiles.save("doc", profile, force=True)
    assert camera_profiles.resolve("doc")["camera_action"] == "Reveal"


def test_profile_rejects_invalid_action_and_unknown_name(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDOVO_HOME", str(tmp_path))
    try:
        camera_profiles.save("doc", {
            "owner": "editor", "camera_action": "Orbit",
            "examples": [], "source_jobs": ["job_1"]})
    except ValueError as error:
        assert "camera profile action" in str(error)
    else:
        raise AssertionError("expected an invalid action refusal")
    try:
        camera_profiles.resolve("missing")
    except ValueError as error:
        assert "unknown camera profile" in str(error)
    else:
        raise AssertionError("expected an unknown profile refusal")


def test_learning_result_without_a_stable_action_is_not_saved():
    try:
        camera_profiles.from_learning(
            {"owner": "editor", "camera_action": None, "examples": []}, ["job_1"])
    except ValueError as error:
        assert "stable camera preference" in str(error)
    else:
        raise AssertionError("expected a no-preference refusal")


def test_profile_records_created_at_and_preserves_it_on_update(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDOVO_HOME", str(tmp_path))
    camera_profiles.save("doc", _profile("Follow"))
    first = camera_profiles.resolve("doc")
    assert first["created_at"]
    assert first["updated_at"] >= first["created_at"]

    camera_profiles.save("doc", _profile("Reveal"), force=True)
    second = camera_profiles.resolve("doc")
    assert second["created_at"] == first["created_at"]
    assert second["camera_action"] == "Reveal"
    assert second["updated_at"] >= first["updated_at"]


def test_delete_removes_a_profile_and_unknown_delete_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDOVO_HOME", str(tmp_path))
    camera_profiles.save("doc", _profile())
    assert "doc" in camera_profiles.list_all()["profiles"]

    camera_profiles.delete("doc")
    assert "doc" not in camera_profiles.list_all()["profiles"]
    with pytest.raises(ValueError, match="unknown camera profile"):
        camera_profiles.delete("doc")


def test_profile_store_is_private_on_disk(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDOVO_HOME", str(tmp_path / "home"))
    path = camera_profiles.save("doc", _profile())
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_json_profile_path_is_supported(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDOVO_HOME", str(tmp_path / "home"))
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(_profile("Static")), encoding="utf-8")
    loaded = camera_profiles.resolve(str(path))
    assert loaded["camera_action"] == "Static"
    assert loaded["owner"] == "editor"


def test_profile_name_cannot_escape_the_store(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDOVO_HOME", str(tmp_path))
    with pytest.raises(ValueError, match="profile name"):
        camera_profiles.save("../outside", _profile())
