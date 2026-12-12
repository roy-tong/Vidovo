"""Round 2 hardening regression tests for UEP project interoperability."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from uep.interchange.adapters.base import AdapterCapabilities, AdapterContext, NativeProjectAdapter
from uep.interchange.adapters.registry import default_adapter_registry
from uep.interchange.codecs.base import Authorization, DecodedPayload
from uep.interchange.forensics.rea_inspect import capture_snapshot, extract_schema
from uep.interchange.limits import ScanLimits
from uep.interchange.model.enums import EvidenceLevel, GateStatus, MappingStatus
from uep.interchange.model.project import CanonicalProject, ProjectIdentity, Timebase, Timeline, Track
from uep.interchange.pipeline import ConversionOptions, InteropEngine
from uep.interchange.translation.plan import FeatureMapper, TranslationPlanner
from uep.interchange.validation.host import HostEvidence, HostValidator


class _StubAdapter(NativeProjectAdapter):
    def __init__(self, app: str, feature_support: dict[str, str], *, native_write: bool = False):
        self.application = app
        self.display_name = app
        self.default_format = "otio_json"
        self._support = feature_support
        self._native_write = native_write

    def probe(self, payload: DecodedPayload):
        return None

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        raise NotImplementedError

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            application=self.application,
            display_name=self.display_name,
            formats=["otio_json", "prproj"],
            read_formats=["otio_json", "prproj"],
            exchange_write_formats=["otio_json"],
            native_write_formats=["prproj"],
            reads=True,
            writes=True,
            native_read=True,
            native_write=self._native_write,
            feature_support=self._support,
            status="AVAILABLE",
        )


def test_three_stage_fidelity_never_upgrades_source_loss_to_exact():
    mapper = FeatureMapper()
    src = _StubAdapter("src", {"effect.keyframes": "APPROXIMATED"})
    dst = _StubAdapter("dst", {"effect.keyframes": "EXACT"})
    assert mapper.map("effect.keyframes", src, dst) == MappingStatus.APPROXIMATED

    src_opaque = _StubAdapter("src", {"effect.effects": "PRESERVED_OPAQUE"})
    dst_exact = _StubAdapter("dst", {"effect.effects": "EXACT"})
    assert mapper.map("effect.effects", src_opaque, dst_exact) == MappingStatus.PRESERVED_OPAQUE

    src_exact = _StubAdapter("src", {"timeline.clips": "EXACT"})
    dst_exact2 = _StubAdapter("dst", {"timeline.clips": "EXACT"})
    assert mapper.map("timeline.clips", src_exact, dst_exact2) == MappingStatus.EXACT


def test_native_write_format_without_host_bridge_blocks_at_plan_stage():
    adapters = default_adapter_registry()
    premiere = adapters.get("premiere")
    resolve = adapters.get("resolve")
    project = CanonicalProject(
        project_id="p-native-1",
        name="Native Plan Test",
        source=ProjectIdentity(
            project_id="p-native-1",
            name="Native Plan Test",
            source_application="otio",
        ),
        timelines=[Timeline(timeline_id="tl-1", name="Main", frame_rate=Timebase(num=24), tracks=[Track(track_id="t1", name="V1", kind="video")])],
    )
    planner = TranslationPlanner()
    plan_pr = planner.plan(
        project,
        adapters.get("otio"),
        premiere,
        context=AdapterContext(target_application="premiere", target_format="prproj"),
    )
    assert not plan_pr.can_proceed
    assert any(c.code == "NATIVE_WRITE_BRIDGE_REQUIRED" for c in plan_pr.conflicts)

    plan_drp = planner.plan(
        project,
        adapters.get("otio"),
        resolve,
        context=AdapterContext(target_application="resolve", target_format="drp"),
    )
    assert not plan_drp.can_proceed
    assert any(c.code == "NATIVE_WRITE_BRIDGE_REQUIRED" for c in plan_drp.conflicts)

    # Supplying an exchange format succeeds in planning
    plan_xml = planner.plan(
        project,
        adapters.get("otio"),
        premiere,
        context=AdapterContext(target_application="premiere", target_format="fcp7_xml"),
    )
    assert not any(c.code == "NATIVE_WRITE_BRIDGE_REQUIRED" for c in plan_xml.conflicts)


def test_host_validator_distinguishes_owner_declared_from_host_observed():
    # owner_declared even with full metadata stays UNCHECKED under strict check
    declared = HostValidator([
        HostEvidence(
            application="resolve",
            version="20.0",
            operation=op,
            status=GateStatus.PASS,
            file_path="/tmp/out.drp",
            after_sha256="sha256:" + "a" * 64,
            run_id="r-1",
            provenance="owner_declared",
        )
        for op in HostValidator.REQUIRED_OPERATIONS
    ])
    rep_decl = declared.report()
    assert rep_decl.status == GateStatus.UNCHECKED
    assert rep_decl.provenance == "owner_declared"

    observed = HostValidator([
        HostEvidence(
            application="resolve",
            version="20.0",
            operation=op,
            status=GateStatus.PASS,
            file_path="/tmp/out.drp",
            before_sha256="sha256:" + "0" * 64,
            after_sha256="sha256:" + "a" * 64,
            run_id="r-2",
            provenance="host_observed",
        )
        for op in HostValidator.REQUIRED_OPERATIONS
    ])
    rep_obs = observed.report()
    assert rep_obs.status == GateStatus.PASS
    assert rep_obs.provenance == "host_observed"


def test_rea_snapshot_caches_media_files_and_extract_schema_rejects_duplicates(tmp_path: Path):
    media = tmp_path / "big_clip.mp4"
    media.write_bytes(b"\x00" * 4096)
    proj = tmp_path / "draft.json"
    proj.write_text('{"a": 1}', encoding="utf-8")

    snap1 = capture_snapshot(tmp_path, limits=ScanLimits(max_file_bytes=2048, max_uncompressed_bytes=8192))
    assert snap1.files["big_clip.mp4"]["fingerprint_mode"] == "stat_only"
    assert snap1.files["draft.json"]["fingerprint_mode"] == "sha256"

    # Incremental snapshot reuses previous cache when unchanged
    snap2 = capture_snapshot(tmp_path, previous=snap1, limits=ScanLimits(max_file_bytes=2048))
    assert snap2.files["draft.json"]["sha256"] == snap1.files["draft.json"]["sha256"]

    # Duplicate content files cannot reach CONFIRMED
    dup = tmp_path / "draft_copy.json"
    dup.write_text('{"a": 1}', encoding="utf-8")
    distinct = tmp_path / "draft_v2.json"
    distinct.write_text('{"a": 2, "b": "hi"}', encoding="utf-8")

    rep_dup = extract_schema(
        [proj, dup], host_confirmed=True, application_version="26.0", host_receipt_id="hr-1"
    )
    assert rep_dup.evidence == EvidenceLevel.OBSERVED
    rep_ok = extract_schema(
        [proj, distinct], host_confirmed=True, application_version="26.0", host_receipt_id="hr-1"
    )
    assert rep_ok.evidence == EvidenceLevel.CONFIRMED
