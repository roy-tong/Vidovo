"""Product workflows for project interoperability.

UEP owns formats, parsing, translation and validation.  This module owns the
user-facing task: inspect, analyze, convert, validate, read back and review.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from uep.interchange.adapters.base import AdapterContext
from uep.interchange.adapters.registry import AdapterRegistry
from uep.interchange.codecs.base import Authorization
from uep.interchange.codecs.registry import CodecRegistry
from uep.interchange.forensics.rea import diff_files as rea_diff_files_impl
from uep.interchange.media.relink import MediaRelinker
from uep.interchange.pipeline import ConversionOptions, InteropEngine
from uep.interchange.translation.loss_policy import LossPolicy, TranslationOptions


def _engine(
    *,
    engine: Optional[InteropEngine] = None,
    codecs: Optional[CodecRegistry] = None,
    adapters: Optional[AdapterRegistry] = None,
) -> InteropEngine:
    if engine is not None:
        return engine
    return InteropEngine(codecs=codecs, adapters=adapters)


def _coerce_authorization(value: Optional[Any]) -> Optional[Authorization]:
    if value is None:
        return None
    if isinstance(value, Authorization):
        return value
    if isinstance(value, dict):
        return Authorization.model_validate(value)
    raise ValueError("authorization must be an Authorization instance or dict")


def _dump(value) -> dict:
    return value.model_dump(mode="json", by_alias=True)


def inspect_project(path: str | Path, *, engine: Optional[InteropEngine] = None) -> dict:
    return _dump(_engine(engine=engine).inspect(Path(path)))


def analyze_project(
    path: str | Path,
    output: Optional[str | Path] = None,
    *,
    authorization: Optional[Any] = None,
    engine: Optional[InteropEngine] = None,
    codecs: Optional[CodecRegistry] = None,
    adapters: Optional[AdapterRegistry] = None,
) -> dict:
    analysis = _engine(engine=engine, codecs=codecs, adapters=adapters).analyze(
        Path(path),
        authorization=_coerce_authorization(authorization),
    )
    payload = _dump(analysis)
    if output is not None and analysis.project is not None:
        destination = Path(output)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(
                analysis.project.model_dump(mode="json", by_alias=True),
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        payload["canonical_project_path"] = str(destination)
    return payload


def convert_project(
    source: str | Path,
    target: str,
    output_directory: str | Path,
    options: Optional[Dict[str, Any]] = None,
    *,
    authorization: Optional[Any] = None,
    adapter_options: Optional[Dict[str, Any]] = None,
    engine: Optional[InteropEngine] = None,
    codecs: Optional[CodecRegistry] = None,
    adapters: Optional[AdapterRegistry] = None,
) -> dict:
    options = dict(options or {})
    opt_auth = options.pop("authorization", None)
    opt_adapter_options = options.pop("adapter_options", None)
    merged_adapter_options = dict(opt_adapter_options or {})
    if adapter_options:
        merged_adapter_options.update(adapter_options)
    auth = _coerce_authorization(authorization if authorization is not None else opt_auth)
    loss_policy = options.pop("loss_policy", LossPolicy.STRICT)
    if isinstance(loss_policy, str):
        loss_policy = LossPolicy(loss_policy)
    conversion = ConversionOptions(
        target_application=target,
        target_version=options.pop("target_version", None),
        target_format=options.pop("target_format", None),
        loss_policy=loss_policy,
        allow_approximate=bool(options.pop("allow_approximate", False)),
        allow_bake=bool(options.pop("allow_bake", False)),
        allow_drop=bool(options.pop("allow_drop", False)),
        flatten_nested=bool(options.pop("flatten_nested", False)),
        bake_media=bool(options.pop("bake_media", True)),
        bake_handle_ns=int(options.pop("bake_handle_ns", 0)),
        bake_width=int(options.pop("bake_width", 640)),
        bake_height=int(options.pop("bake_height", 360)),
        compile_e2_reframe=bool(options.pop("compile_e2_reframe", False)),
        media_policy=str(options.pop("media_policy", "relink")),
        search_roots=[str(value) for value in options.pop("search_roots", [])],
        force=bool(options.pop("force", False)),
        host_evidence_path=options.pop("host_evidence_path", None),
        visual_reference=options.pop("visual_reference", None),
        visual_candidate=options.pop("visual_candidate", None),
        audio_reference=options.pop("audio_reference", None),
        audio_candidate=options.pop("audio_candidate", None),
    )
    if options:
        raise ValueError(f"unknown conversion options: {sorted(options)}")
    return _dump(
        _engine(engine=engine, codecs=codecs, adapters=adapters).convert(
            Path(source),
            Path(output_directory),
            conversion,
            authorization=auth,
            adapter_options=merged_adapter_options or None,
        )
    )


def validate_translation(
    source: str | Path,
    target_path: str | Path,
    application: Optional[str] = None,
    **kwargs,
) -> dict:
    return _dump(
        _engine().validate_conversion(
            Path(source),
            Path(target_path),
            target_application=application,
            **kwargs,
        )
    )


def diff_projects(source: str | Path, target_path: str | Path) -> dict:
    return _dump(_engine().diff(Path(source), Path(target_path)))


def readback_project(
    source: str | Path,
    target: str,
    input_path: str | Path,
    apply: bool = False,
) -> dict:
    return _dump(
        _engine().readback(
            Path(source),
            Path(input_path),
            target_application=target,
            apply=apply,
        )
    )


def get_project_capabilities(application: Optional[str] = None) -> list[dict]:
    capabilities = _engine().capabilities(application)
    return [
        value.model_dump(mode="json", by_alias=True)
        for value in capabilities
    ]


def get_translation_receipt(path: str | Path) -> dict:
    """Read a receipt from a package directory or a receipt JSON file."""

    path = Path(path)
    if path.is_dir():
        path = path / "receipts" / "translation.json"
    return json.loads(path.read_text(encoding="utf-8"))


def relink_media(
    source: str | Path,
    search_roots: Optional[List[str]] = None,
) -> dict:
    """Inspect media bindings and attempt multi-level relink without silent fallback."""

    engine = _engine()
    source_path = Path(source)
    analysis = engine.analyze(source_path)
    if analysis.project is None:
        return {"status": analysis.status, "warnings": analysis.warnings}
    project_root = source_path.resolve().parent if source_path.is_file() else source_path.resolve()
    report = MediaRelinker([Path(p) for p in (search_roots or [])]).relink(
        analysis.project, project_root=project_root
    )
    return _dump(report)


def resolve_translation_conflicts(
    source: str | Path,
    target: str,
    *,
    target_format: Optional[str] = None,
    allow_approximate: bool = False,
    allow_bake: bool = False,
    allow_drop: bool = False,
) -> dict:
    """Preview a translation plan under explicit loss overrides to resolve conflicts."""

    engine = _engine()
    source_path = Path(source)
    analysis = engine.analyze(source_path)
    if analysis.project is None or analysis.source_adapter is None:
        return {"status": analysis.status, "warnings": analysis.warnings}
    source_adapter = engine.adapters.get(analysis.source_adapter)
    target_adapter = engine.adapters.get(target)
    if source_adapter is None or target_adapter is None:
        return {"status": "UNSUPPORTED", "warnings": [f"unsupported adapter for {target}"]}
    plan = engine.planner.plan(
        analysis.project,
        source_adapter,
        target_adapter,
        options=TranslationOptions(
            allow_approximate=allow_approximate,
            allow_bake=allow_bake,
            allow_drop=allow_drop,
        ),
        context=AdapterContext(
            source_path=str(source_path.resolve()),
            source_application=source_adapter.application,
            target_application=target_adapter.application,
            target_format=target_format,
        ),
    )
    return _dump(plan)


def merge_projects(
    base: str | Path,
    ours: str | Path,
    theirs: str | Path,
    *,
    strategy: str = "manual",
    output: Optional[str | Path] = None,
) -> dict:
    """Three-way merge of base, local (ours) and host readback (theirs) projects."""

    return _dump(
        _engine().merge(
            Path(base),
            Path(ours),
            Path(theirs),
            strategy=strategy,  # type: ignore[arg-type]
            output_path=Path(output) if output else None,
        )
    )


def rea_diff_files(
    before: str | Path,
    after: str | Path,
    *,
    ignore_volatile: bool = True,
) -> dict:
    """Structured REA diff between two project snapshots."""

    return _dump(rea_diff_files_impl(Path(before), Path(after), ignore_volatile=ignore_volatile))
