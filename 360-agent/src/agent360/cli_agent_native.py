"""Symmetric Agent-Native CLI commands (`vidovo peek`, `triage`, `patch`, `covers`, `subtitles`, `clean-audio`, `dual-edit`, `dirty-bench`, `install-skills`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer


def register_agent_native_cli_commands(app: typer.Typer) -> None:
    """Register Agent-Native zero-nested-LLM CLI primitives onto the root Typer app."""

    @app.command("peek")
    def peek_cli(
        media: Path = typer.Argument(..., exists=True, dir_okay=False, help="360° or planar video file."),
        output_dir: Path = typer.Option(Path("./vidovo-peek"), "--out", "-o", help="Directory for contact sheet & tiles."),
        time_seconds: Optional[float] = typer.Option(None, "--time", "-t", help="Sample timestamp in seconds (defaults to midpoint)."),
        hfov: float = typer.Option(92.0, "--hfov", help="Horizontal FOV in degrees for 360° tiles."),
        no_level: bool = typer.Option(False, "--no-level", help="Disable automatic spherical visual horizon leveling."),
        projection: Optional[str] = typer.Option(None, "--projection", help="Optional override (equirectangular|planar)."),
    ) -> None:
        """Render a leveled 6-direction perspective contact sheet (360°) or temporal strip (planar) for host vision."""
        from agent360.spatial_peek import peek_spatial_media

        report = peek_spatial_media(
            media,
            output_dir,
            time_seconds=time_seconds,
            hfov_deg=hfov,
            auto_level_horizon=not no_level,
            projection_override=projection,
        )
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))

    @app.command("triage")
    def triage_cli(
        source: Path = typer.Argument(..., exists=True, help="Video file or directory to triage."),
        dup_threshold: int = typer.Option(6, "--dup-threshold", min=0, max=64, help="Max dHash Hamming distance for duplicate NGs."),
        output: Optional[Path] = typer.Option(None, "--output", "-o", dir_okay=False, help="Optional JSON report path."),
    ) -> None:
        """Pre-edit dirty-footage triage: grade clips A/B/C/REJECT and detect black, blur, overexposure, clipping & duplicate NGs."""
        from agent360.ingest_triage import triage_footage

        report = triage_footage(source, duplicate_hamming_threshold=dup_threshold)
        rendered = json.dumps(report, ensure_ascii=False, indent=2)
        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(rendered + "\n", encoding="utf-8")
        typer.echo(rendered)

    @app.command("patch")
    def patch_cli(
        job_id: str = typer.Argument(..., help="Target job ID."),
        shot_id: str = typer.Argument(..., help="Stable shot ID to patch."),
        base_version: Optional[str] = typer.Option(None, "--base-version", help="Expected current version ID."),
        yaw: Optional[float] = typer.Option(None, "--yaw", help="New yaw in degrees."),
        pitch: Optional[float] = typer.Option(None, "--pitch", help="New pitch in degrees."),
        roll: Optional[float] = typer.Option(None, "--roll", help="New roll in degrees."),
        hfov: Optional[float] = typer.Option(None, "--hfov", help="New horizontal FOV in degrees."),
        projection: Optional[str] = typer.Option(None, "--projection", help="rectilinear | panini | stereographic."),
        motion: Optional[str] = typer.Option(None, "--motion", help="static | follow | reveal | zoom."),
        max_speed: Optional[float] = typer.Option(None, "--max-speed", help="Max angular speed (deg/s)."),
        duration_delta: Optional[float] = typer.Option(None, "--duration-delta", help="Single-shot duration delta in seconds."),
        lock: bool = typer.Option(False, "--lock", help="Lock shot against automatic/manual changes."),
        unlock: bool = typer.Option(False, "--unlock", help="Unlock a previously locked shot."),
        commit: bool = typer.Option(False, "--commit", help="Apply patch (defaults to dry-run preview)."),
    ) -> None:
        """Typed single-shot patch with dry-run default and CreativeLock enforcement."""
        from agent360.mcp_agent_native import apply_typed_shot_patch
        from agent360.runtime import default_runtime_root

        ws = default_runtime_root() / "jobs" / job_id
        try:
            result = apply_typed_shot_patch(
                ws,
                shot_id,
                base_version_id=base_version,
                yaw_deg=yaw,
                pitch_deg=pitch,
                roll_deg=roll,
                hfov_deg=hfov,
                projection_mode=projection,
                motion_type=motion,
                max_angular_speed_deg_s=max_speed,
                duration_delta_seconds=duration_delta,
                lock=lock,
                unlock=unlock,
                dry_run=not commit,
            )
        except Exception as exc:  # noqa: BLE001
            raise typer.BadParameter(str(exc)) from exc
        typer.echo(json.dumps(result, ensure_ascii=False, indent=2))

    @app.command("covers")
    def covers_cli(
        video: Path = typer.Argument(..., exists=True, dir_okay=False, help="Rendered MP4 video."),
        output_dir: Path = typer.Option(Path("./covers"), "--out", "-o", help="Directory for extracted cover JPEGs."),
        top_k: int = typer.Option(3, "--top-k", min=1, max=10),
        aspects: str = typer.Option("16:9,9:16", "--aspects", help="Comma-separated aspect ratios."),
    ) -> None:
        """Extract Top-K sharp, well-exposed cover candidate frames."""
        from agent360.delivery_extras import extract_cover_candidates

        ar_list = tuple(a.strip() for a in aspects.split(",") if a.strip()) or ("16:9", "9:16")
        report = extract_cover_candidates(video, output_dir, top_k=top_k, aspect_ratios=ar_list)
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))

    @app.command("clean-audio")
    def clean_audio_cli(
        source: Path = typer.Argument(..., exists=True, dir_okay=False, help="Input media with audio stream."),
        output: Path = typer.Argument(..., dir_okay=False, help="Output cleaned audio (.m4a/.aac)."),
        lufs: float = typer.Option(-14.0, "--lufs", help="Target integrated loudness (LUFS)."),
        highpass: int = typer.Option(80, "--highpass", help="High-pass cutoff Hz (wind rumble removal)."),
    ) -> None:
        """Clean voice/sync audio with highpass, afftdn denoise, compressor, limiter, and loudnorm."""
        from agent360.director_v2.audio_renderer import clean_and_normalize_audio

        report = clean_and_normalize_audio(source, output, highpass_hz=highpass, target_lufs=lufs)
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))

    @app.command("telemetry")
    def telemetry_cli(
        source: Path = typer.Argument(..., exists=True, dir_okay=False, help="Video or DJI .SRT telemetry file."),
    ) -> None:
        """Inspect drone .SRT flight logs (altitude/speed/GPS/gimbal) and EXIF/golden-hour physical metadata."""
        from uep.sensors import extract_media_physical_metadata

        report = extract_media_physical_metadata(source)
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))

    @app.command("dual-aspect")
    def dual_aspect_cli(
        source: Path = typer.Argument(..., exists=True, dir_okay=False, help="360° or planar source video."),
        output_dir: Path = typer.Option(Path("./dual-aspect-out"), "--out", "-o"),
        aspect_ratios: str = typer.Option("16:9,9:16", "--aspect-ratios", help="Comma-separated output aspect ratios."),
        duration_seconds: float = typer.Option(3.0, "--duration", min=0.5),
        yaw: float = typer.Option(0.0, "--yaw"),
        pitch: float = typer.Option(0.0, "--pitch"),
        no_level: bool = typer.Option(False, "--no-level"),
    ) -> None:
        """Render independent geometry-solved 16:9 and 9:16 cuts from a single spatial source."""
        from agent360.dual_aspect import render_dual_aspect_cuts

        ars = tuple(a.strip() for a in aspect_ratios.split(",") if a.strip()) or ("16:9", "9:16")
        report = render_dual_aspect_cuts(
            source,
            output_dir,
            aspect_ratios=ars,
            duration_seconds=duration_seconds,
            yaw_deg=yaw,
            pitch_deg=pitch,
            auto_level_horizon=not no_level,
        )
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))

    @app.command("dirty-bench")
    def dirty_bench_cli(
        output_dir: Path = typer.Option(Path("./dirty-bench-run"), "--out", "-o"),
    ) -> None:
        """Run the open-source Dirty-to-Cut & Spatial-Bench deterministic 40% code-scoring suite."""
        from agent360.eval_v2.dirty_bench import run_dirty_to_cut_benchmark

        report = run_dirty_to_cut_benchmark(output_dir)
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))

    @app.command("install-skills")
    def install_skills_cli(
        destination: Path = typer.Argument(Path.home() / ".claude" / "skills", help="Target host skills directory."),
        include_legacy: bool = typer.Option(False, "--include-legacy", help="Also install legacy 360-editing skill."),
    ) -> None:
        """Install the `vidovo` (spatial cinematography) and `uep-interop` (headless NLE compiler) agent skills."""
        from agent360.skill_installer import install_all_skills

        installed = install_all_skills(destination, include_legacy=include_legacy)
        typer.echo(json.dumps({"installed": {k: str(v) for k, v in installed.items()}}, ensure_ascii=False, indent=2))
