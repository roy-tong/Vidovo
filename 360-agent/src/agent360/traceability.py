from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable


def validate_traceability(matrix: dict, ticket_ids: Iterable[str]) -> dict:
    """Validate a requirements -> chain -> ticket -> test matrix.

    It checks structure and coverage only. A mapped ticket is not a passed
    acceptance; real gates remain separate.
    """
    ticket_set = {str(item) for item in ticket_ids}
    errors: list[str] = []
    warnings: list[str] = []
    requirements = matrix.get("requirements")
    if not isinstance(requirements, list) or not requirements:
        return {"status": "FAIL", "errors": ["requirements must be a non-empty list"], "warnings": []}
    seen: set[str] = set()
    mapped: set[str] = set()
    for index, item in enumerate(requirements, start=1):
        if not isinstance(item, dict):
            errors.append(f"requirement {index} is not an object")
            continue
        requirement_id = str(item.get("id") or "").strip()
        if not requirement_id:
            errors.append(f"requirement {index} missing id")
            continue
        if requirement_id in seen:
            errors.append(f"duplicate requirement id {requirement_id}")
        seen.add(requirement_id)
        for field_name in ("evidence_context", "chains", "tickets", "tests"):
            value = item.get(field_name)
            if not value:
                errors.append(f"{requirement_id} missing {field_name}")
        tickets = item.get("tickets") or []
        if not isinstance(tickets, list):
            errors.append(f"{requirement_id} tickets must be a list")
            continue
        for ticket in tickets:
            ticket = str(ticket)
            if ticket not in ticket_set:
                errors.append(f"{requirement_id} references unknown ticket {ticket}")
            else:
                mapped.add(ticket)
    exempt_prefixes = ("GOV-", "EVAL-", "REL-", "USER-", "DATA-", "BRAND-", "BASE-", "TIME-", "COORD-", "GEO-", "GRAPH-", "VIEW-", "SIG-", "PERCEPT-", "ACTIVE-", "COST-", "PLAN-", "ENGINE-", "RENDER-", "QA-", "PROOF-", "CRITIC-", "ROUND-", "AGENT-", "NLE-", "PERF-", "GPU-", "MEDIA-", "REN-", "UX-", "HL-", "VP-", "CAM-", "EDIT-", "INT-", "DEL-")
    # Only report unmapped for the core product tickets this matrix is meant to cover.
    core = [
        ticket for ticket in ticket_set
        if ticket.startswith(("HL-", "VP-", "CAM-", "EDIT-", "INT-", "UX-", "REN-", "MEDIA-"))
    ]
    for ticket in sorted(set(core) - mapped):
        warnings.append(f"core ticket without requirement mapping: {ticket}")
    status = "FAIL" if errors else ("PASS_WITH_GAP" if warnings else "PASS")
    return {
        "status": status,
        "errors": errors,
        "warnings": warnings,
        "requirement_count": len(requirements),
        "mapped_ticket_count": len(mapped),
    }


def load_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
