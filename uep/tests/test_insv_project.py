from uep.insv_project import InsvViewKeyframe, write_insv_studio_project


def test_insv_studio_sidecar_uses_source_frame_indices(tmp_path):
    path = tmp_path / "clip.insv.segments"

    write_insv_studio_project(
        path,
        [(0, 50)],
        [
            InsvViewKeyframe(frame=0, yaw=0, fov=90),
            InsvViewKeyframe(frame=49, yaw=45, pitch=-5, fov=80),
        ],
    )

    assert path.read_text().splitlines() == [
        "0 50",
        "keyframe 0 0 0 0 90 0 smooth",
        "keyframe 49 45 -5 0 80 0 smooth",
    ]
