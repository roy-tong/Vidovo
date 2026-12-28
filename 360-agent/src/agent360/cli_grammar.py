"""Unified 7-Group Creator CLI Grammar & UEP Internalization Router for Vidovo.

Organizes Vidovo's 52 flat commands + `uep` NLE project interoperability into 7 intuitive
creator workflow verbs (`inspect`, `triage`, `highlight`, `edit`, `project`, `qc`, `serve`)
plus `doctor` and folded `bench`, while keeping every existing command and Typer test intact.
"""
from __future__ import annotations

import sys
from typing import Dict, List, Optional, Sequence, Tuple


def _vid_ver() -> str:
    try:
        from importlib.metadata import version as _pv
        return _pv("vidovo")
    except Exception:
        from agent360 import __version__ as _v
        return _v


TOP_HELP = """usage: vidovo [--version] <command> [subcommand] [options]

Vidovo v{version} — Open-Source Spatial Cinematography & Intelligent Editing Track (UEP Internalized)

Creator Workflow Commands:
  inspect     Inspect 360/planar media codecs, projection, drone .SRT telemetry & 6-view `peek` contact sheet
  triage      Pre-edit dirty-footage grading (A/B/C/REJECT), top-K `covers` extraction & `clean-audio` denoise
  highlight   Discover 360 panoramic (`highlight`) or flat (`highlight planar`) highlights & camera viewpoints
  edit        Understand -> Plan -> Render cuts (`dual-aspect` 16:9+9:16, `patch`, `keyframes`, `repair-shots`)
  project     Headless NLE project interop (CapCut / FCPXML / OTIO / Premiere / Resolve; internalizes `uep`)
  qc          Deterministic delivery QC on rendered MP4/MOV, seam scoring & local stage-trace cost `estimate`

Workbench & Diagnostics:
  serve       Start local spatial preview & timeline review workbench
  doctor      Verify local FFmpeg, spatial projection backends, and runtime dependencies
  bench       Folded benchmark suites (`director`, `dirty`, `readiness`, `run`, `review`, `init-pilot`)

Quickstart:
  vidovo inspect ./clip_360.mp4
  vidovo triage ./raw_footage/
  vidovo edit ./clip_360.mp4 --help
  vidovo project --help

Tip: Use `vidovo --help-all` to display the full 52-command Typer reference table.
"""

BENCH_HELP = """usage: vidovo bench <director|dirty|readiness|run|review|init-pilot> [options]

Folded Vidovo & AI Director Benchmark Suites:
  director    Run the E01-E16 Positive/Negative Corpus & 6-Suite AI Director Benchmark (`director-bench`)
  dirty       Run the Dirty-to-Cut & Spatial-Bench deterministic 40% code-scoring suite (`dirty-bench`)
  readiness   Print Spatial/Planar/Mixed benchmark readiness report (`benchmark-readiness`)
  run         Read candidate and rendered-shot records for a completed edit source (`benchmark-run`)
  review      Score frozen cases, baseline results, and human review evidence (`benchmark-review`)
  init-pilot  Write the 56-case Pilot Benchmark scaffold (`benchmark-init-pilot`)
"""

_GROUP_TO_FLAT: Dict[Tuple[str, str], List[str]] = {
    ("inspect", "media"): ["inspect"],
    ("inspect", "probe"): ["probe"],
    ("inspect", "detect-projection"): ["detect-projection"],
    ("inspect", "formats"): ["formats"],
    ("inspect", "telemetry"): ["telemetry"],
    ("inspect", "peek"): ["peek"],
    ("triage", "clips"): ["triage"],
    ("triage", "covers"): ["covers"],
    ("triage", "clean-audio"): ["clean-audio"],
    ("triage", "media-proxy"): ["media-proxy"],
    ("highlight", "auto"): ["highlight"],
    ("highlight", "planar"): ["planar-highlight"],
    ("highlight", "discover"): ["discover"],
    ("edit", "run"): ["edit"],
    ("edit", "dual-aspect"): ["dual-aspect"],
    ("edit", "patch"): ["patch"],
    ("edit", "keyframes"): ["keyframes"],
    ("edit", "repair-shots"): ["repair-shots"],
    ("edit", "preferences"): ["preferences"],
    ("project", "export"): ["project", "convert"],
    ("qc", "check"): ["qc"],
    ("qc", "estimate"): ["estimate"],
    ("bench", "director"): ["director-bench"],
    ("bench", "dirty"): ["dirty-bench"],
    ("bench", "readiness"): ["benchmark-readiness"],
    ("bench", "run"): ["benchmark-run"],
    ("bench", "review"): ["benchmark-review"],
    ("bench", "init-pilot"): ["benchmark-init-pilot"],
}

_TOP_DIALECT_ALIASES: Dict[str, List[str]] = {
    "plan-cut": ["edit"],
    "export-nle": ["project", "convert"],
    "verify-nle": ["project", "validate"],
    "probe-mp4": ["probe"],
}


def render_top_help() -> str:
    return TOP_HELP.format(version=_vid_ver())


def preprocess_cli_argv(raw_argv: Sequence[str]) -> Tuple[Optional[int], List[str]]:
    """Handle concise 7-group `--help` and rewrite grouped creator sub-verbs to Typer commands."""
    argv = list(raw_argv)
    if not argv or argv in (["-h"], ["--help"], ["help"]):
        sys.stdout.write(render_top_help())
        return 0, argv
    if argv == ["--help-all"]:
        return None, ["--help"]

    head = argv[0]
    tail = argv[1:]

    if head == "bench":
        if not tail or tail[0] in ("-h", "--help", "help"):
            sys.stdout.write(BENCH_HELP)
            return 0, argv

    if tail and not tail[0].startswith("-"):
        sub = tail[0]
        sub_rest = tail[1:]
        mapped = _GROUP_TO_FLAT.get((head, sub))
        if mapped is not None:
            return None, mapped + sub_rest

    if head in _TOP_DIALECT_ALIASES:
        return None, _TOP_DIALECT_ALIASES[head] + tail

    return None, argv
