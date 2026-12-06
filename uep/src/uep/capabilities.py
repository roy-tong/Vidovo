from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

CapabilityStatus = Literal["AVAILABLE", "UNAVAILABLE", "UNCHECKED", "NOT_REQUIRED"]
DecisionStatus = Literal["AVAILABLE", "UNAVAILABLE", "UNCHECKED"]


class PlatformTarget(BaseModel):
    os: Literal["windows", "linux", "macos"]
    architecture: str
    gpu: Optional[str] = None

    @property
    def key(self) -> str:
        return f"{self.os}-{self.architecture}"


class BackendCapability(BaseModel):
    model_config = ConfigDict(extra="forbid")

    backend_id: str
    backend_version: str
    supported_source_formats: List[str]
    supported_camera_models: List[str]
    supported_firmware: List[str] = Field(default_factory=lambda: ["*"])
    supported_platforms: List[str]
    supported_gpu: List[str]
    platform_status: Dict[str, DecisionStatus]
    decode_capabilities: Dict[str, CapabilityStatus]
    stitch_capabilities: Dict[str, CapabilityStatus]
    imu_capabilities: Dict[str, CapabilityStatus]
    stabilization_capabilities: Dict[str, CapabilityStatus]
    color_capabilities: Dict[str, CapabilityStatus]


class CapabilityDecision(BaseModel):
    backend_id: str
    status: DecisionStatus
    reasons: List[str] = Field(default_factory=list)
    capabilities: Dict[str, CapabilityStatus]


class CapabilityRegistry:
    def __init__(self) -> None:
        self._backends: Dict[str, BackendCapability] = {}

    def register(self, capability: BackendCapability) -> None:
        self._backends[capability.backend_id] = capability

    def evaluate(
        self,
        backend_id: str,
        source_format: str,
        camera_model: str,
        platform: PlatformTarget,
    ) -> CapabilityDecision:
        backend = self._backends.get(backend_id)
        if backend is None:
            return CapabilityDecision(
                backend_id=backend_id,
                status="UNAVAILABLE",
                reasons=[f"unknown backend: {backend_id}"],
                capabilities={},
            )
        normalized_format = source_format.lower().lstrip(".")
        capabilities = {
            "decode": backend.decode_capabilities.get(normalized_format, "UNAVAILABLE"),
            "stitch": backend.stitch_capabilities.get(normalized_format, "NOT_REQUIRED"),
            "imu": backend.imu_capabilities.get(normalized_format, "UNAVAILABLE"),
            "stabilization": backend.stabilization_capabilities.get(normalized_format, "UNAVAILABLE"),
            "color": backend.color_capabilities.get(normalized_format, "UNCHECKED"),
        }
        reasons: List[str] = []
        unavailable = False
        if normalized_format not in backend.supported_source_formats:
            unavailable = True
            reasons.append(f"unsupported source format: {normalized_format}")
        if "*" not in backend.supported_camera_models and camera_model not in backend.supported_camera_models:
            unavailable = True
            reasons.append(f"unsupported camera model: {camera_model}")
        if platform.key not in backend.supported_platforms:
            unavailable = True
            reasons.append(f"unsupported platform: {platform.key}")
        if platform.gpu and "*" not in backend.supported_gpu and platform.gpu not in backend.supported_gpu:
            unavailable = True
            reasons.append(f"unsupported gpu: {platform.gpu}")
        if unavailable:
            return CapabilityDecision(
                backend_id=backend_id,
                status="UNAVAILABLE",
                reasons=reasons,
                capabilities=capabilities,
            )
        platform_status = backend.platform_status.get(platform.key, "UNCHECKED")
        if platform_status == "UNCHECKED":
            reasons.append(f"backend is not verified on {platform.key}")
        if capabilities["decode"] == "UNAVAILABLE":
            return CapabilityDecision(
                backend_id=backend_id,
                status="UNAVAILABLE",
                reasons=[f"decode unavailable for {normalized_format}"],
                capabilities=capabilities,
            )
        return CapabilityDecision(
            backend_id=backend_id,
            status=platform_status,
            reasons=reasons,
            capabilities=capabilities,
        )


def default_capability_registry() -> CapabilityRegistry:
    registry = CapabilityRegistry()
    registry.register(
        BackendCapability(
            backend_id="equirectangular_ffmpeg",
            backend_version="0.1.0",
            supported_source_formats=["mp4", "mov"],
            supported_camera_models=["*"],
            supported_platforms=["windows-x64", "linux-x64", "macos-arm64"],
            supported_gpu=["*"],
            platform_status={
                "windows-x64": "AVAILABLE",
                "linux-x64": "AVAILABLE",
                "macos-arm64": "AVAILABLE",
            },
            decode_capabilities={"mp4": "AVAILABLE", "mov": "AVAILABLE"},
            stitch_capabilities={"mp4": "NOT_REQUIRED", "mov": "NOT_REQUIRED"},
            imu_capabilities={"mp4": "UNAVAILABLE", "mov": "UNAVAILABLE"},
            stabilization_capabilities={"mp4": "UNAVAILABLE", "mov": "UNAVAILABLE"},
            color_capabilities={"mp4": "UNCHECKED", "mov": "UNCHECKED"},
        )
    )
    registry.register(
        BackendCapability(
            backend_id="openosv",
            backend_version="54b326a43c642fdcfe3e9c44e13d602513559935",
            supported_source_formats=["osv"],
            supported_camera_models=["Osmo 360"],
            supported_platforms=["windows-x64", "linux-x64", "macos-arm64"],
            supported_gpu=["*"],
            platform_status={
                "windows-x64": "UNCHECKED",
                "linux-x64": "UNCHECKED",
                "macos-arm64": "AVAILABLE",
            },
            decode_capabilities={"osv": "AVAILABLE"},
            stitch_capabilities={"osv": "AVAILABLE"},
            imu_capabilities={"osv": "AVAILABLE"},
            stabilization_capabilities={"osv": "AVAILABLE"},
            color_capabilities={"osv": "UNCHECKED"},
        )
    )
    registry.register(
        BackendCapability(
            backend_id="insv_studio",
            backend_version="0.0.4",
            supported_source_formats=["insv"],
            supported_camera_models=["X5"],
            supported_platforms=["macos-arm64", "linux-x64"],
            supported_gpu=["apple", "vulkan", "cpu"],
            platform_status={"macos-arm64": "AVAILABLE", "linux-x64": "UNCHECKED"},
            decode_capabilities={"insv": "AVAILABLE"},
            stitch_capabilities={"insv": "AVAILABLE"},
            imu_capabilities={"insv": "AVAILABLE"},
            stabilization_capabilities={"insv": "AVAILABLE"},
            color_capabilities={"insv": "UNCHECKED"},
        )
    )
    registry.register(
        BackendCapability(
            backend_id="insta360_official_sdk",
            backend_version="UNPINNED_UNVERIFIED",
            supported_source_formats=["insv"],
            supported_camera_models=["X5"],
            supported_platforms=["windows-x64", "linux-x64"],
            supported_gpu=["discrete", "nvidia", "amd"],
            platform_status={"windows-x64": "UNCHECKED", "linux-x64": "UNCHECKED"},
            decode_capabilities={"insv": "UNCHECKED"},
            stitch_capabilities={"insv": "UNCHECKED"},
            imu_capabilities={"insv": "UNCHECKED"},
            stabilization_capabilities={"insv": "UNCHECKED"},
            color_capabilities={"insv": "UNCHECKED"},
        )
    )
    return registry
