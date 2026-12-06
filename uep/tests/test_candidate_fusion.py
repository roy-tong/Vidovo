def test_candidate_fusion_preserves_all_source_signals_without_semantics():
    from uep.motion import fuse_candidate_signals

    fused = fuse_candidate_signals([
        [{"candidate_id": "visual_1", "source_range_ns": [0, 300_000_000], "event": {"type": "visual_change"}}],
        [{"candidate_id": "audio_1", "source_range_ns": [200_000_000, 400_000_000], "event": {"type": "audio_peak"}}],
        [{"candidate_id": "motion_1", "source_range_ns": [1_000_000_000, 1_200_000_000], "event": {"type": "sensor_motion"}}],
    ])

    assert len(fused) == 2
    assert fused[0]["source_signals"] == ["audio_peak", "visual_change"]
    assert fused[0]["source_candidate_ids"] == ["audio_1", "visual_1"]
    assert fused[0]["event"]["type"] == "UNKNOWN"
    assert fused[0]["status"] == "UNVERIFIED"
    assert fused[1]["source_signals"] == ["sensor_motion"]
