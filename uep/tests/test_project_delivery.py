from fractions import Fraction

import opentimelineio as otio

from uep.editing import build_shot_plan, render_shot
from uep.spatial import VirtualCamera, VirtualCameraKeyframe
from uep.synthetic import create_synthetic_video


def test_real_rendered_shot_becomes_uep_and_nle_delivery(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    camera = VirtualCamera(
        camera_id="vcam_delivery",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5)],
    )
    plan = build_shot_plan(
        {
            "candidate_id": "candidate_001",
            "asset_id": "asset_001",
            "source_range_ns": [200_000_000, 800_000_000],
        },
        camera,
        Fraction(25),
        output_width=128,
        output_height=64,
    )
    shot = render_shot(source, camera, plan, tmp_path / "clip.mp4")

    from uep.project_delivery import create_project_from_shots, export_project_delivery

    project = create_project_from_shots(tmp_path / "delivery.uep", [shot], "Real Delivery")
    delivery = export_project_delivery(project, tmp_path / "exports")

    assert project.shots()[0].shot_id == plan.shot_id
    assert project.assets()[0].sha256 == shot["recipe"]["asset_sha256"]
    assert delivery["proof"]["gates"]["schema_integrity"] == "PASS"
    assert delivery["proof"]["gates"]["structural_roundtrip"] == "PASS"
    assert delivery["proof"]["gates"]["visual_parity"] == "PASS"
    assert delivery["proof"]["gates"]["host_verification"] == "UNCHECKED"
    assert set(delivery["exports"]) == {"premiere", "resolve"}
    for target in ("premiere", "resolve"):
        assert delivery["exports"][target]["path"].is_file()
        assert delivery["exports"][target]["receipt"]["overall"] == "PARTIAL"
    exported = otio.adapters.read_from_file(str(delivery["exports"]["premiere"]["path"]))
    assert [clip.name for clip in exported.find_clips()] == [plan.shot_id]
