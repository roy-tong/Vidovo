def test_replaceable_detector_associates_cross_view_observations():
    from agent360.spatial.perception import associate_detections

    class Detector:
        name = "fixture_detector"

        def detect(self, rgb, media_time_ns):
            return [
                {
                    "direction_xyz": [0, 0, 1],
                    "angular_radius_rad": 0.1,
                    "observation_type": "DETECTION",
                    "status": "OBSERVED",
                },
                {
                    "direction_xyz": [0, 0, -1],
                    "angular_radius_rad": 0.1,
                    "observation_type": "DETECTION",
                    "status": "OBSERVED",
                },
            ]

    graph = associate_detections(
        detector=Detector(),
        frames=[(None, 0), (None, 200_000_000)],
        asset_id="asset_001",
        source_asset_hash="a" * 64,
        graph_id="graph_001",
    )

    assert len(graph.objects) == 2
    assert all(len(obj.tracks[0].observations) == 2 for obj in graph.objects)
    assert graph.objects[0].tracks[0].association_confidence == 1.0
