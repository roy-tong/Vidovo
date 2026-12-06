from uep.sensors import OpenOSVSensorStream


def test_openosv_dense_imu_maps_ticks_and_quaternion(tmp_path):
    path = tmp_path / "imu.csv"
    path.write_text(
        "frame,sample_index,ts_ticks,q_w,q_x,q_y,q_z\n"
        "0,0,1000000,1,0,0,0\n"
        "0,1,1001006,0.9,0.1,0.2,0.3\n"
    )

    stream = OpenOSVSensorStream.from_csv(path)
    samples = stream.read_range(0, 2_000_000)

    assert stream.status == "AVAILABLE"
    assert stream.clock_alignment.status == "ESTIMATED"
    assert samples[0]["media_time_ns"] == 0
    assert samples[1]["media_time_ns"] == 1_000_000
    assert samples[1]["pose_quaternion_wxyz"] == [0.9, 0.1, 0.2, 0.3]
    assert samples[1]["gyro"] is None
