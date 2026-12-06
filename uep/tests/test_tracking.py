import numpy as np

from uep.synthetic import create_synthetic_video
from uep.media import EquirectangularSphericalStream
from uep.tracking import WHITE_TARGET, detect_spherical_subjects, track_spherical_subjects


def test_color_detection_returns_spherical_direction():
    frame = np.zeros((32, 64, 3), dtype=np.uint8)
    frame[10:14, 48:52, :] = 255

    detections = detect_spherical_subjects(frame, WHITE_TARGET, 0)

    assert detections
    detection = detections[0]
    assert detection["observation_type"] == "DETECTION"
    assert detection["area_px"] > 0
    assert len(detection["direction_wxyz"]) == 3
    assert detection["status"] == "UNVERIFIED"


def test_white_subject_tracks_across_equirectangular_seam(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(
        source,
        width=128,
        height=64,
        frame_rate=4,
        duration_ns=2_000_000_000,
        draw_grid=False,
    )

    with EquirectangularSphericalStream(source) as stream:
        report = track_spherical_subjects(stream, WHITE_TARGET)

    assert report["track_count"] >= 1
    assert report["tracks"][0]["detection_count"] > 0
    assert report["status"] == "UNVERIFIED"
    assert all(
        observation["observation_type"] in ("DETECTION", "PREDICTION")
        for track in report["tracks"]
        for observation in track["observations"]
    )


def test_side_subject_is_projected_once_with_resolution_aware_error():
    frame = np.zeros((32, 64, 3), dtype=np.uint8)
    frame[15:17, 47:49, :] = 255

    detections = detect_spherical_subjects(frame, WHITE_TARGET, 0)

    assert len(detections) == 1
    actual = np.asarray(detections[0]["direction_xyz"])
    expected = np.asarray([1.0, 0, 0])
    angle = np.arccos(np.clip(np.dot(actual, expected), -1, 1))
    assert angle <= 2 * (2 * np.pi / frame.shape[1])


def test_opposite_directions_are_not_deduplicated():
    frame = np.zeros((32, 64, 3), dtype=np.uint8)
    frame[10:14, 16:20, :] = 255
    frame[10:14, 48:52, :] = 255

    detections = detect_spherical_subjects(frame, WHITE_TARGET, 0)

    assert len(detections) == 2
