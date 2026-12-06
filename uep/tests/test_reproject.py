import math
import warnings

import numpy as np
import pytest

from uep.reproject import direction_field, equirectangular_direction, render_perspective
from uep.spatial import quaternion_from_euler


def test_rdf_direction_to_equirectangular_mapping():
    np.testing.assert_allclose(equirectangular_direction(0.5, 0.5), [0, 0, 1], atol=1e-9)
    np.testing.assert_allclose(equirectangular_direction(0.75, 0.5), [1, 0, 0], atol=1e-9)
    np.testing.assert_allclose(equirectangular_direction(0.25, 0.5), [-1, 0, 0], atol=1e-9)
    np.testing.assert_allclose(equirectangular_direction(0.5, 1.0), [0, 1, 0], atol=1e-9)


def test_static_camera_samples_known_sphere_direction():
    sphere = direction_field(360, 180)

    forward = render_perspective(sphere, 65, 33, math.pi / 2, [1, 0, 0, 0])
    right = render_perspective(
        sphere,
        65,
        33,
        math.pi / 2,
        quaternion_from_euler(yaw_rad=math.pi / 2),
    )

    np.testing.assert_allclose(forward[16, 32], sphere[90, 180], atol=1)
    np.testing.assert_allclose(right[16, 32], sphere[90, 270], atol=1)


def test_equirectangular_sampling_wraps_across_seam():
    sphere = direction_field(360, 180)
    almost_full_turn = quaternion_from_euler(yaw_rad=math.radians(179))

    image = render_perspective(sphere, 65, 33, math.radians(120), almost_full_turn)

    assert np.isfinite(image).all()
    assert image.shape == (33, 65, 3)


def test_1080p_rotation_does_not_emit_accelerate_blas_warnings():
    sphere = direction_field(720, 360)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        image = render_perspective(sphere, 1920, 1080, math.pi / 2, [1, 0, 0, 0])

    assert np.isfinite(image).all()


@pytest.mark.parametrize(
    "direction",
    [
        [0, 0, 1],
        [1, 0, 0],
        [0, 0, -1],
        [-1, 0, 0],
        [0, 1, 0],
        [0, -1, 0],
        [1, 1, 1],
    ],
)
def test_direction_equirectangular_roundtrip(direction):
    from uep.reproject import direction_to_equirectangular

    expected = np.asarray(direction, dtype=float)
    expected /= np.linalg.norm(expected)
    u, v = direction_to_equirectangular(expected)
    actual = equirectangular_direction(u, v)

    angle = np.arccos(np.clip(np.dot(expected, actual), -1, 1))
    assert angle <= 1e-6
