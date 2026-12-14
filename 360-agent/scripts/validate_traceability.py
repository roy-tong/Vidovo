#!/usr/bin/env python3
"""Validate the V2.1 requirements traceability matrix against ticket status."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "360-agent" / "src"))

from agent360.traceability import load_json, validate_traceability  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix", type=Path, default=ROOT / "docs" / "evidence" / "v2.1" / "requirements-traceability.json")
    parser.add_argument("--tickets", type=Path, default=ROOT / "docs" / "evidence" / "v2.1" / "ticket-status.json")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    matrix = load_json(args.matrix)
    tickets = load_json(args.tickets)
    ticket_ids = [item["id"] for item in tickets.get("tickets", [])]
    report = validate_traceability(matrix, ticket_ids)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"{report['status']}: {report['requirement_count']} requirements, {report['mapped_ticket_count']} mapped tickets")
        for error in report["errors"]:
            print(f"  ERROR {error}")
        for warning in report["warnings"]:
            print(f"  WARN  {warning}")
    return 0 if report["status"] in ("PASS", "PASS_WITH_GAP") else 1


if __name__ == "__main__":
    raise SystemExit(main())
