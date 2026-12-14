from __future__ import annotations

from agent360.stage_cache import STAGES, StageCache, StageCacheError


def test_cache_hit_misses_and_parameter_separation(tmp_path):
    cache = StageCache(tmp_path)
    inputs = {"source_sha256": "a" * 64, "duration_ns": 10}
    key = cache.key("vision", inputs, {"model": "v1"})
    assert cache.get("vision", key) is None
    cache.put("vision", key, {"objects": ["person"]})
    assert cache.get("vision", key) == {"objects": ["person"]}
    other = cache.key("vision", inputs, {"model": "v2"})
    assert other != key
    assert cache.get("vision", other) is None


def test_invalidating_a_stage_removes_all_downstream_caches(tmp_path):
    cache = StageCache(tmp_path)
    inputs = {"source_sha256": "a" * 64}
    keys = {stage: cache.key(stage, inputs) for stage in STAGES}
    for stage, key in keys.items():
        cache.put(stage, key, {"stage": stage})
    removed = cache.invalidate("vision")
    assert "vision" in {name.split(".", 1)[0] for name in removed}
    assert cache.get("vision", keys["vision"]) is None
    assert cache.get("spatial_graph", keys["spatial_graph"]) is None
    assert cache.get("shot_plan", keys["shot_plan"]) is None
    assert cache.get("render", keys["render"]) is None
    assert cache.get("features", keys["features"]) is not None
    assert cache.get("decode_lowres", keys["decode_lowres"]) is not None


def test_corrupt_or_mismatched_cache_is_a_miss(tmp_path):
    cache = StageCache(tmp_path)
    key = cache.key("shot_plan", {"graph": "g1"})
    path = cache.put("shot_plan", key, {"shots": []})
    path.write_text("not json", encoding="utf-8")
    assert cache.get("shot_plan", key) is None
    stats = cache.stats()
    assert stats["counts"]["shot_plan"] == 1


def test_unknown_stage_is_rejected(tmp_path):
    cache = StageCache(tmp_path)
    for call in (
        lambda: cache.key("unknown", {"x": 1}),
        lambda: cache.invalidate("unknown"),
        lambda: cache.get("unknown", "k"),
    ):
        try:
            call()
        except StageCacheError as error:
            assert "unknown stage" in str(error)
        else:
            raise AssertionError("unknown stage was accepted")
