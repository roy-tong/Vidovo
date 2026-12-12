import math
import wave
from pathlib import Path

import numpy as np
from PIL import Image

from uep.interchange.model.enums import GateStatus
from uep.interchange.model.project import (
    CanonicalProject,
    ClipItem,
    MediaAsset,
    MediaRepresentation,
    ProjectIdentity,
    TimeRange,
    TimeValue,
    Timebase,
    Timeline,
    Track,
)
from uep.interchange.translation import TranslationOptions, TranslationPlanner
from uep.interchange.translation.loss_policy import LossPolicy
from uep.interchange.validation import (
    HostEvidence,
    HostValidator,
    ProjectDiffer,
    RoundtripValidator,
    SemanticValidator,
    StructuralValidator,
    compare_audio,
    compare_frames,
)
from uep.interchange.adapters import AdapterContext, default_adapter_registry


def _project(name: str = "Basic Cut", duration: int = 120) -> CanonicalProject:
    timebase = Timebase(num=24)
    time_range = TimeRange(
        start=TimeValue(value=0, timebase=timebase),
        duration=TimeValue(value=duration, timebase=timebase),
    )
    asset = MediaAsset(
        asset_id="asset_1",
        uri="file:///fixtures/media/shot_a.mp4",
        media_type="mp4",
        duration_ns=10_000_000_000,
        width=1920,
        height=1080,
        frame_rate=timebase,
    )
    representation = MediaRepresentation(
        representation_id="representation_1",
        asset_id="asset_1",
        uri=asset.uri,
        duration_ns=asset.duration_ns,
        width=1920,
        height=1080,
        frame_rate=timebase,
    )
    clip = ClipItem(
        clip_id="clip_1",
        name="Shot A",
        media_representation_id="representation_1",
        source_range=time_range,
        record_range=time_range,
    )
    timeline = Timeline(
        timeline_id="timeline_1",
        name=name,
        tracks=[Track(track_id="track_1", name="V1", kind="video", items=[clip])],
        frame_rate=timebase,
    )
    return CanonicalProject(
        project_id=f"project_{name.lower().replace(' ', '_')}",
        name=name,
        source=ProjectIdentity(
            project_id="project_1",
            name=name,
            source_application="premiere",
        ),
        timelines=[timeline],
        media_assets=[asset],
        media_representations=[representation],
    )


def test_structural_validation_passes_for_identical_projects():
    report = StructuralValidator().validate(_project(), _project())

    assert report.status == GateStatus.PASS
    assert all(check.status == GateStatus.PASS for check in report.checks)


def test_structural_validation_fails_for_different_clip_duration():
    report = StructuralValidator().validate(_project(duration=120), _project(duration=100))

    assert report.status == GateStatus.FAIL
    assert any(check.name == "source_ranges" and check.status == GateStatus.FAIL for check in report.checks)


def test_project_diff_reports_trim_and_move():
    source = _project(duration=120)
    target = _project(duration=100)
    target_clip = target.all_clips()[0]
    moved = target_clip.model_copy(
        update={
            "record_range": TimeRange(
                start=TimeValue(value=24, timebase=Timebase(num=24)),
                duration=TimeValue(value=100, timebase=Timebase(num=24)),
            )
        }
    )
    target = target.model_copy(
        update={
            "timelines": [
                target.primary_timeline.model_copy(
                    update={
                        "tracks": [
                            target.primary_timeline.tracks[0].model_copy(update={"items": [moved]})
                        ]
                    }
                )
            ]
        }
    )

    diff = ProjectDiffer().diff(source, target)
    types = {operation.type for operation in diff.operations}

    assert "clip_trimmed" in types
    assert "clip_moved" in types


def test_semantic_validation_passes_for_identical_projects():
    project = _project()
    adapters = default_adapter_registry()
    source_adapter = adapters.get("premiere")
    target_adapter = adapters.get("premiere")
    plan = TranslationPlanner().plan(
        project,
        source_adapter,
        target_adapter,
        options=TranslationOptions(
            loss_policy=LossPolicy.ALLOW_APPROXIMATE,
            allow_approximate=True,
            allow_bake=True,
        ),
        context=AdapterContext(target_format="fcp7_xml"),
    )

    report = SemanticValidator().validate(plan, project, project)

    assert report.status == GateStatus.PASS


def test_visual_comparison_passes_for_identical_frames(tmp_path):
    array = np.zeros((16, 16, 3), dtype=np.uint8)
    reference = tmp_path / "reference.png"
    candidate = tmp_path / "candidate.png"
    Image.fromarray(array).save(reference)
    Image.fromarray(array).save(candidate)

    comparison = compare_frames(reference, candidate)

    assert comparison.status == GateStatus.PASS
    assert comparison.mae == 0.0


def test_visual_comparison_fails_for_different_frames(tmp_path):
    reference = tmp_path / "reference.png"
    candidate = tmp_path / "candidate.png"
    Image.fromarray(np.zeros((16, 16, 3), dtype=np.uint8)).save(reference)
    Image.fromarray(np.full((16, 16, 3), 255, dtype=np.uint8)).save(candidate)

    comparison = compare_frames(reference, candidate)

    assert comparison.status == GateStatus.FAIL
    assert comparison.mae > 0


def _write_wav(path: Path, samples: np.ndarray, rate: int = 8000) -> None:
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes((samples * 32767).astype("<i2").tobytes())


def test_audio_comparison_passes_for_identical_waveforms(tmp_path):
    samples = np.sin(2 * math.pi * 440 * np.arange(8000) / 8000)
    reference = tmp_path / "reference.wav"
    candidate = tmp_path / "candidate.wav"
    _write_wav(reference, samples)
    _write_wav(candidate, samples)

    comparison = compare_audio(reference, candidate)

    assert comparison.status == GateStatus.PASS
    assert comparison.correlation > 0.99


def test_host_validator_requires_all_operations():
    # Bare owner_declared evidence without file/hash/version/run_id stays UNCHECKED
    bare = HostValidator(
        [
            HostEvidence(application="premiere", operation=operation, status=GateStatus.PASS)
            for operation in HostValidator.REQUIRED_OPERATIONS
        ]
    )
    assert bare.gate() == GateStatus.UNCHECKED

    validator = HostValidator()
    for operation in HostValidator.REQUIRED_OPERATIONS:
        validator.record(
            HostEvidence(
                application="premiere",
                version="26.1.0",
                operation=operation,
                status=GateStatus.PASS,
                file_path=f"/tmp/project-{operation}.prproj",
                before_sha256="sha256:" + "a" * 64,
                after_sha256="sha256:" + "b" * 64,
                run_id="host-run-001",
                provenance="host_observed",
            )
        )

    report = validator.report()
    assert report.status == GateStatus.PASS
    assert report.provenance == "host_observed"

    incomplete = HostValidator(
        [HostEvidence(application="premiere", operation="import", status=GateStatus.PASS)]
    )
    assert incomplete.gate() == GateStatus.UNCHECKED

    failed = HostValidator(
        [
            HostEvidence(application="premiere", operation="import", status=GateStatus.PASS),
            HostEvidence(application="premiere", operation="open", status=GateStatus.FAIL),
        ]
    )
    assert failed.gate() == GateStatus.FAIL


def test_roundtrip_report_keeps_unchecked_gates_visible():
    project = _project()
    adapters = default_adapter_registry()
    plan = TranslationPlanner().plan(
        project,
        adapters.get("premiere"),
        adapters.get("premiere"),
        options=TranslationOptions(loss_policy=LossPolicy.ALLOW_APPROXIMATE, allow_approximate=True),
        context=AdapterContext(target_format="fcp7_xml"),
    )

    report = RoundtripValidator().validate(project, project, plan, media_status=GateStatus.PASS)

    assert report.receipt.overall == "PARTIAL"
    assert report.receipt.host_validation == GateStatus.UNCHECKED
    assert report.receipt.structural_validation == GateStatus.PASS
