"""Validation, gate evaluation and traceability for the IPD repository."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Optional

from agent360.ipd.models import (
    DecisionRecord,
    EvidenceRecord,
    GateRecord,
    GateRequirement,
    ResearchRepository,
)

LEVEL_ORDER = {"E1": 1, "E2": 2, "E3": 3, "E4": 4, "E5": 5, "E6": 6}
PASSED = "PASSED"
READY = "READY_FOR_REVIEW"
BLOCKED = "BLOCKED"
INVALID = "INVALID"
STOPPED = "STOPPED"
PIVOTED = "PIVOTED"
HELD = "HELD"


def load_repository(path: str | Path) -> ResearchRepository:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return ResearchRepository.model_validate(data)


def dump_repository(repository: ResearchRepository) -> str:
    return json.dumps(
        repository.model_dump(mode="json", by_alias=True),
        indent=2,
        ensure_ascii=False,
    )


def _issue(code: str, detail: str, **context: object) -> dict:
    return {"code": code, "detail": detail, **context}


def _duplicates(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    repeated: set[str] = set()
    for value in values:
        if value in seen:
            repeated.add(value)
        seen.add(value)
    return sorted(repeated)


def _missing(references: Iterable[str], known: set[str]) -> list[str]:
    return sorted(set(references) - known)


def _maps(repository: ResearchRepository) -> dict[str, dict[str, object]]:
    return {
        "evidence": {row.evidence_id: row for row in repository.evidence},
        "opportunities": {row.opportunity_id: row for row in repository.opportunities},
        "needs": {row.need_id: row for row in repository.needs},
        "scenarios": {row.scenario_id: row for row in repository.scenarios},
        "capabilities": {row.capability_id: row for row in repository.capabilities},
        "work_orders": {row.work_order_id: row for row in repository.work_orders},
        "gates": {row.gate_id: row for row in repository.gates},
        "decisions": {row.decision_id: row for row in repository.decisions},
        "experiments": {row.experiment_id: row for row in repository.experiments},
    }


def _unique_collection_ids(repository: ResearchRepository) -> list[dict]:
    errors: list[dict] = []
    collections = {
        "evidence": [row.evidence_id for row in repository.evidence],
        "opportunities": [row.opportunity_id for row in repository.opportunities],
        "needs": [row.need_id for row in repository.needs],
        "scenarios": [row.scenario_id for row in repository.scenarios],
        "capabilities": [row.capability_id for row in repository.capabilities],
        "work_orders": [row.work_order_id for row in repository.work_orders],
        "gates": [row.gate_id for row in repository.gates],
        "decisions": [row.decision_id for row in repository.decisions],
        "experiments": [row.experiment_id for row in repository.experiments],
    }
    for name, values in collections.items():
        for duplicate in _duplicates(values):
            errors.append(
                _issue("DUPLICATE_ID", f"duplicate {name} ID: {duplicate}", collection=name, id=duplicate)
            )
    return errors


def _gate_order(gates: list[GateRecord]) -> list[GateRecord]:
    by_id = {gate.gate_id: gate for gate in gates}
    visiting: set[str] = set()
    visited: set[str] = set()
    ordered: list[GateRecord] = []

    def visit(gate_id: str) -> None:
        if gate_id in visited:
            return
        if gate_id in visiting:
            raise ValueError(f"gate dependency cycle at {gate_id}")
        visiting.add(gate_id)
        for dependency in by_id[gate_id].entry_gate_ids:
            if dependency in by_id:
                visit(dependency)
        visiting.remove(gate_id)
        visited.add(gate_id)
        ordered.append(by_id[gate_id])

    for gate in gates:
        visit(gate.gate_id)
    return ordered


def _gate_cycles(gates: list[GateRecord]) -> Optional[str]:
    try:
        _gate_order(gates)
    except ValueError as error:
        return str(error)
    return None


def _evidence_in(
    repository: ResearchRepository,
    evidence_ids: Iterable[str],
    *,
    domain: str,
    min_level: str,
) -> list[EvidenceRecord]:
    by_id = {row.evidence_id: row for row in repository.evidence}
    return [
        by_id[evidence_id]
        for evidence_id in set(evidence_ids)
        if evidence_id in by_id
        and by_id[evidence_id].domain == domain
        and LEVEL_ORDER[by_id[evidence_id].level] >= LEVEL_ORDER[min_level]
    ]


def requirement_result(repository: ResearchRepository, requirement: GateRequirement) -> dict:
    matched = [
        evidence
        for evidence in repository.evidence
        if evidence.domain == requirement.domain
        and LEVEL_ORDER[evidence.level] >= LEVEL_ORDER[requirement.min_level]
        and (not requirement.evidence_kinds or evidence.kind in requirement.evidence_kinds)
    ]
    participant_ids: set[str] = set()
    for evidence in matched:
        participant_ids.update(evidence.participant_ids)
    reason = None
    if len(matched) < requirement.min_evidence:
        reason = (
            f"requires {requirement.min_evidence} {requirement.domain} "
            f"{requirement.min_level}+ evidence record(s); found {len(matched)}"
        )
    elif len(participant_ids) < requirement.min_participants:
        reason = (
            f"requires {requirement.min_participants} distinct participant(s); "
            f"found {len(participant_ids)} with recorded participant IDs"
        )
    return {
        "requirement_id": requirement.requirement_id,
        "description": requirement.description,
        "domain": requirement.domain,
        "min_level": requirement.min_level,
        "min_evidence": requirement.min_evidence,
        "min_participants": requirement.min_participants,
        "evidence_kinds": requirement.evidence_kinds,
        "matched_evidence_ids": [row.evidence_id for row in matched],
        "distinct_participants": len(participant_ids),
        "met": reason is None,
        "reason": reason,
    }


def _latest_decision(repository: ResearchRepository, gate_id: str) -> Optional[DecisionRecord]:
    decisions = [row for row in repository.decisions if row.gate_id == gate_id]
    if not decisions:
        return None
    return max(decisions, key=lambda row: (row.decided_on, row.decision_id))


def evaluate_gate(
    repository: ResearchRepository,
    gate: GateRecord,
    upstream_statuses: dict[str, str],
) -> dict:
    requirements = [requirement_result(repository, row) for row in gate.requirements]
    missing = [row for row in requirements if not row["met"]]
    upstream = [
        {"gate_id": gate_id, "status": upstream_statuses.get(gate_id, "MISSING")}
        for gate_id in gate.entry_gate_ids
    ]
    upstream_blocked = any(row["status"] != PASSED for row in upstream)
    decision = _latest_decision(repository, gate.gate_id)
    reasons: list[str] = []

    if upstream_blocked:
        reasons.append("upstream gate not passed")
    if missing:
        reasons.append("required evidence or participant count not met")

    if decision is not None and decision.decision == "STOP":
        status = STOPPED
    elif decision is not None and decision.decision == "PIVOT":
        status = PIVOTED
    elif decision is not None and decision.decision == "HOLD":
        status = HELD
    elif decision is not None and decision.decision == "GO":
        if upstream_blocked or missing:
            status = INVALID
            reasons.append("GO decision is not supported by current evidence")
        else:
            status = PASSED
    elif upstream_blocked or missing:
        status = BLOCKED
    else:
        status = READY

    decision_payload = None
    if decision is not None:
        decision_payload = {
            "decision_id": decision.decision_id,
            "decision": decision.decision,
            "decided_on": decision.decided_on.isoformat(),
            "owner_role": decision.owner_role,
            "rationale": decision.rationale,
            "conditions": decision.conditions,
        }
    return {
        "gate_id": gate.gate_id,
        "name": gate.name,
        "question": gate.question,
        "status": status,
        "reasons": reasons,
        "upstream": upstream,
        "requirements": requirements,
        "missing_requirements": missing,
        "decision": decision_payload,
        "deliverable_refs": gate.deliverable_refs,
        "reviewer_roles": gate.reviewer_roles,
    }


def build_gate_report(repository: ResearchRepository) -> dict:
    cycle = _gate_cycles(repository.gates)
    ordered = repository.gates if cycle else _gate_order(repository.gates)
    statuses: dict[str, str] = {}
    rows: list[dict] = []
    for gate in ordered:
        row = evaluate_gate(repository, gate, statuses)
        statuses[gate.gate_id] = row["status"]
        rows.append(row)
    summary: dict[str, int] = {}
    for row in rows:
        summary[row["status"]] = summary.get(row["status"], 0) + 1
    return {
        "schema": "vidovo.ipd-gate-report/1",
        "repository_error": cycle,
        "gates": rows,
        "summary": summary,
        "all_passed": bool(rows) and all(row["status"] == PASSED for row in rows),
    }


def _reference_errors(
    repository: ResearchRepository,
    maps: dict[str, dict[str, object]],
) -> list[dict]:
    errors: list[dict] = []

    def require(collection: str, owner: str, field: str, references: Iterable[str]) -> None:
        for missing in _missing(references, set(maps[collection])):
            errors.append(
                _issue(
                    "MISSING_REFERENCE",
                    f"{owner}.{field} references unknown {collection[:-1]} {missing}",
                    collection=collection,
                    owner=owner,
                    field=field,
                    reference=missing,
                )
            )

    for opportunity in repository.opportunities:
        require("needs", opportunity.opportunity_id, "need_ids", opportunity.need_ids)
        require("evidence", opportunity.opportunity_id, "evidence_ids", opportunity.evidence_ids)
    for need in repository.needs:
        require("scenarios", need.need_id, "scenario_ids", need.scenario_ids)
        require("opportunities", need.need_id, "opportunity_ids", need.opportunity_ids)
        require("capabilities", need.need_id, "capability_ids", need.capability_ids)
        require("evidence", need.need_id, "evidence_ids", need.evidence_ids)
    for scenario in repository.scenarios:
        require("needs", scenario.scenario_id, "need_ids", scenario.need_ids)
    for capability in repository.capabilities:
        require("work_orders", capability.capability_id, "work_order_ids", capability.work_order_ids)
        require("scenarios", capability.capability_id, "scenario_ids", capability.scenario_ids)
    for work_order in repository.work_orders:
        require("capabilities", work_order.work_order_id, "capability_id", [work_order.capability_id])
        require("gates", work_order.work_order_id, "gate_id", [work_order.gate_id])
        require("evidence", work_order.work_order_id, "evidence_ids", work_order.evidence_ids)
        require("needs", work_order.work_order_id, "need_ids", work_order.need_ids)
    for gate in repository.gates:
        require("gates", gate.gate_id, "entry_gate_ids", gate.entry_gate_ids)
    for decision in repository.decisions:
        require("gates", decision.decision_id, "gate_id", [decision.gate_id])
        require("evidence", decision.decision_id, "evidence_ids", decision.evidence_ids)
    for experiment in repository.experiments:
        require("gates", experiment.experiment_id, "gate_id", [experiment.gate_id])
        require("scenarios", experiment.experiment_id, "scenario_ids", experiment.scenario_ids)
        require("evidence", experiment.experiment_id, "evidence_ids", experiment.evidence_ids)
    return errors


def _link_errors(
    repository: ResearchRepository,
    maps: dict[str, dict[str, object]],
) -> list[dict]:
    errors: list[dict] = []
    for capability in repository.capabilities:
        for work_order_id in capability.work_order_ids:
            work_order = maps["work_orders"].get(work_order_id)
            if work_order is not None and work_order.capability_id != capability.capability_id:
                errors.append(
                    _issue(
                        "CAPABILITY_MISMATCH",
                        f"{capability.capability_id} lists {work_order_id}, but the work order points to {work_order.capability_id}",
                        owner=capability.capability_id,
                        reference=work_order_id,
                    )
                )
    for work_order in repository.work_orders:
        capability = maps["capabilities"].get(work_order.capability_id)
        if capability is not None and work_order.work_order_id not in capability.work_order_ids:
            errors.append(
                _issue(
                    "CAPABILITY_MISMATCH",
                    f"{work_order.work_order_id} points to {work_order.capability_id}, but the capability does not list it",
                    owner=work_order.work_order_id,
                    reference=work_order.capability_id,
                )
            )
    return errors


def _link_warnings(
    repository: ResearchRepository,
    maps: dict[str, dict[str, object]],
) -> list[dict]:
    warnings: list[dict] = []
    for opportunity in repository.opportunities:
        for need_id in opportunity.need_ids:
            need = maps["needs"].get(need_id)
            if need is not None and opportunity.opportunity_id not in need.opportunity_ids:
                warnings.append(
                    _issue(
                        "ASYMMETRIC_LINK",
                        f"{opportunity.opportunity_id} lists {need_id}, but {need_id} does not list the opportunity",
                        owner=opportunity.opportunity_id,
                        reference=need_id,
                    )
                )
    for need in repository.needs:
        for scenario_id in need.scenario_ids:
            scenario = maps["scenarios"].get(scenario_id)
            if scenario is not None and need.need_id not in scenario.need_ids:
                warnings.append(
                    _issue(
                        "ASYMMETRIC_LINK",
                        f"{need.need_id} lists {scenario_id}, but {scenario_id} does not list the need",
                        owner=need.need_id,
                        reference=scenario_id,
                    )
                )
    return warnings


def _claim_errors(repository: ResearchRepository) -> list[dict]:
    errors: list[dict] = []
    for need in repository.needs:
        if need.status == "VALIDATED" and not _evidence_in(
            repository, need.evidence_ids, domain="USER", min_level="E2"
        ):
            errors.append(
                _issue(
                    "NEED_CLAIM_WITHOUT_EVIDENCE",
                    f"{need.need_id} is VALIDATED without USER E2+ evidence",
                    owner=need.need_id,
                )
            )
    for opportunity in repository.opportunities:
        if opportunity.status != "VALIDATED":
            continue
        has_user = bool(_evidence_in(repository, opportunity.evidence_ids, domain="USER", min_level="E2"))
        has_market = bool(
            _evidence_in(repository, opportunity.evidence_ids, domain="MARKET", min_level="E2")
        )
        if not (has_user and has_market):
            errors.append(
                _issue(
                    "OPPORTUNITY_CLAIM_WITHOUT_EVIDENCE",
                    f"{opportunity.opportunity_id} is VALIDATED without USER E2+ and MARKET E2+ evidence",
                    owner=opportunity.opportunity_id,
                )
            )
    for decision in repository.decisions:
        gate = next((row for row in repository.gates if row.gate_id == decision.gate_id), None)
        if gate is None:
            continue
        if decision.decision == "GO":
            unmet = [
                requirement
                for requirement in (requirement_result(repository, row) for row in gate.requirements)
                if not requirement["met"]
            ]
            if unmet:
                errors.append(
                    _issue(
                        "GO_WITHOUT_EVIDENCE",
                        f"{decision.decision_id} is GO but {gate.gate_id} has unmet requirements",
                        owner=decision.decision_id,
                        requirements=[row["requirement_id"] for row in unmet],
                    )
                )
            if not decision.evidence_ids:
                errors.append(
                    _issue(
                        "GO_WITHOUT_DECISION_EVIDENCE",
                        f"{decision.decision_id} is GO without explicit evidence_ids",
                        owner=decision.decision_id,
                    )
                )
    return errors


def validate_repository(repository: ResearchRepository) -> dict:
    maps = _maps(repository)
    errors = _unique_collection_ids(repository)
    errors.extend(_reference_errors(repository, maps))
    errors.extend(_link_errors(repository, maps))
    errors.extend(_claim_errors(repository))
    cycle = _gate_cycles(repository.gates)
    if cycle:
        errors.append(_issue("GATE_CYCLE", cycle))
    warnings = _link_warnings(repository, maps)

    for need in repository.needs:
        if not need.evidence_ids:
            warnings.append(
                _issue(
                    "NEED_WITHOUT_EVIDENCE",
                    f"{need.need_id} has no evidence records yet",
                    owner=need.need_id,
                )
            )
    if not any(row.domain == "USER" for row in repository.evidence):
        warnings.append(
            _issue(
                "NO_USER_EVIDENCE",
                "repository contains no USER evidence; every user-facing gate must remain blocked",
            )
        )

    counts = {
        "evidence": len(repository.evidence),
        "opportunities": len(repository.opportunities),
        "needs": len(repository.needs),
        "scenarios": len(repository.scenarios),
        "capabilities": len(repository.capabilities),
        "work_orders": len(repository.work_orders),
        "gates": len(repository.gates),
        "decisions": len(repository.decisions),
        "experiments": len(repository.experiments),
    }
    return {
        "schema": "vidovo.ipd-validation/1",
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "counts": counts,
    }


def build_trace_report(repository: ResearchRepository) -> dict:
    maps = _maps(repository)
    errors = _unique_collection_ids(repository)
    errors.extend(_reference_errors(repository, maps))
    errors.extend(_claim_errors(repository))
    errors.extend(_link_errors(repository, maps))
    warnings: list[dict] = []
    for opportunity in repository.opportunities:
        if not opportunity.need_ids:
            errors.append(
                _issue(
                    "ORPHAN_OPPORTUNITY",
                    f"{opportunity.opportunity_id} has no linked need",
                    owner=opportunity.opportunity_id,
                )
            )
    for need in repository.needs:
        if not need.opportunity_ids:
            errors.append(
                _issue("ORPHAN_NEED", f"{need.need_id} has no linked opportunity", owner=need.need_id)
            )
        if not need.capability_ids:
            errors.append(
                _issue("ORPHAN_NEED", f"{need.need_id} has no linked capability", owner=need.need_id)
            )
        for scenario_id in need.scenario_ids:
            scenario = maps["scenarios"].get(scenario_id)
            if scenario is not None and need.need_id not in scenario.need_ids:
                warnings.append(
                    _issue(
                        "ASYMMETRIC_LINK",
                        f"{need.need_id} lists {scenario_id}, but the scenario does not list the need",
                        owner=need.need_id,
                    )
                )
    for scenario in repository.scenarios:
        linked = [maps["needs"].get(need_id) for need_id in scenario.need_ids]
        if not any(need is not None and need.capability_ids for need in linked):
            errors.append(
                _issue(
                    "SCENARIO_WITHOUT_CAPABILITY",
                    f"{scenario.scenario_id} has no need linked to a capability",
                    owner=scenario.scenario_id,
                )
            )
    for capability in repository.capabilities:
        done = [
            maps["work_orders"][work_order_id]
            for work_order_id in capability.work_order_ids
            if work_order_id in maps["work_orders"]
            and maps["work_orders"][work_order_id].status == "DONE"
        ]
        if not done:
            warnings.append(
                _issue(
                    "CAPABILITY_WITHOUT_DONE_WORK",
                    f"{capability.capability_id} has no DONE work order",
                    owner=capability.capability_id,
                )
            )
    if not any(row.domain == "USER" for row in repository.evidence):
        warnings.append(
            _issue(
                "NO_USER_EVIDENCE",
                "no USER evidence exists; validated-need and validated-opportunity claims are unavailable",
            )
        )

    needs_with_problem = sum(
        bool(_evidence_in(repository, need.evidence_ids, domain="USER", min_level="E2"))
        for need in repository.needs
    )
    needs_with_behavior = sum(
        bool(_evidence_in(repository, need.evidence_ids, domain="USER", min_level="E3"))
        for need in repository.needs
    )
    opportunities_with_market = sum(
        bool(_evidence_in(repository, opportunity.evidence_ids, domain="MARKET", min_level="E1"))
        for opportunity in repository.opportunities
    )
    scenario_capability = 0
    for scenario in repository.scenarios:
        linked = [maps["needs"].get(need_id) for need_id in scenario.need_ids]
        if any(need is not None and need.capability_ids for need in linked):
            scenario_capability += 1
    done_orders = [row for row in repository.work_orders if row.status == "DONE"]
    done_with_evidence = [row for row in done_orders if row.test_refs or row.evidence_ids]

    return {
        "schema": "vidovo.ipd-trace-report/1",
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "coverage": {
            "needs": len(repository.needs),
            "needs_with_user_problem_evidence": needs_with_problem,
            "needs_with_user_behavior_evidence": needs_with_behavior,
            "opportunities": len(repository.opportunities),
            "opportunities_with_market_evidence": opportunities_with_market,
            "scenarios": len(repository.scenarios),
            "scenarios_with_capability": scenario_capability,
            "capabilities": len(repository.capabilities),
            "capabilities_with_done_work_order": sum(
                1
                for capability in repository.capabilities
                if any(
                    maps["work_orders"].get(work_order_id) is not None
                    and maps["work_orders"][work_order_id].status == "DONE"
                    for work_order_id in capability.work_order_ids
                )
            ),
            "done_work_orders": len(done_orders),
            "done_work_orders_with_evidence": len(done_with_evidence),
        },
    }


def build_status(repository: ResearchRepository) -> dict:
    gate_report = build_gate_report(repository)
    by_domain: dict[str, int] = {}
    by_level: dict[str, int] = {}
    for evidence in repository.evidence:
        by_domain[evidence.domain] = by_domain.get(evidence.domain, 0) + 1
        by_level[evidence.level] = by_level.get(evidence.level, 0) + 1
    next_gate = next((row for row in gate_report["gates"] if row["status"] != PASSED), None)
    return {
        "schema": "vidovo.ipd-status/1",
        "product": repository.product,
        "updated_on": repository.updated_on.isoformat(),
        "status_note": repository.status_note,
        "counts": {
            "evidence": len(repository.evidence),
            "evidence_by_domain": by_domain,
            "evidence_by_level": by_level,
            "opportunities": len(repository.opportunities),
            "needs": len(repository.needs),
            "needs_validated": sum(1 for row in repository.needs if row.status == "VALIDATED"),
            "scenarios": len(repository.scenarios),
            "capabilities": len(repository.capabilities),
            "work_orders": len(repository.work_orders),
            "work_orders_done": sum(1 for row in repository.work_orders if row.status == "DONE"),
            "gates_passed": sum(1 for row in gate_report["gates"] if row["status"] == PASSED),
            "decisions": len(repository.decisions),
            "experiments": len(repository.experiments),
        },
        "gates": [
            {"gate_id": row["gate_id"], "name": row["name"], "status": row["status"]}
            for row in gate_report["gates"]
        ],
        "next_gate": None
        if next_gate is None
        else {
            "gate_id": next_gate["gate_id"],
            "name": next_gate["name"],
            "status": next_gate["status"],
            "missing_requirements": [
                row["requirement_id"] for row in next_gate["missing_requirements"]
            ],
        },
    }


__all__ = [
    "BLOCKED",
    "HELD",
    "INVALID",
    "LEVEL_ORDER",
    "PASSED",
    "PIVOTED",
    "READY",
    "STOPPED",
    "build_gate_report",
    "build_status",
    "build_trace_report",
    "dump_repository",
    "evaluate_gate",
    "load_repository",
    "requirement_result",
    "validate_repository",
]
