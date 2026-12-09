from agent360 import camera_profiles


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
