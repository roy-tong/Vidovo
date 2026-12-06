import pytest

from uep.project import ShotBinding


def _shot(shot_id, start=0, end=400_000_000):
    return ShotBinding(
        shot_id=shot_id,
        clip_instance_id=f"clip_{shot_id}",
        asset_id="asset_001",
        representation_id=f"representation_{shot_id}",
        virtual_camera_id="vcam_001",
        render_recipe_sha256="a" * 64,
        source_range_ns=(start, end),
    )


def test_three_way_merge_combines_changes_to_different_shots():
    from uep.roundtrip import three_way_merge_shots

    baseline = [_shot("shot_001"), _shot("shot_002")]
    local = [_shot("shot_001", 40_000_000, 360_000_000), _shot("shot_002")]
    remote = [_shot("shot_001")]

    result = three_way_merge_shots(baseline, local, remote)

    assert result["status"] == "PASS"
    assert len(result["shots"]) == 1
    assert result["shots"][0].source_range_ns == (40_000_000, 360_000_000)


def test_three_way_merge_rejects_conflicting_changes_to_same_shot():
    from uep.roundtrip import three_way_merge_shots

    baseline = [_shot("shot_001")]
    local = [_shot("shot_001", 40_000_000, 360_000_000)]
    remote = [_shot("shot_001", 80_000_000, 320_000_000)]

    with pytest.raises(ValueError, match="CONFLICTING_SHOT_EDIT"):
        three_way_merge_shots(baseline, local, remote)


def test_three_way_merge_rejects_delete_versus_modify():
    from uep.roundtrip import three_way_merge_shots

    baseline = [_shot("shot_001")]
    local = [_shot("shot_001", 40_000_000, 360_000_000)]
    remote = []

    with pytest.raises(ValueError, match="DELETE_VS_MODIFY"):
        three_way_merge_shots(baseline, local, remote)
