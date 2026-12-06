from uep.synthetic import create_synthetic_video


def test_audio_energy_peaks_are_candidates_not_events():
    from uep.audio import audio_energy_candidates

    samples = [
        {"media_time_ns": index * 200_000_000, "rms": 2.0 if index == 3 else 0.1}
        for index in range(5)
    ]
    candidates = audio_energy_candidates(samples)

    assert len(candidates) == 1
    assert candidates[0]["event"]["type"] == "audio_peak"
    assert candidates[0]["status"] == "UNVERIFIED"
    assert candidates[0]["source_range_ns"] == [600_000_000, 800_000_000]


def test_real_audio_stream_is_decoded(tmp_path):
    from uep.audio import analyze_audio_file

    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=5, duration_ns=1_000_000_000)
    report = analyze_audio_file(source)

    assert report["status"] == "AVAILABLE"
    assert report["sample_count"] > 0
    assert report["observations"]
