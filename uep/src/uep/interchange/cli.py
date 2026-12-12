"""``uep project`` / ``vidovo project`` command group."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

import typer

from uep.interchange.errors import InteropError
from uep.interchange.forensics.rea import (
    capture_snapshot,
    diff_files,
    extract_object_graph,
    extract_schema,
    inspect_container,
    watch_project_changes,
)
from uep.interchange.pipeline import ConversionOptions, InteropEngine
from uep.interchange.translation.loss_policy import LossPolicy
from uep.interchange.version import INTEROP_VERSION


def _engine() -> InteropEngine:
    return InteropEngine()


def _jsonable(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", by_alias=True)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "value") and isinstance(getattr(value, "value"), str):
        return value.value
    return value


def _echo(value) -> None:
    typer.echo(json.dumps(_jsonable(value), indent=2, ensure_ascii=False))


def _exit_for_status(status, *, allow_partial: bool = False) -> None:
    value = str(getattr(status, "value", status))
    if value == "PARTIAL":
        if not allow_partial:
            raise typer.Exit(code=2)
        return
    if value in ("BLOCKED", "FAILED", "UNSUPPORTED", "RESEARCH_ONLY", "FAIL", "CONFLICT"):
        raise typer.Exit(code=1)


def _build_rea_app() -> typer.Typer:
    rea_app = typer.Typer(
        help="L1 REA reverse-engineering diff, container inspection, object graph and schema tools.",
        no_args_is_help=True,
    )

    @rea_app.command("diff")
    def rea_diff_command(
        before: Path = typer.Argument(..., exists=True, dir_okay=False),
        after: Path = typer.Argument(..., exists=True, dir_okay=False),
        include_volatile: bool = typer.Option(
            False, "--include-volatile", help="Include auto-regenerated UUID and timestamp changes."
        ),
    ) -> None:
        """Structured binary/JSON/XML/PRPROJ/SQLite/ZIP diff between two project snapshots."""

        _echo(diff_files(before, after, ignore_volatile=not include_volatile))

    @rea_app.command("inspect")
    def rea_inspect_command(
        path: Path = typer.Argument(..., exists=True, dir_okay=False),
    ) -> None:
        """Inspect container members, tables, XML roots or JSON keys."""

        _echo(inspect_container(path))

    @rea_app.command("graph")
    def rea_graph_command(
        path: Path = typer.Argument(..., exists=True, dir_okay=False),
    ) -> None:
        """Extract XML/JSON object reference graph and report dangling references."""

        _echo(extract_object_graph(path))

    @rea_app.command("schema")
    def rea_schema_command(
        samples: List[Path] = typer.Argument(..., exists=True, dir_okay=False),
        host_confirmed: bool = typer.Option(
            False, "--host-confirmed", help="Mark multi-sample schema as CONFIRMED after host checks."
        ),
    ) -> None:
        """Infer a field-level schema with evidence levels across one or more samples."""

        _echo(extract_schema(samples, host_confirmed=host_confirmed))

    @rea_app.command("snapshot")
    def rea_snapshot_command(
        path: Path = typer.Argument(..., exists=True),
        output: Optional[Path] = typer.Option(None, "--output", help="Write snapshot JSON to disk."),
    ) -> None:
        """Capture a SHA-256 snapshot of a project file or directory."""

        snapshot = capture_snapshot(path)
        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(
                json.dumps(_jsonable(snapshot), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        _echo(snapshot)

    @rea_app.command("watch")
    def rea_watch_command(
        path: Path = typer.Argument(..., exists=True),
        duration: float = typer.Option(5.0, "--duration", min=0.05, help="Watch window in seconds."),
        interval: float = typer.Option(0.2, "--interval", min=0.01, help="Poll interval in seconds."),
        max_events: int = typer.Option(10, "--max-events", min=1),
    ) -> None:
        """Poll a project file or directory for changes and emit delta events."""

        events = watch_project_changes(
            path,
            duration_seconds=duration,
            poll_interval_seconds=interval,
            max_events=max_events,
        )
        _echo(events)

    return rea_app


def build_project_app() -> typer.Typer:
    """Create a fresh ``project`` Typer app so callers can attach extra subcommands safely."""

    app = typer.Typer(
        help="Universal editing project interoperability: inspect, analyze, convert, validate.",
        no_args_is_help=True,
    )
    app.add_typer(_build_rea_app(), name="rea")

    @app.command("inspect")
    def inspect_command(path: Path = typer.Argument(..., exists=True)) -> None:
        """Fingerprint and classify a project file or directory."""

        try:
            report = _engine().inspect(path)
        except InteropError as error:
            typer.echo(json.dumps({"status": "ERROR", "code": error.code, "message": str(error)}, indent=2))
            raise typer.Exit(code=1)
        _echo(report)
        if report.detection.protection_status.value in ("ENCRYPTED_CONFIRMED", "PROTECTED_CONTAINER"):
            raise typer.Exit(code=1)

    @app.command("analyze")
    def analyze_command(
        path: Path = typer.Argument(..., exists=True),
        application: Optional[str] = typer.Option(None, "--application", help="Pin the source adapter."),
        output: Optional[Path] = typer.Option(None, "--output", help="Write the canonical project JSON."),
    ) -> None:
        """Parse a project into the canonical UEP project model."""

        analysis = _engine().analyze(path, application=application)
        if output is not None and analysis.project is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(
                json.dumps(
                    analysis.project.model_dump(mode="json", by_alias=True),
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            summary = analysis.model_dump(mode="json", by_alias=True, exclude={"project"})
            summary["canonical_project_path"] = str(output)
            _echo(summary)
        else:
            _echo(analysis)
        _exit_for_status(analysis.status)

    @app.command("adapters")
    def adapters_command(
        application: Optional[str] = typer.Option(None, "--application"),
    ) -> None:
        """List adapter capabilities and feature support."""

        try:
            _echo(_engine().capabilities(application))
        except InteropError as error:
            typer.echo(json.dumps({"status": "ERROR", "code": error.code, "message": str(error)}, indent=2))
            raise typer.Exit(code=1)

    @app.command("capabilities")
    def capabilities_command(application: str = typer.Argument(...)) -> None:
        """Show one application's capability matrix."""

        try:
            _echo(_engine().capabilities(application))
        except InteropError as error:
            typer.echo(json.dumps({"status": "ERROR", "code": error.code, "message": str(error)}, indent=2))
            raise typer.Exit(code=1)

    @app.command("codecs")
    def codecs_command() -> None:
        """List L2 codec providers."""

        _echo(_engine().codec_capabilities())

    @app.command("matrix")
    def matrix_command() -> None:
        """Show the feature mapping matrix across adapters."""

        _echo(_engine().feature_matrix())

    @app.command("convert")
    def convert_command(
        source: Path = typer.Argument(..., exists=True),
        target: str = typer.Option(..., "--target", help="Target application: premiere, resolve, final-cut, jianying, capcut, insta360, dji."),
        output: Path = typer.Option(..., "--output", help="Output package directory."),
        version: Optional[str] = typer.Option(None, "--version", help="Target application version."),
        target_format: Optional[str] = typer.Option(
            None,
            "--format",
            help="Target format (fcp7_xml, fcpxml, otio_json, otioz, draft_content, insprj, dji_panorama).",
        ),
        loss_policy: LossPolicy = typer.Option(LossPolicy.STRICT, "--loss-policy"),
        media_policy: str = typer.Option("relink", "--media-policy", help="relink, copy, or reference."),
        allow_approximate: bool = typer.Option(False, "--allow-approximate"),
        allow_bake: bool = typer.Option(False, "--allow-bake"),
        allow_drop: bool = typer.Option(False, "--allow-drop"),
        flatten_nested: bool = typer.Option(False, "--flatten-nested", help="Explicitly flatten nested timelines for non-OTIO targets (APPROXIMATED)."),
        bake_media: bool = typer.Option(True, "--bake-media/--no-bake-media", help="Render E1 planar MP4 when local spherical media exists."),
        bake_handle_ns: int = typer.Option(0, "--bake-handle-ns", min=0, help="Leading/trailing handle duration in nanoseconds for E1 baking."),
        compile_e2_reframe: bool = typer.Option(False, "--compile-e2-reframe", help="Compile E2 reframe keyframe curves onto video clips."),
        allow_partial: bool = typer.Option(False, "--allow-partial", help="Return exit 0 on PARTIAL delivery."),
        search_root: list[Path] = typer.Option([], "--search-root", help="Authorized media search root."),
        host_evidence: Optional[Path] = typer.Option(None, "--host-evidence", exists=True, dir_okay=False),
        visual_reference: Optional[Path] = typer.Option(None, "--visual-reference", exists=True, dir_okay=False),
        visual_candidate: Optional[Path] = typer.Option(None, "--visual-candidate", exists=True, dir_okay=False),
        audio_reference: Optional[Path] = typer.Option(None, "--audio-reference", exists=True, dir_okay=False),
        audio_candidate: Optional[Path] = typer.Option(None, "--audio-candidate", exists=True, dir_okay=False),
        force: bool = typer.Option(False, "--force", help="Replace a non-empty output directory."),
    ) -> None:
        """Translate a project into a target application project."""

        options = ConversionOptions(
            target_application=target,
            target_version=version,
            target_format=target_format,
            loss_policy=loss_policy,
            media_policy=media_policy,
            allow_approximate=allow_approximate,
            allow_bake=allow_bake,
            allow_drop=allow_drop,
            flatten_nested=flatten_nested,
            bake_media=bake_media,
            bake_handle_ns=bake_handle_ns,
            compile_e2_reframe=compile_e2_reframe,
            search_roots=[str(path) for path in search_root],
            host_evidence_path=str(host_evidence) if host_evidence else None,
            visual_reference=str(visual_reference) if visual_reference else None,
            visual_candidate=str(visual_candidate) if visual_candidate else None,
            audio_reference=str(audio_reference) if audio_reference else None,
            audio_candidate=str(audio_candidate) if audio_candidate else None,
            force=force,
        )
        try:
            result = _engine().convert(source, output, options)
        except InteropError as error:
            typer.echo(
                json.dumps(
                    {"status": "ERROR", "code": error.code, "message": str(error), "details": error.details},
                    indent=2,
                    ensure_ascii=False,
                )
            )
            raise typer.Exit(code=1)
        _echo(result)
        _exit_for_status(result.status, allow_partial=allow_partial)

    @app.command("validate")
    def validate_command(
        source: Path = typer.Argument(..., exists=True),
        target_path: Path = typer.Argument(..., exists=True),
        application: Optional[str] = typer.Option(None, "--application", help="Pin the target adapter."),
        search_root: list[Path] = typer.Option([], "--search-root", help="Authorized media search root."),
        host_evidence: Optional[Path] = typer.Option(None, "--host-evidence", exists=True, dir_okay=False),
        visual_reference: Optional[Path] = typer.Option(None, "--visual-reference", exists=True, dir_okay=False),
        visual_candidate: Optional[Path] = typer.Option(None, "--visual-candidate", exists=True, dir_okay=False),
        audio_reference: Optional[Path] = typer.Option(None, "--audio-reference", exists=True, dir_okay=False),
        audio_candidate: Optional[Path] = typer.Option(None, "--audio-candidate", exists=True, dir_okay=False),
    ) -> None:
        """Validate a translated project against its source."""

        try:
            result = _engine().validate_conversion(
                source,
                target_path,
                target_application=application,
                search_roots=[str(path) for path in search_root],
                host_evidence_path=str(host_evidence) if host_evidence else None,
                visual_reference=str(visual_reference) if visual_reference else None,
                visual_candidate=str(visual_candidate) if visual_candidate else None,
                audio_reference=str(audio_reference) if audio_reference else None,
                audio_candidate=str(audio_candidate) if audio_candidate else None,
            )
        except InteropError as error:
            typer.echo(
                json.dumps(
                    {"status": "ERROR", "code": error.code, "message": str(error)},
                    indent=2,
                    ensure_ascii=False,
                )
            )
            raise typer.Exit(code=1)
        _echo(result)
        _exit_for_status(result.status)

    @app.command("diff")
    def diff_command(
        source: Path = typer.Argument(..., exists=True),
        target_path: Path = typer.Argument(..., exists=True),
    ) -> None:
        """Structural diff between two projects."""

        try:
            result = _engine().diff(source, target_path)
        except InteropError as error:
            typer.echo(json.dumps({"status": "ERROR", "message": str(error)}, indent=2))
            raise typer.Exit(code=1)
        _echo(result)

    @app.command("merge")
    def merge_command(
        base: Path = typer.Argument(..., exists=True),
        ours: Path = typer.Argument(..., exists=True),
        theirs: Path = typer.Argument(..., exists=True),
        strategy: str = typer.Option("manual", "--strategy", help="manual, prefer_ours, or prefer_theirs."),
        output: Optional[Path] = typer.Option(None, "--output", help="Write merged canonical JSON."),
    ) -> None:
        """Three-way merge of base, local (ours) and host readback (theirs) projects."""

        try:
            result = _engine().merge(
                base,
                ours,
                theirs,
                strategy=strategy,  # type: ignore[arg-type]
                output_path=output,
            )
        except (InteropError, ValueError) as error:
            typer.echo(json.dumps({"status": "ERROR", "message": str(error)}, indent=2))
            raise typer.Exit(code=1)
        _echo(result)
        _exit_for_status(result.status)

    @app.command("readback")
    def readback_command(
        source: Path = typer.Argument(..., exists=True),
        target: str = typer.Option(..., "--target"),
        input_path: Path = typer.Option(..., "--input", exists=True),
        apply: bool = typer.Option(False, "--apply"),
    ) -> None:
        """Read back host edits as a structural diff; applying to .uep uses the UEP path."""

        try:
            result = _engine().readback(source, input_path, target_application=target, apply=apply)
        except InteropError as error:
            typer.echo(json.dumps({"status": "ERROR", "message": str(error)}, indent=2))
            raise typer.Exit(code=1)
        _echo(result)
        _exit_for_status(result.status)

    @app.command("version")
    def version_command() -> None:
        typer.echo(INTEROP_VERSION)

    return app


project_app = build_project_app()
