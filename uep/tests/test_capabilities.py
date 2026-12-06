from uep.capabilities import PlatformTarget, default_capability_registry


def test_equirectangular_mp4_is_cross_platform_with_explicit_imu_limit():
    registry = default_capability_registry()

    decision = registry.evaluate(
        "equirectangular_ffmpeg",
        "mp4",
        "generic",
        PlatformTarget(os="macos", architecture="arm64", gpu="apple"),
    )

    assert decision.status == "AVAILABLE"
    assert decision.capabilities["imu"] == "UNAVAILABLE"
    assert decision.capabilities["stabilization"] == "UNAVAILABLE"


def test_mac_insv_official_sdk_route_is_not_silently_available():
    registry = default_capability_registry()

    decision = registry.evaluate(
        "insta360_official_sdk",
        "insv",
        "X5",
        PlatformTarget(os="macos", architecture="arm64", gpu="apple"),
    )

    assert decision.status == "UNAVAILABLE"
    assert "macos" in " ".join(decision.reasons)


def test_dji_macos_route_is_verified_with_openosv():
    registry = default_capability_registry()

    decision = registry.evaluate(
        "openosv",
        "osv",
        "Osmo 360",
        PlatformTarget(os="macos", architecture="arm64", gpu="apple"),
    )

    assert decision.status == "AVAILABLE"
