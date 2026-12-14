from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Literal, Optional, Sequence, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

QuaternionLike = Sequence[float]
VectorLike = Sequence[float]


def normalize_quaternion(quaternion: QuaternionLike) -> np.ndarray:
    q = np.asarray(quaternion, dtype=np.float64)
    if q.shape != (4,) or not np.isfinite(q).all():
        raise ValueError("quaternion must contain four finite WXYZ values")
    norm = np.linalg.norm(q)
    if norm < 1e-12:
        raise ValueError("zero quaternion cannot represent an orientation")
    return q / norm


def quaternion_multiply(left: QuaternionLike, right: QuaternionLike) -> np.ndarray:
    w1, x1, y1, z1 = normalize_quaternion(left)
    w2, x2, y2, z2 = normalize_quaternion(right)
    return normalize_quaternion(
        [
            w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
            w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        ]
    )


def quaternion_conjugate(quaternion: QuaternionLike) -> np.ndarray:
    q = normalize_quaternion(quaternion)
    return np.array([q[0], -q[1], -q[2], -q[3]])


def quaternion_from_axis_angle(axis: VectorLike, angle_rad: float) -> np.ndarray:
    axis_array = np.asarray(axis, dtype=np.float64)
    norm = np.linalg.norm(axis_array)
    if norm < 1e-12:
        raise ValueError("rotation axis must be non-zero")
    unit_axis = axis_array / norm
    half_angle = angle_rad / 2
    return normalize_quaternion(
        np.concatenate(([math.cos(half_angle)], unit_axis * math.sin(half_angle)))
    )


def quaternion_from_euler(yaw_rad: float = 0, pitch_rad: float = 0, roll_rad: float = 0) -> np.ndarray:
    yaw = quaternion_from_axis_angle([0, 1, 0], yaw_rad)
    pitch = quaternion_from_axis_angle([1, 0, 0], pitch_rad)
    roll = quaternion_from_axis_angle([0, 0, 1], roll_rad)
    return quaternion_multiply(quaternion_multiply(yaw, pitch), roll)


def quaternion_to_matrix(quaternion: QuaternionLike) -> np.ndarray:
    w, x, y, z = normalize_quaternion(quaternion)
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
            [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
            [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
        ]
    )


def rotate_vector(quaternion: QuaternionLike, vector: VectorLike) -> np.ndarray:
    vector_array = np.asarray(vector, dtype=np.float64)
    return quaternion_to_matrix(quaternion) @ vector_array


def roll_virtual_camera(camera: "VirtualCamera", roll_deg: float) -> "VirtualCamera":
    """Apply a bounded local roll around the camera view axis to all keyframes."""
    roll = quaternion_from_axis_angle((0.0, 0.0, 1.0), math.radians(roll_deg))
    return camera.model_copy(
        update={
            "reference_frame": "stabilized_sphere",
            "keyframes": [
                keyframe.model_copy(
                    update={
                        "quaternion_wxyz": quaternion_multiply(
                            keyframe.quaternion_wxyz, roll
                        ).tolist()
                    }
                )
                for keyframe in camera.keyframes
            ]
        }
    )


def slerp(start: QuaternionLike, end: QuaternionLike, fraction: float) -> np.ndarray:
    q0 = normalize_quaternion(start)
    q1 = normalize_quaternion(end)
    dot = float(np.dot(q0, q1))
    if dot < 0:
        q1 = -q1
        dot = -dot
    dot = min(1.0, max(-1.0, dot))
    if dot > 0.9995:
        return normalize_quaternion(q0 + fraction * (q1 - q0))
    theta = math.acos(dot)
    sin_theta = math.sin(theta)
    first = math.sin((1 - fraction) * theta) / sin_theta
    second = math.sin(fraction * theta) / sin_theta
    return normalize_quaternion(first * q0 + second * q1)


class FrameGraph:
    def __init__(self) -> None:
        self._parents: Dict[str, Tuple[str, np.ndarray]] = {}

    def add_transform(self, parent: str, child: str, parent_from_child: QuaternionLike) -> None:
        if parent == child:
            raise ValueError("a frame cannot be its own parent")
        if child in self._parents:
            raise ValueError(f"frame {child!r} already has a parent")
        ancestors = set()
        current: Optional[str] = parent
        while current is not None:
            ancestors.add(current)
            edge = self._parents.get(current)
            current = edge[0] if edge else None
        if child in ancestors:
            raise ValueError("transform would introduce a cycle")
        self._parents[child] = (parent, normalize_quaternion(parent_from_child))

    def _root_from_frame(self, frame: str) -> Tuple[str, np.ndarray]:
        root_from_frame = np.array([1.0, 0, 0, 0])
        current = frame
        visited = set()
        while current in self._parents:
            if current in visited:
                raise ValueError("cycle detected in frame graph")
            visited.add(current)
            parent, parent_from_current = self._parents[current]
            root_from_frame = quaternion_multiply(parent_from_current, root_from_frame)
            current = parent
        return current, root_from_frame

    def transform(self, target_frame: str, source_frame: str) -> np.ndarray:
        source_root, root_from_source = self._root_from_frame(source_frame)
        target_root, root_from_target = self._root_from_frame(target_frame)
        if source_root != target_root:
            raise ValueError(f"frames {source_frame!r} and {target_frame!r} have no common root")
        return quaternion_multiply(quaternion_conjugate(root_from_target), root_from_source)

    def rotate(self, target_frame: str, source_frame: str, vector: VectorLike) -> np.ndarray:
        return rotate_vector(self.transform(target_frame, source_frame), vector)


class CoordinateFrameGraph(FrameGraph):
    ROLES = {"sensor", "body", "camera_optical", "horizon", "reference", "erp", "viewport"}

    def __init__(self) -> None:
        super().__init__()
        self._roles: Dict[str, str] = {}

    def add_frame(self, frame_id: str, role: str) -> None:
        if role not in self.ROLES:
            raise ValueError(f"unknown coordinate frame role: {role}")
        self._roles[frame_id] = role

    def role_of(self, frame_id: str) -> str:
        return self._roles[frame_id]

    @staticmethod
    def optical_up_axis() -> List[int]:
        return [0, 1, 0]


class VirtualCameraKeyframe(BaseModel):
    media_time_ns: int
    quaternion_wxyz: List[float]
    hfov_rad: float = Field(gt=0, lt=math.pi)

    @field_validator("quaternion_wxyz")
    @classmethod
    def normalize(cls, value: List[float]) -> List[float]:
        return normalize_quaternion(value).tolist()


class VirtualCamera(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_: Literal["uep.virtual-camera/1"] = Field(default="uep.virtual-camera/1", alias="schema")
    camera_id: str
    reference_frame: str = "stabilized_sphere"
    projection: Literal["rectilinear"] = "rectilinear"
    aspect_ratio: Tuple[int, int] = (16, 9)
    orientation_convention: Literal["parent_from_child"] = "parent_from_child"
    keyframes: List[VirtualCameraKeyframe]
    orientation_interpolation: Literal["slerp"] = "slerp"
    fov_interpolation: Literal["linear"] = "linear"
    stabilization_ref: Optional[str] = None

    @model_validator(mode="after")
    def validate_keyframes(self) -> "VirtualCamera":
        if not self.keyframes:
            raise ValueError("virtual camera requires at least one keyframe")
        times = [keyframe.media_time_ns for keyframe in self.keyframes]
        if times != sorted(times) or len(set(times)) != len(times):
            raise ValueError("virtual camera keyframes must have strictly increasing times")
        return self

    def _render_pose(self, quaternion: QuaternionLike, hfov_rad: float) -> "VirtualCameraPose":
        quaternion = normalize_quaternion(quaternion)
        if self.reference_frame == "horizon":
            forward = rotate_vector(quaternion, [0, 0, 1])
            forward /= np.linalg.norm(forward)
            quaternion = quaternion_from_euler(
                yaw_rad=math.atan2(forward[0], forward[2]),
                pitch_rad=-math.asin(min(1.0, max(-1.0, forward[1]))),
                roll_rad=0.0,
            )
        return VirtualCameraPose(np.array(quaternion), hfov_rad)

    def at(self, media_time_ns: int) -> "VirtualCameraPose":
        if media_time_ns <= self.keyframes[0].media_time_ns:
            keyframe = self.keyframes[0]
            return self._render_pose(keyframe.quaternion_wxyz, keyframe.hfov_rad)
        if media_time_ns >= self.keyframes[-1].media_time_ns:
            keyframe = self.keyframes[-1]
            return self._render_pose(keyframe.quaternion_wxyz, keyframe.hfov_rad)
        for start, end in zip(self.keyframes, self.keyframes[1:]):
            if start.media_time_ns <= media_time_ns <= end.media_time_ns:
                interval = end.media_time_ns - start.media_time_ns
                fraction = (media_time_ns - start.media_time_ns) / interval
                quaternion = slerp(start.quaternion_wxyz, end.quaternion_wxyz, fraction)
                hfov = start.hfov_rad + fraction * (end.hfov_rad - start.hfov_rad)
                return self._render_pose(quaternion, hfov)
        raise AssertionError("unreachable virtual camera interpolation state")


@dataclass(frozen=True)
class VirtualCameraPose:
    quaternion_wxyz: np.ndarray
    hfov_rad: float
