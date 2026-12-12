"""End-to-end interoperability pipeline.

The engine composes L1 forensics, L2 codecs, L3 adapters, L4 canonical model,
L5 translation and L6 validation.  It never claims host or visual verification
without evidence.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from pydantic import Field

from uep.interchange.adapters.base import AdapterCapabilities, AdapterContext
from uep.interchange.adapters.registry import AdapterRegistry, default_adapter_registry
from uep.interchange.codecs.base import (
    Authorization,
    CodecContext,
    DecodedPayload,
    SourceData,
)
from uep.interchange.codecs.host_bridge import HostBridgeProvider
from uep.interchange.codecs.registry import CodecRegistry, default_codec_registry
from uep.interchange.errors import AdapterUnavailable, CodecBlocked, InteropError
from uep.interchange.forensics.report import ProjectIntakeReport
from uep.interchange.forensics.scanner import ProjectScanner
from uep.interchange.limits import ScanLimits
from uep.interchange.media.relink import MediaRelinker, RelinkReport, apply_media_policy
from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import GateStatus, ProtectionStatus
from uep.interchange.model.project import CanonicalProject, NestedItem
from uep.interchange.receipts.proof_bundle import ProofBundle
from uep.interchange.receipts.translation import InteropTranslationReceipt
from uep.interchange.spatial_delivery import (
    E1BakeRequest,
    SpatialDeliveryLevel,
    SpatialDeliveryPlan,
    annotate_project,
    apply_e2_reframe,
    execute_e1_bake,
    plan_spatial_delivery,
)
from uep.interchange.translation.compiler import CompilationResult, TranslationCompiler
from uep.interchange.translation.loss_policy import LossPolicy, TranslationOptions
from uep.interchange.translation.nested import flatten_nested_timelines, has_nested_items
from uep.interchange.translation.package_builder import PackageManifest, ProjectPackageBuilder
from uep.interchange.translation.plan import TranslationPlan, TranslationPlanner
from uep.interchange.validation.engine import ValidationEngine, ValidationResult
from uep.interchange.validation.host import HostEvidence, HostValidator
from uep.interchange.validation.merge import MergeResult, MergeStrategy, ThreeWayMerger
from uep.interchange.validation.structural import ProjectDiff, ProjectDiffer
from uep.interchange.validation.visual import (
    AudioComparison,
    VisualComparison,
    compare_audio,
    compare_frames,
)


class ConversionOptions(InteropModel):
    target_application: str
    target_version: Optional[str] = None
    target_format: Optional[str] = None
    loss_policy: LossPolicy = LossPolicy.STRICT
    allow_approximate: bool = False
    allow_bake: bool = False
    allow_drop: bool = False
    flatten_nested: bool = False
    bake_media: bool = True
    bake_handle_ns: int = 0
    bake_width: int = 640
    bake_height: int = 360
    compile_e2_reframe: bool = False
    media_policy: str = "relink"
    search_roots: List[str] = Field(default_factory=list)
    force: bool = False
    host_evidence_path: Optional[str] = None
    visual_reference: Optional[str] = None
    visual_candidate: Optional[str] = None
    audio_reference: Optional[str] = None
    audio_candidate: Optional[str] = None


class DecodedSummary(InteropModel):
    provider: str
    container: str
    compression: str
    encoding: str
    media_type: str
    sha256: str
    warnings: List[str] = Field(default_factory=list)


class AnalysisResult(InteropModel):
    schema_: str = Field(default="uep.analysis-result/1", alias="schema")
    status: str = "UNKNOWN"
    intake: ProjectIntakeReport
    decoded: Optional[DecodedSummary] = None
    source_adapter: Optional[str] = None
    adapter: Optional[AdapterCapabilities] = None
    project: Optional[CanonicalProject] = None
    warnings: List[str] = Field(default_factory=list)


class ConversionResult(InteropModel):
    schema_: str = Field(default="uep.conversion-result/1", alias="schema")
    status: str = "UNKNOWN"
    artifact_status: str = "NONE"
    structural_status: str = "UNCHECKED"
    semantic_status: str = "UNCHECKED"
    host_status: str = "UNCHECKED"
    visual_status: str = "UNCHECKED"
    audio_status: str = "UNCHECKED"
    acceptance_status: str = "UNCHECKED"
    intake: ProjectIntakeReport
    plan: Optional[TranslationPlan] = None
    receipt: Optional[InteropTranslationReceipt] = None
    proof_bundle: Optional[ProofBundle] = None
    manifest: Optional[PackageManifest] = None
    output_directory: Optional[str] = None
    project_file: Optional[str] = None
    source_project: Optional[CanonicalProject] = Field(default=None, exclude=True)
    target_project: Optional[CanonicalProject] = Field(default=None, exclude=True)
    validation: Optional[ValidationResult] = Field(default=None, exclude=True)
    spatial_delivery: Optional[SpatialDeliveryPlan] = None
    e1_bake_requests: List[E1BakeRequest] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class ReadbackResult(InteropModel):
    schema_: str = Field(default="uep.interop-readback/1", alias="schema")
    status: str = "UNCHECKED"
    source_project_id: Optional[str] = None
    target_project_id: Optional[str] = None
    diff: Optional[ProjectDiff] = None
    applied: bool = False
    read_only: bool = True
    warnings: List[str] = Field(default_factory=list)
    details: Dict[str, Any] = Field(default_factory=dict)


def _host_evidence(path: Optional[str]) -> List[HostEvidence]:
    if not path:
        return []
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    values = payload if isinstance(payload, list) else [payload]
    return [HostEvidence.model_validate(value) for value in values]


def _exchange_application(path: Path, application: Optional[str]) -> Optional[str]:
    """Map a host application name to the adapter that actually reads the file.

    Premiere and Resolve native adapters do not parse FCP7 XML noise; the
    exchange adapter is chosen by the file contract, not by the host name.
    """

    suffix = path.suffix.lower()
    if suffix == ".fcpxml":
        return "final-cut"
    if suffix in (".otio", ".otioz", ".otiod"):
        return "otio"
    if suffix == ".insprj":
        return "insta360"
    if suffix == ".xml" and application in (None, "premiere", "fcp7-xml", "fcp7_xml", "resolve"):
        return "fcp7-xml"
    if suffix == ".json" and application in ("jianying", "capcut", "dji"):
        return application
    return application


class InteropEngine:
    def __init__(
        self,
        *,
        codecs: Optional[CodecRegistry] = None,
        adapters: Optional[AdapterRegistry] = None,
        scanner: Optional[ProjectScanner] = None,
        limits: Optional[ScanLimits] = None,
    ):
        self.limits = limits or ScanLimits()
        self.codecs = codecs or default_codec_registry()
        self.adapters = adapters or default_adapter_registry()
        self.scanner = scanner or ProjectScanner(self.limits)
        self.planner = TranslationPlanner()
        self.compiler = TranslationCompiler()
        self.validator = ValidationEngine()
        self.packager = ProjectPackageBuilder()

    # -- Inspection and analysis --------------------------------------------

    def inspect(self, path: Path) -> ProjectIntakeReport:
        return self.scanner.scan(path)

    def analyze(
        self,
        path: Path,
        *,
        application: Optional[str] = None,
        authorization: Optional[Authorization] = None,
    ) -> AnalysisResult:
        intake = self.inspect(path)
        if intake.detection.protection_status in (
            ProtectionStatus.ENCRYPTED_CONFIRMED,
            ProtectionStatus.PROTECTED_CONTAINER,
        ) and not (authorization is not None and authorization.granted):
            return AnalysisResult(
                status="BLOCKED",
                intake=intake,
                warnings=[
                    "project is encrypted or protected; use an official SDK, an authorized local codec, "
                    "or export an interchange project from the source application",
                    *intake.warnings,
                ],
            )
        try:
            source = SourceData.from_path(path, self.limits)
            context = CodecContext(
                limits=self.limits,
                authorization=authorization,
                application_hint=application or intake.detection.application,
            )
            decoded = self.codecs.decode(source, context)
        except InteropError as error:
            return AnalysisResult(
                status="BLOCKED",
                intake=intake,
                warnings=[str(error), *intake.warnings],
            )
        adapter = self.adapters.get(application) if application else None
        try:
            adapter = adapter or self.adapters.select(decoded, application)
            adapter_context = AdapterContext(
                source_path=str(path.resolve()),
                source_application=adapter.application,
                source_version=intake.detection.version,
                platform=intake.detection.platform,
                target_application=application,
            )
            project = adapter.parse(decoded, adapter_context)
        except AdapterUnavailable as error:
            return AnalysisResult(
                status="RESEARCH_ONLY" if "research" in str(error).lower() else "UNSUPPORTED",
                intake=intake,
                decoded=self._decoded_summary(decoded),
                source_adapter=adapter.application if adapter else None,
                adapter=adapter.capabilities() if adapter else None,
                warnings=[str(error), *intake.warnings],
            )
        except InteropError as error:
            return AnalysisResult(
                status="BLOCKED",
                intake=intake,
                decoded=self._decoded_summary(decoded),
                source_adapter=adapter.application if adapter else None,
                adapter=adapter.capabilities() if adapter else None,
                warnings=[str(error), *intake.warnings],
            )
        except Exception as error:  # noqa: BLE001 - third-party adapter boundary
            return AnalysisResult(
                status="BLOCKED",
                intake=intake,
                decoded=self._decoded_summary(decoded),
                source_adapter=adapter.application if adapter else None,
                adapter=adapter.capabilities() if adapter else None,
                warnings=[f"{type(error).__name__}: {error}", *intake.warnings],
            )
        return AnalysisResult(
            status="ANALYZED",
            intake=intake,
            decoded=self._decoded_summary(decoded),
            source_adapter=adapter.application,
            adapter=adapter.capabilities(),
            project=project,
            warnings=list(intake.warnings),
        )

    @staticmethod
    def _decoded_summary(decoded: DecodedPayload) -> DecodedSummary:
        return DecodedSummary(
            provider=decoded.provider,
            container=decoded.container,
            compression=decoded.compression,
            encoding=decoded.encoding,
            media_type=decoded.media_type,
            sha256=decoded.sha256,
            warnings=decoded.warnings,
        )

    # -- Conversion ---------------------------------------------------------

    def _bridge_options(
        self,
        target_application: str,
        adapter_options: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        merged = dict(adapter_options or {})
        bridge_key = {
            "premiere": "premiere_uxp_bridge",
            "resolve": "resolve_bridge",
        }.get(target_application)
        if bridge_key and bridge_key not in merged:
            for provider in self.codecs.providers():
                if isinstance(provider, HostBridgeProvider):
                    for bridge in provider.bridges():
                        if bridge.application == target_application:
                            merged[bridge_key] = bridge
                            break
        return merged

    def convert(
        self,
        source_path: Path,
        output_directory: Path,
        options: ConversionOptions,
        *,
        authorization: Optional[Authorization] = None,
        adapter_options: Optional[Dict[str, Any]] = None,
        progress_callback: Optional[Callable[[str, float], None]] = None,
    ) -> ConversionResult:
        def report(stage: str, progress: float) -> None:
            if progress_callback is not None:
                progress_callback(stage, progress)

        report("forensics", 0.05)
        analysis = self.analyze(source_path, authorization=authorization)
        report("analyze", 0.2)
        if analysis.project is None or analysis.source_adapter is None:
            return ConversionResult(
                status=analysis.status,
                intake=analysis.intake,
                warnings=analysis.warnings,
            )
        target_adapter = self.adapters.get(options.target_application)
        if target_adapter is None:
            return ConversionResult(
                status="UNSUPPORTED",
                intake=analysis.intake,
                source_project=analysis.project,
                warnings=[f"no adapter for target application: {options.target_application}"],
            )
        source_adapter = self.adapters.get(analysis.source_adapter)
        if source_adapter is None:
            return ConversionResult(
                status="UNSUPPORTED",
                intake=analysis.intake,
                source_project=analysis.project,
                warnings=[f"source adapter disappeared: {analysis.source_adapter}"],
            )
        requested_format = (options.target_format or target_adapter.default_format or "").lower()
        source_project = analysis.project
        nested_warnings: List[str] = []
        if has_nested_items(source_project) and requested_format not in (
            "otio",
            "otio_json",
            "otioz",
        ):
            if not options.flatten_nested:
                return ConversionResult(
                    status="BLOCKED",
                    intake=analysis.intake,
                    source_project=source_project,
                    warnings=[
                        "nested timelines are supported natively only for OTIO targets (otio_json/otioz); "
                        "choose an OTIO target format or pass flatten_nested=True (--flatten-nested) to expand compound tracks explicitly"
                    ],
                )
            source_project, nested_warnings = flatten_nested_timelines(source_project)
        report("plan", 0.35)
        translation_options = TranslationOptions(
            loss_policy=options.loss_policy,
            allow_approximate=options.allow_approximate,
            allow_bake=options.allow_bake,
            allow_drop=options.allow_drop,
            media_policy=options.media_policy,
        )
        context = AdapterContext(
            source_path=str(source_path.resolve()),
            source_application=source_adapter.application,
            source_version=analysis.intake.detection.version,
            platform=analysis.intake.detection.platform,
            target_application=target_adapter.application,
            target_version=options.target_version,
            target_format=options.target_format,
            options=self._bridge_options(target_adapter.application, adapter_options),
        )
        plan = self.planner.plan(
            source_project,
            source_adapter,
            target_adapter,
            options=translation_options,
            context=context,
        )
        if not plan.can_proceed:
            return ConversionResult(
                status="BLOCKED",
                intake=analysis.intake,
                plan=plan,
                source_project=source_project,
                warnings=[conflict.message for conflict in plan.conflicts],
            )

        # Relink media BEFORE spatial baking and compilation so the compiled project
        # actually receives verified relinked or copied paths.
        report("media_relink", 0.42)
        project_root = (
            source_path.resolve().parent if source_path.is_file() else source_path.resolve()
        )
        media_report = MediaRelinker(
            [Path(path) for path in options.search_roots]
        ).relink(source_project, project_root=project_root)

        extra_files: Dict[str, Path] = {}
        extra_json: Dict[str, Any] = {}
        policy_warnings: List[str] = []
        package_root_for_uris = None if requested_format == "otioz" else output_directory.resolve()
        try:
            conversion_project, copied_media, policy_warnings = apply_media_policy(
                source_project,
                media_report,
                options.media_policy,
                final_package_root=package_root_for_uris,
            )
            extra_files.update(copied_media)
        except InteropError as error:
            return ConversionResult(
                status="BLOCKED",
                intake=analysis.intake,
                plan=plan,
                source_project=analysis.project,
                warnings=[str(error)],
            )

        delivery = plan_spatial_delivery(conversion_project, target_adapter.capabilities())
        bake_requests: List[E1BakeRequest] = []
        spatial_warnings: List[str] = []
        with tempfile.TemporaryDirectory(prefix="uep-e1-bake-") as bake_stage_dir:
            if delivery is not None:
                if delivery.level == SpatialDeliveryLevel.E1:
                    bake_exec = execute_e1_bake(
                        conversion_project,
                        delivery,
                        Path(bake_stage_dir),
                        final_package_root=package_root_for_uris,
                        render_media=options.bake_media,
                        handle_ns=options.bake_handle_ns,
                        output_width=options.bake_width,
                        output_height=options.bake_height,
                    )
                    conversion_project = bake_exec.project
                    delivery = bake_exec.plan
                    bake_requests = bake_exec.requests
                    extra_files.update(bake_exec.baked_files)
                    spatial_warnings.extend(bake_exec.warnings)
                    extra_json["spatial/e1_bake_requests.json"] = [
                        req.model_dump(mode="json", by_alias=True) for req in bake_requests
                    ]
                else:
                    conversion_project = annotate_project(conversion_project, delivery)
                if options.compile_e2_reframe:
                    conversion_project, e2_comps = apply_e2_reframe(
                        conversion_project, target_adapter.application
                    )
                    if e2_comps:
                        extra_json["spatial/e2_reframe.json"] = [
                            comp.model_dump(mode="json", by_alias=True) for comp in e2_comps
                        ]
                        for comp in e2_comps:
                            spatial_warnings.extend(comp.warnings)
                extra_json["spatial/delivery_plan.json"] = delivery

            report("compile", 0.55)
            try:
                compilation = self.compiler.compile(conversion_project, plan, target_adapter, context)
            except InteropError as error:
                return ConversionResult(
                    status="BLOCKED",
                    intake=analysis.intake,
                    plan=plan,
                    source_project=analysis.project,
                    warnings=[
                        str(error),
                        *([error.details.get("reason")] if error.details.get("reason") else []),
                    ],
                )
            except Exception as error:  # noqa: BLE001 - target adapter boundary
                return ConversionResult(
                    status="BLOCKED",
                    intake=analysis.intake,
                    plan=plan,
                    source_project=analysis.project,
                    warnings=[f"{type(error).__name__}: {error}"],
                )
            report("validate", 0.75)
            host = HostValidator(_host_evidence(options.host_evidence_path))
            visual: Optional[VisualComparison] = None
            if options.visual_reference and options.visual_candidate:
                visual = compare_frames(
                    Path(options.visual_reference), Path(options.visual_candidate)
                )
            audio: Optional[AudioComparison] = None
            if options.audio_reference and options.audio_candidate:
                audio = compare_audio(
                    Path(options.audio_reference), Path(options.audio_candidate)
                )
            validation = self.validator.validate(
                conversion_project,
                compilation.target_project,
                plan,
                visual=visual,
                audio=audio,
                host=host,
                media_status=media_report.status,
                generated_sha256=hashlib.sha256(compilation.generated.data).hexdigest(),
                generated_path=str(output_directory.resolve() / compilation.generated.filename),
            )
            manifest = self.packager.build(
                output_directory,
                compilation,
                validation.receipt,
                validation.proof_bundle,
                media_report=media_report,
                extra_files=extra_files or None,
                extra_json=extra_json or None,
                force=options.force,
            )
        packaged_proof = validation.proof_bundle
        proof_file = output_directory.resolve() / "receipts" / "proof_bundle.json"
        if proof_file.is_file():
            packaged_proof = ProofBundle.model_validate_json(proof_file.read_text(encoding="utf-8"))
        report("package", 0.95)
        warnings = (
            list(analysis.warnings)
            + nested_warnings
            + policy_warnings
            + list(compilation.warnings)
            + list(validation.warnings)
            + (list(delivery.warnings) if delivery else [])
            + [w for w in spatial_warnings if not delivery or w not in delivery.warnings]
        )
        overall = validation.receipt.overall
        if overall == "PASS":
            status = "DELIVERED"
            acceptance_status = "PASS"
        elif overall == "PARTIAL":
            status = "PARTIAL"
            acceptance_status = "PARTIAL"
        else:
            status = "PARTIAL"
            acceptance_status = "FAIL"
        artifact_status = (
            "GENERATED"
            if manifest is not None and manifest.project_file
            else "NONE"
        )
        report("delivered", 1.0)
        return ConversionResult(
            status=status,
            artifact_status=artifact_status,
            structural_status=validation.receipt.structural_validation.value,
            semantic_status=validation.receipt.semantic_validation.value,
            host_status=validation.receipt.host_validation.value,
            visual_status=validation.receipt.visual_parity.value,
            audio_status=validation.receipt.audio_parity.value,
            acceptance_status=acceptance_status,
            intake=analysis.intake,
            plan=plan,
            receipt=validation.receipt,
            proof_bundle=packaged_proof,
            manifest=manifest,
            output_directory=str(output_directory.resolve()),
            project_file=manifest.project_file,
            source_project=analysis.project,
            target_project=compilation.target_project,
            validation=validation,
            spatial_delivery=delivery,
            e1_bake_requests=bake_requests,
            warnings=warnings,
        )

    # -- Validation and diff ------------------------------------------------

    def validate_conversion(
        self,
        source_path: Path,
        target_path: Path,
        *,
        target_application: Optional[str] = None,
        options: Optional[ConversionOptions] = None,
        search_roots: Optional[List[str]] = None,
        host_evidence_path: Optional[str] = None,
        visual_reference: Optional[str] = None,
        visual_candidate: Optional[str] = None,
        audio_reference: Optional[str] = None,
        audio_candidate: Optional[str] = None,
    ) -> ValidationResult:
        source = self.analyze(source_path)
        target = self.analyze(
            target_path, application=_exchange_application(target_path, target_application)
        )
        if source.project is None or source.source_adapter is None:
            raise InteropError("source project could not be analyzed")
        target_adapter = self.adapters.get(
            _exchange_application(target_path, target_application)
            or (target.source_adapter or "")
        )
        source_adapter = self.adapters.get(source.source_adapter)
        if target_adapter is None or source_adapter is None:
            raise InteropError("source or target adapter is unavailable")
        if target.project is None:
            raise InteropError("target project could not be analyzed")
        translation_options = TranslationOptions(
            loss_policy=options.loss_policy if options else LossPolicy.ALLOW_APPROXIMATE,
            allow_approximate=options.allow_approximate if options else True,
            allow_bake=options.allow_bake if options else True,
            allow_drop=options.allow_drop if options else False,
        )
        context = AdapterContext(
            source_path=str(source_path.resolve()),
            target_application=target_adapter.application,
            target_format=target_adapter.default_format,
        )
        plan = self.planner.plan(
            source.project,
            source_adapter,
            target_adapter,
            options=translation_options,
            context=context,
        )
        roots = [Path(p) for p in (search_roots or (options.search_roots if options else []))]
        media_report = MediaRelinker(roots).relink(
            source.project,
            project_root=source_path.resolve().parent if source_path.is_file() else source_path.resolve(),
        )
        visual = (
            compare_frames(Path(visual_reference), Path(visual_candidate))
            if visual_reference and visual_candidate
            else None
        )
        audio = (
            compare_audio(Path(audio_reference), Path(audio_candidate))
            if audio_reference and audio_candidate
            else None
        )
        return self.validator.validate(
            source.project,
            target.project,
            plan,
            visual=visual,
            audio=audio,
            host=HostValidator(_host_evidence(host_evidence_path)),
            media_status=media_report.status,
            generated_sha256=target.decoded.sha256 if target.decoded else None,
            generated_path=str(target_path.resolve()),
        )

    def _load_canonical_project(self, path: Path) -> Optional[CanonicalProject]:
        if path.is_file() and path.suffix.lower() == ".json":
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("schema") == "uep.canonical-project/1":
                    return CanonicalProject.model_validate(raw)
            except (OSError, ValueError):
                pass
        analyzed = self.analyze(path)
        return analyzed.project

    def diff(self, source_path: Path, target_path: Path) -> ProjectDiff:
        source_project = self._load_canonical_project(source_path)
        target_project = self._load_canonical_project(target_path)
        if source_project is None:
            raise InteropError("source project could not be analyzed")
        if target_project is None:
            raise InteropError("target project could not be analyzed")
        return ProjectDiffer().diff(source_project, target_project)

    def merge(
        self,
        base_path: Path,
        ours_path: Path,
        theirs_path: Path,
        *,
        strategy: MergeStrategy = "manual",
        output_path: Optional[Path] = None,
    ) -> MergeResult:
        """Three-way merge of base, local (ours) and host readback (theirs)."""

        base_project = self._load_canonical_project(base_path)
        ours_project = self._load_canonical_project(ours_path)
        theirs_project = self._load_canonical_project(theirs_path)
        if base_project is None or ours_project is None or theirs_project is None:
            raise InteropError("base, ours and theirs projects must all be analyzable for three-way merge")
        result = ThreeWayMerger().merge(base_project, ours_project, theirs_project, strategy=strategy)
        if output_path is not None and result.merged_project is not None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(
                json.dumps(
                    result.merged_project.model_dump(mode="json", by_alias=True),
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
        return result

    def readback(
        self,
        source_path: Path,
        modified_path: Path,
        *,
        target_application: Optional[str] = None,
        apply: bool = False,
    ) -> ReadbackResult:
        is_uep_project = False
        if apply and source_path.is_dir() and (source_path / "manifest.json").is_file():
            try:
                manifest_payload = json.loads((source_path / "manifest.json").read_text(encoding="utf-8"))
                is_uep_project = (
                    isinstance(manifest_payload, dict)
                    and manifest_payload.get("schema") != "uep.interop-package/1"
                    and "uep_version" in manifest_payload
                )
            except (OSError, json.JSONDecodeError):
                is_uep_project = False
        if is_uep_project:
            from uep.project import UEPProject
            from uep.roundtrip import readback_timeline

            legacy_target = {
                "fcp7-xml": "premiere",
                "fcp7_xml": "premiere",
                "premiere": "premiere",
                "resolve": "resolve",
                "otio": "resolve",
                "final-cut": "final-cut",
            }.get(target_application or "", target_application or "premiere")
            report = readback_timeline(
                UEPProject.open(source_path), legacy_target, modified_path, apply=True
            )
            return ReadbackResult(
                status=str(report.get("status", "UNCHECKED")),
                applied=bool(report.get("applied", False)),
                read_only=False,
                warnings=list(report.get("conflicts", [])),
                details=report,
            )
        source = self.analyze(source_path)
        target = self.analyze(modified_path, application=_exchange_application(modified_path, target_application))
        if source.project is None:
            raise InteropError("source project could not be analyzed")
        if target.project is None:
            return ReadbackResult(
                status="BLOCKED",
                source_project_id=source.project.project_id,
                warnings=target.warnings,
            )
        diff = ProjectDiffer().diff(source.project, target.project)
        warnings = [
            "interop readback is a structural diff; applying changes to a .uep package requires the UEP roundtrip path"
        ]
        if apply:
            warnings.append("apply was requested for a non-UEP source; no project was modified")
        return ReadbackResult(
            status="PASS",
            source_project_id=source.project.project_id,
            target_project_id=target.project.project_id,
            diff=diff,
            applied=False,
            read_only=True,
            warnings=warnings,
        )

    # -- Capabilities -------------------------------------------------------

    def capabilities(self, application: Optional[str] = None) -> List[AdapterCapabilities]:
        return self.adapters.capabilities(application)

    def codec_capabilities(self) -> List[dict]:
        return self.codecs.describe()

    def feature_matrix(self) -> dict:
        return self.adapters.matrix()
