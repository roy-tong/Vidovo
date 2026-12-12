#!/usr/bin/env python3
"""DaVinci Resolve Scripting API host verification & native export runner (DR-INT-001 / HOST-INT-001).

Requires a live DaVinci Resolve session with External Scripting enabled.
Never fabricates PASS evidence when Resolve is unavailable.
"""

from __future__ import annotations

import argparse
import importlib
import json
import platform as py_platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


def _record(
    application: str,
    operation: str,
    status: str,
    notes: str,
    *,
    version: str = "unknown",
    artifact_path: str | None = None,
) -> Dict[str, Any]:
    return {
        "schema": "uep.host-evidence/1",
        "application": application,
        "version": version,
        "platform": py_platform.system().lower(),
        "operation": operation,
        "status": status,
        "artifacts": [artifact_path] if artifact_path else [],
        "notes": notes,
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }


def _load_resolve():
    for module_name in ("DaVinciResolveScript", "fusionscript"):
        try:
            mod = importlib.import_module(module_name)
            app = mod.scriptapp("Resolve")
            if app is not None:
                return app
        except Exception:
            continue
    return None


def run_resolve_verification(
    input_timeline: Path,
    output_evidence: Path,
    *,
    project_name: str = "UEP_Host_Verify",
    export_drp: Path | None = None,
    export_otio: Path | None = None,
) -> List[Dict[str, Any]]:
    resolve = _load_resolve()
    if resolve is None:
        evidence = [
            _record(
                "resolve",
                op,
                "UNCHECKED",
                "DaVinci Resolve scripting module not available or Resolve is not running",
            )
            for op in ("import", "open", "save", "reopen", "export")
        ]
        output_evidence.parent.mkdir(parents=True, exist_ok=True)
        output_evidence.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        return evidence

    version = str(resolve.GetVersionString() or "unknown")
    pm = resolve.GetProjectManager()
    project = pm.CreateProject(project_name) or pm.LoadProject(project_name)
    records: List[Dict[str, Any]] = []
    if project is None:
        records.append(_record("resolve", "open", "FAIL", f"failed to create/load project {project_name}", version=version))
        output_evidence.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
        return records

    records.append(_record("resolve", "open", "PASS", f"opened project {project_name}", version=version))
    media_pool = project.GetMediaPool()
    timeline = media_pool.ImportTimelineFromFile(str(input_timeline.resolve()))
    if timeline is None:
        records.append(_record("resolve", "import", "FAIL", f"ImportTimelineFromFile failed for {input_timeline}", version=version))
        output_evidence.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
        return records
    records.append(_record("resolve", "import", "PASS", f"imported timeline {timeline.GetName()}", version=version))

    saved = bool(pm.SaveProject())
    records.append(
        _record("resolve", "save", "PASS" if saved else "FAIL", f"SaveProject returned {saved}", version=version)
    )

    pm.CloseProject(project)
    reopened = pm.LoadProject(project_name)
    reopen_ok = reopened is not None and reopened.GetTimelineCount() >= 1
    records.append(
        _record(
            "resolve",
            "reopen",
            "PASS" if reopen_ok else "FAIL",
            f"reopened project timeline_count={reopened.GetTimelineCount() if reopened else 0}",
            version=version,
        )
    )

    exported_path: str | None = None
    export_ok = False
    if reopened is not None:
        if export_drp is not None:
            export_drp.parent.mkdir(parents=True, exist_ok=True)
            export_ok = bool(pm.ExportProject(project_name, str(export_drp.resolve())))
            exported_path = str(export_drp.resolve())
        elif export_otio is not None:
            tl = reopened.GetCurrentTimeline()
            if tl is not None:
                export_otio.parent.mkdir(parents=True, exist_ok=True)
                export_ok = bool(tl.Export(str(export_otio.resolve()), resolve.EXPORT_OTIO))
                exported_path = str(export_otio.resolve())
    records.append(
        _record(
            "resolve",
            "export",
            "PASS" if export_ok else "UNCHECKED",
            f"export_ok={export_ok}" if exported_path else "no --export-drp or --export-otio path requested",
            version=version,
            artifact_path=exported_path,
        )
    )

    output_evidence.parent.mkdir(parents=True, exist_ok=True)
    output_evidence.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    return records


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run DaVinci Resolve host verification and emit uep.host-evidence/1.")
    parser.add_argument("input_timeline", type=Path, help="Translated .otio, .fcpxml or .xml file")
    parser.add_argument("--output-evidence", type=Path, required=True, help="Output uep.host-evidence/1 JSON path")
    parser.add_argument("--project-name", default="UEP_Host_Verify")
    parser.add_argument("--export-drp", type=Path, default=None)
    parser.add_argument("--export-otio", type=Path, default=None)
    args = parser.parse_args(argv)
    records = run_resolve_verification(
        args.input_timeline,
        args.output_evidence,
        project_name=args.project_name,
        export_drp=args.export_drp,
        export_otio=args.export_otio,
    )
    print(json.dumps(records, indent=2))
    return 0 if all(item["status"] == "PASS" for item in records) else 2


if __name__ == "__main__":
    raise SystemExit(main())
