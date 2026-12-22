"""Extended CLI subcommands for projection inspection, planar highlight,Editing Skills, and AI Director benchmarks."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer


def register_director_cli_commands(app: typer.Typer) -> None:
    """Register v2.0 / v1.22+ diagnostic, Agent-Native, and AI Director commands onto the root Typer app."""
    from agent360.cli_agent_native import register_agent_native_cli_commands

    register_agent_native_cli_commands(app)

    @app.command("detect-projection")
    def detect_projection_cli(
        path: Path = typer.Argument(..., exists=True),
        override: str = typer.Option("", "--override", help="Optional override projection type."),
        reason: str = typer.Option("", "--reason", help="Audit reason for override."),
    ) -> None:
        """Detect authoritative ProjectionDescriptorV2 for a media file."""
        from uep.projection import apply_projection_override, detect_projection

        desc = detect_projection(path)
        if override.strip():
            desc = apply_projection_override(
                desc,
                override.strip().upper(),  # type: ignore[arg-type]
                operator="vidovo_cli",
                reason=reason or "CLI projection override",
            )
        typer.echo(desc.model_dump_json(indent=2, by_alias=True))

    @app.command("planar-highlight")
    def planar_highlight_cli(
        source: Path = typer.Argument(..., exists=True, dir_okay=False),
        scene: str = typer.Option("default", "--scene"),
        aspect_ratio: str = typer.Option("16:9", "--aspect-ratio"),
        goal: str = typer.Option("", "--goal"),
        output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
    ) -> None:
        """Run the independent six-layer Planar Highlight Engine (P1-P6) on a flat video."""
        from agent360.planar.engine import PlanarHighlightEngine
        from uep.projection import detect_projection

        desc = detect_projection(source)
        engine = PlanarHighlightEngine()
        doc = engine.run_document(
            source,
            desc,
            scene_profile=scene,
            aspect_ratio=aspect_ratio,
            user_goal=goal,
        )
        rendered = doc.model_dump_json(indent=2, by_alias=True)
        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(rendered + "\n", encoding="utf-8")
        typer.echo(rendered)

    @app.command("benchmark-readiness")
    def benchmark_readiness_cli() -> None:
        """Print V2.0 Spatial/Planar/Mixed benchmark readiness report (external gates stay UNCHECKED)."""
        from agent360.eval_v2.benchmarks import build_default_benchmark_manifests
        from agent360.eval_v2.metrics import evaluate_release_readiness

        manifests = build_default_benchmark_manifests()
        report = evaluate_release_readiness(manifests, projection_gate_passed=True)
        typer.echo(report.model_dump_json(indent=2, by_alias=True))

    @app.command("editing-skills")
    def editing_skills_cli(
        category: str = typer.Option(
            "",
            "--category",
            help="Filter by category (cinematography, selection, storytelling, sequencing, rhythm, sound, genres, review).",
        ),
        context: str = typer.Option(
            "", "--context", help="Comma-separated context tags to resolve active rules and exceptions."
        ),
    ) -> None:
        """Inspect the structured 31-skill Editing Skills registry and 5-tier exception resolution."""
        from agent360.editing_skills import EditingSkillRegistry

        reg = EditingSkillRegistry.load_default()
        tags = [t.strip() for t in context.split(",") if t.strip()]
        cat_arg = category.strip() or None
        skills = reg.query_skills(category=cat_arg, context_tags=tags)  # type: ignore[arg-type]
        payload = {
            "total_catalog_skills": len(reg.all_skills),
            "matched_count": len(skills),
            "skills": [
                {
                    "skill_id": s.skill_id,
                    "category": s.category,
                    "constraint_tier": s.constraint_tier,
                    "purpose": s.purpose,
                    "decision": reg.evaluate_rule_applicability(s.skill_id, active_context_tags=tags).model_dump()
                    if tags
                    else None,
                }
                for s in skills
            ],
        }
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))

    @app.command("director-bench")
    def director_bench_cli() -> None:
        """Run the v1.22 E01-E16 Positive/Negative Corpus & 6-Suite AI Director Benchmark."""
        from agent360.eval_v2.director_benchmarks import run_six_suite_director_benchmarks

        report = run_six_suite_director_benchmarks()
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        if report["verdict"] == "FAIL":
            raise typer.Exit(code=1)
