from __future__ import annotations

import json
import re
import shutil
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

from agent360.director import apply_sequence_selection, rebuild_sequence_plan
from agent360.editorial import preferred_motion
from agent360.job_executor import finalize_delivery, parse_editing_intent
from agent360.jobs import ArtifactRef, JobManifest
from agent360.selection import apply_human_candidate_review, editorial_range_for_budget
from agent360.edit_pipeline import _target_for_candidate
from agent360.spatial.critic import evaluate_post_render_shot_critic
from agent360.spatial.graph import SpatialGraph
from agent360.spatial.planning import (
    ShotCandidatePlan,
    ShotIntent,
    ShotPlanV2,
    generate_viewpoint_candidates,
)
from agent360.spatial.render import source_range_for_plan
from agent360.spatial.workflows import NAMESPACE, render_selected_project_shots
from uep.media import EquirectangularSphericalStream
from uep.project import UEPProject, sha256_file
from uep.validation import _path_from_uri


def _next_version(workspace: Path) -> int:
    versions = workspace / "versions"
    numbers = [
        int(match.group(1))
        for path in versions.glob("v*")
        if path.is_dir() and (match := re.fullmatch(r"v(\d+)", path.name))
    ]
    return max(numbers, default=1) + 1


def _copy_extensions(previous: UEPProject, project: UEPProject) -> None:
    directory = previous.path / "extensions" / NAMESPACE
    for path in directory.glob("*.json"):
        project.save_extension(
            NAMESPACE,
            path.stem,
            json.loads(path.read_text(encoding="utf-8")),
        )


def _relative_to(path: Path, directory: Path) -> Path | None:
    try:
        return path.resolve().relative_to(directory.resolve())
    except ValueError:
        return None


def _copy_review_inputs(
    job: JobManifest,
    previous_project: UEPProject,
    project: UEPProject,
    version_workspace: Path,
) -> tuple[list[ArtifactRef], list[tuple[ArtifactRef, Path, dict]]]:
    delivery_kinds = {
        "mp4",
        "html",
        "uep_project",
        "proof_bundle",
        "premiere_xml",
        "resolve_otio",
    }
    artifacts = []
    pools = []
    for artifact in job.artifacts:
        if artifact.kind == "candidate_pool":
            previous_path = Path(artifact.uri)
            relative = _relative_to(previous_path, previous_project.path.parent)
            if relative is None or relative.parts[0] != "assets":
                relative = Path("assets") / previous_path.parent.name / previous_path.name
            pool_path = version_workspace / relative
            pool_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(previous_path, pool_path)
            pool_payload = json.loads(previous_path.read_text(encoding="utf-8"))
            for candidate in pool_payload.get("candidates", []):
                for evidence_ref in candidate.get("evidence_refs", []):
                    source_evidence = previous_path.parent / Path(evidence_ref).name
                    target_evidence = pool_path.parent / Path(evidence_ref).name
                    if source_evidence.is_file() and not target_evidence.exists():
                        shutil.copy2(source_evidence, target_evidence)
            copied = artifact.model_copy(update={"uri": str(pool_path)})
            artifacts.append(copied)
            pools.append((copied, pool_path, json.loads(previous_path.read_text(encoding="utf-8"))))
            continue
        if artifact.kind in delivery_kinds:
            continue
        if artifact.uri:
            previous_path = Path(artifact.uri)
            relative = _relative_to(previous_path, previous_project.path)
            if relative is not None:
                artifact = artifact.model_copy(
                    update={"uri": str(project.path / relative)}
                )
        artifacts.append(artifact)
    return artifacts, pools


def _decisions_for_pool(pool: dict, decisions: dict) -> dict:
    keys = {
        key
        for candidate in pool["candidates"]
        for key in (candidate["candidate_id"], candidate.get("review_id"))
        if key
    }
    return {key: value for key, value in decisions.items() if key in keys}


def _pool_document_id(project: UEPProject, original_pool: dict) -> str:
    candidate_ids = {value["candidate_id"] for value in original_pool["candidates"]}
    matches = []
    for path in (project.path / "extensions" / NAMESPACE).glob("candidate_pool_*.json"):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("asset_id") != original_pool.get("asset_id"):
            continue
        if {value["candidate_id"] for value in payload.get("candidates", [])} == candidate_ids:
            matches.append(path.stem)
    if len(matches) != 1:
        raise ValueError(f"cannot uniquely match candidate pool extension for {original_pool.get('asset_id')}")
    return matches[0]


def _review_pools(
    project: UEPProject,
    pools: list[tuple[ArtifactRef, Path, dict]],
    decisions: dict,
) -> list[dict]:
    known = {
        key
        for _, _, pool in pools
        for candidate in pool["candidates"]
        for key in (candidate["candidate_id"], candidate.get("review_id"))
        if key
    }
    unknown = sorted(set(decisions) - known)
    if unknown:
        raise ValueError(f"unknown candidates: {', '.join(unknown)}")
    reports = []
    for _, pool_path, original_pool in pools:
        local_decisions = _decisions_for_pool(original_pool, decisions)
        report = (
            apply_human_candidate_review(pool_path, local_decisions)
            if local_decisions
            else json.loads(pool_path.read_text(encoding="utf-8"))
        )
        project.save_extension(
            NAMESPACE,
            _pool_document_id(project, original_pool),
            report,
        )
        reports.append(report)
    return reports


def _plan_key(plan: dict) -> str:
    return plan.get("review_id") or f"{plan['asset_id']}:{plan['local_candidate_id']}"


def _plan_decision(plan: dict, decisions: dict) -> str | None:
    for key in (plan.get("review_id"), plan.get("local_candidate_id"), plan.get("candidate_id")):
        if key in decisions:
            return decisions[key]
    return None


def _selected_duration_ns(previous_project: UEPProject, plan: dict) -> int:
    binding = next(
        (shot for shot in previous_project.shots() if shot.shot_id == plan["shot_id"]),
        None,
    )
    if binding is not None:
        return binding.source_range_ns[1] - binding.source_range_ns[0]
    return plan["source_range_ns"][1] - plan["source_range_ns"][0]


def _source_info(graph: SpatialGraph) -> tuple[int, Fraction]:
    if graph.source_uri is None:
        raise ValueError("spatial graph has no spherical source URI")
    with EquirectangularSphericalStream(_path_from_uri(graph.source_uri)) as stream:
        return stream.duration_ns, stream.frame_rate


def _add_newly_selected_plans(project: UEPProject, payload: dict, intent, decisions: dict) -> None:
    existing = {_plan_key(value["plan"]) for value in payload["candidates"]}
    graphs = {
        graph.graph_id: graph
        for graph in (
            SpatialGraph.model_validate(project.read_extension(NAMESPACE, document_id))
            for document_id in payload["graph_document_ids"].values()
        )
    }
    graphs_by_asset = {graph.asset_id: graph for graph in graphs.values()}
    for path in (project.path / "extensions" / NAMESPACE).glob("candidate_pool_*.json"):
        pool = json.loads(path.read_text(encoding="utf-8"))
        graph = graphs_by_asset.get(pool.get("asset_id"))
        if graph is None:
            continue
        for candidate in pool["selected_highlights"]:
            review_id = candidate.get("review_id") or f"{pool['asset_id']}:{candidate['candidate_id']}"
            decision = decisions.get(review_id, decisions.get(candidate["candidate_id"]))
            if decision != "SELECTED" or review_id in existing:
                continue
            editorial = candidate.get("editorial")
            subject = _target_for_candidate(graph, candidate)
            if editorial and editorial["subject_ids"] and subject == "scene_anchor":
                continue
            preferred = preferred_motion(editorial["scene"], subject) if editorial else intent.camera_action
            generated = generate_viewpoint_candidates(
                graph,
                subject,
                aspect_ratio=intent.aspect_ratio,
                source_range_ns=tuple(candidate["source_range_ns"]),
                candidate_id=candidate["candidate_id"],
                review_id=review_id,
                source_dimensions=pool.get("source_dimensions"),
                editorial=editorial,
                intent=ShotIntent(
                    target_subject=subject, aspect_ratio=intent.aspect_ratio,
                    camera_action=intent.camera_action if intent.camera_action_pinned else preferred,
                ),
            )
            payload["candidates"].extend(
                value.model_dump(mode="json", by_alias=True) for value in generated
            )
            existing.add(review_id)


def _apply_plan_decisions(
    job: JobManifest,
    previous_project: UEPProject,
    project: UEPProject,
    decisions: dict,
) -> tuple[list[str], dict]:
    payload = deepcopy(project.read_extension(NAMESPACE, "shot_plans"))
    intent = parse_editing_intent(job.task, job.preferences, job.output)
    _add_newly_selected_plans(project, payload, intent, decisions)
    groups = {}
    for index, candidate in enumerate(payload["candidates"]):
        groups.setdefault(_plan_key(candidate["plan"]), []).append(index)

    used_duration_ns = 0
    for indices in groups.values():
        group = [payload["candidates"][index] for index in indices]
        selected = next((value for value in group if value["selected"]), None)
        if selected is None:
            continue
        decision = _plan_decision(selected["plan"], decisions)
        if decision in ("REJECTED", "UNVERIFIED"):
            continue
        used_duration_ns += _selected_duration_ns(previous_project, selected["plan"])

    graphs = {}
    source_info = {}
    exclusions = []
    target_duration_ns = intent.target_duration_ns
    for indices in groups.values():
        group = [payload["candidates"][index] for index in indices]
        first_plan = group[0]["plan"]
        decision = _plan_decision(first_plan, decisions)
        was_selected = any(value["selected"] for value in group)
        if decision in ("REJECTED", "UNVERIFIED"):
            for index in indices:
                payload["candidates"][index]["selected"] = False
            continue
        if decision != "SELECTED":
            continue

        remaining_ns = target_duration_ns - used_duration_ns if target_duration_ns is not None else None
        if not was_selected and remaining_ns is not None:
            graph_id = first_plan["graph_id"]
            if graph_id not in graphs:
                document_id = payload["graph_document_ids"][graph_id]
                graphs[graph_id] = SpatialGraph.model_validate(
                    project.read_extension(NAMESPACE, document_id)
                )
            if graph_id not in source_info:
                source_info[graph_id] = _source_info(graphs[graph_id])
            source_duration_ns, frame_rate = source_info[graph_id]
            frame_duration_ns = Fraction(
                1_000_000_000 * frame_rate.denominator,
                frame_rate.numerator,
            )
            if remaining_ns < frame_duration_ns:
                reason = (
                    f"TARGET_BUDGET_EXHAUSTED: remaining {remaining_ns}ns is less than "
                    f"one output frame ({frame_duration_ns}ns)"
                )
                exclusions.append(first_plan.get("review_id") or first_plan["local_candidate_id"])
                for index in indices:
                    payload["candidates"][index].update(
                        {
                            "selected": False,
                            "budget_status": "EXCLUDED",
                            "exclusion_reason": reason,
                        }
                    )
                continue

        aligned_duration_ns = None
        preferred_action = intent.camera_action
        if first_plan.get("editorial") and not intent.camera_action_pinned:
            preferred_action = preferred_motion(first_plan["editorial"]["scene"], first_plan["target_subject"])
        chosen = next((value for value in group if value["selected"]), None)
        if chosen is None:
            chosen = next((value for value in group if value["plan"]["camera_action"] == preferred_action), None)
        for index in indices:
            candidate = payload["candidates"][index]
            plan = deepcopy(candidate["plan"])
            if not was_selected and remaining_ns is not None:
                requested_range = plan.get("requested_source_range_ns") or plan["source_range_ns"]
                start_ns, end_ns = requested_range[0], min(requested_range[1], requested_range[0] + remaining_ns)
                if plan.get("editorial"):
                    peak = plan["editorial"].get("peak_range_ns")
                    trim_input = {"source_range_ns": requested_range,
                                  "editorial": {"phases": {"peak": peak} if peak else {}}}
                    trimmed_range = editorial_range_for_budget(trim_input, remaining_ns)
                    if trimmed_range is None:
                        candidate.update(selected=False, budget_status="EXCLUDED",
                                         exclusion_reason="EVENT_PEAK_EXCEEDS_TARGET_BUDGET")
                        if candidate is chosen:
                            exclusions.append(plan.get("review_id") or plan["local_candidate_id"])
                        continue
                    start_ns, end_ns = trimmed_range
                plan.update(
                    {
                        "source_range_ns": [start_ns, end_ns],
                        "requested_source_range_ns": list(requested_range),
                        "target_duration_ns": remaining_ns,
                    }
                )
            selected = candidate is chosen
            if selected:
                plan["status"] = "HUMAN_VERIFIED"
            candidate.update(
                {
                    "plan": plan,
                    "selected": selected,
                    "budget_status": "INCLUDED",
                    "exclusion_reason": None,
                }
            )
            if selected and not was_selected and remaining_ns is not None:
                try:
                    aligned_range = source_range_for_plan(
                        ShotPlanV2.model_validate(plan), source_duration_ns, frame_rate,
                    )
                except ValueError as error:
                    exclusions.append(plan.get("review_id") or plan["local_candidate_id"])
                    candidate.update(selected=False, budget_status="EXCLUDED", exclusion_reason=str(error))
                    continue
                aligned_duration_ns = aligned_range[1] - aligned_range[0]
        if aligned_duration_ns is not None:
            used_duration_ns += aligned_duration_ns

    budget_receipt = {
        "target_duration_ns": target_duration_ns,
        "used_target_duration_ns": used_duration_ns,
        "remaining_target_duration_ns": (
            target_duration_ns - used_duration_ns if target_duration_ns is not None else None
        ),
        "excluded_review_ids": exclusions,
    }
    payload["review_budget_receipt"] = budget_receipt
    ordered, sequence_plan = rebuild_sequence_plan(
        [ShotCandidatePlan.model_validate(value) for value in payload["candidates"]],
        edit_goal=intent.edit_goal,
        scene=intent.scene,
        pace=intent.pace,
        camera_action_pinned=intent.camera_action_pinned,
    )
    apply_sequence_selection(payload["candidates"], ordered)
    project.save_extension(NAMESPACE, "shot_plans", payload)
    project.save_extension(
        NAMESPACE,
        "sequence_plan",
        sequence_plan.model_dump(mode="json", by_alias=True),
    )
    updated_by_shot_id = {
        value["plan"]["shot_id"]: value for value in payload["candidates"]
    }
    for path in (project.path / "extensions" / NAMESPACE).glob("shot_plans_*.json"):
        document = json.loads(path.read_text(encoding="utf-8"))
        if document.get("asset_id"):
            document["candidates"] = [
                value
                for value in payload["candidates"]
                if value["plan"]["asset_id"] == document["asset_id"]
            ]
        else:
            document["candidates"] = [
                updated_by_shot_id.get(value["plan"]["shot_id"], value)
                for value in document["candidates"]
            ]
        document["review_budget_receipt"] = budget_receipt
        project.save_extension(NAMESPACE, path.stem, document)
    return exclusions, budget_receipt


def _receipt_lineage(job: JobManifest, previous_project: UEPProject) -> list[str]:
    receipts = []
    previous_workspace = previous_project.path.parent.resolve()
    for value in job.receipt_refs:
        path = Path(value)
        if _relative_to(path, previous_workspace) is not None:
            continue
        if path.exists():
            receipts.append(value)
    return receipts


def _result(
    delivery: dict,
    render_result: dict,
    reports: list[dict],
    version: int,
    project: UEPProject,
    exclusions: list[str],
) -> dict:
    shots = render_result["shots"]
    errors = [shot["error"] for shot in shots if shot.get("error")]
    if exclusions:
        errors.append(f"target budget excluded: {', '.join(exclusions)}")
    status = "DELIVERED" if delivery["status"] == "DELIVERED" and not exclusions else "PARTIAL"
    reel = next(
        (artifact for artifact in delivery["artifacts"] if artifact.artifact_id == "highlight_reel"),
        None,
    )
    return {
        **delivery,
        "status": status,
        "render_status": render_result["status"],
        "error": "; ".join(
            value for value in [delivery.get("error"), *errors] if value
        ) or None,
        "project_version": version,
        "project_path": str(project.path),
        "selected_candidate_ids": [shot["candidate_id"] for shot in shots],
        "selected_review_ids": [shot["plan"].get("review_id") for shot in shots],
        "shots": shots,
        "reused_shot_ids": render_result.get("reused_shot_ids", []),
        "reel_sha256": sha256_file(Path(reel.uri)) if reel and reel.uri else None,
        "candidates": [candidate for report in reports for candidate in report["candidates"]],
        "reviewed_pools": reports,
        "budget_excluded_review_ids": exclusions,
        "artifacts": [
            artifact.model_dump(mode="json", by_alias=True)
            for artifact in delivery["artifacts"]
        ],
    }


def apply_candidate_review(job: JobManifest, workspace: Path, decisions: dict, *,
                           repair_shot_ids: frozenset[str] = frozenset()) -> dict:
    if job.status != "DELIVERED" and not (repair_shot_ids and job.status == "PARTIAL"):
        raise ValueError(
            f"candidate review requires DELIVERED job; current status is {job.status}"
        )
    previous_project = UEPProject.open(Path(job.stage_refs["project_path"]))
    if repair_shot_ids:
        if decisions:
            raise ValueError("repair uses the existing shot selection; submit editorial changes separately")
        payload = previous_project.read_extension(NAMESPACE, "shot_plans")
        selected = {item["plan"]["shot_id"] for item in payload["candidates"] if item["selected"]}
        if repair_shot_ids - selected:
            raise ValueError("repair requires selected shot IDs: " +
                             ", ".join(sorted(repair_shot_ids - selected)))
    version = _next_version(workspace)
    version_workspace = workspace / "versions" / f"v{version}"
    version_workspace.mkdir(parents=True, exist_ok=False)
    project = UEPProject.create(
        version_workspace / f"project_v{version}.uep",
        f"{job.task} — review v{version}",
    )
    _copy_extensions(previous_project, project)
    artifacts, pools = _copy_review_inputs(
        job,
        previous_project,
        project,
        version_workspace,
    )
    reports = _review_pools(project, pools, decisions)
    exclusions, _ = _apply_plan_decisions(job, previous_project, project, decisions)
    render_result = render_selected_project_shots(
        project,
        version_workspace / "renders",
        include_nle=job.output.include_uep,
        reuse_from_project=previous_project,
        repair_shot_ids=repair_shot_ids,
    )
    critic_reports = [
        evaluate_post_render_shot_critic(
            ShotPlanV2.model_validate(shot["plan"]),
            shot.get("quality") or {},
        )
        for shot in render_result["shots"]
        if shot.get("plan")
    ]
    unresolved_shot_ids = [
        report["shot_id"] for report in critic_reports if report["status"] == "FAIL"
    ]
    render_result["critic"] = {
        "status": "PARTIAL" if unresolved_shot_ids else "PASS",
        "reports": critic_reports,
        "rework_receipts": [],
        "unresolved_shot_ids": unresolved_shot_ids,
    }
    project.save_extension(
        NAMESPACE,
        "shot_critic",
        {
            "schema": "org.ovolab.vidovo.shot-critic-set/1",
            **render_result["critic"],
        },
    )
    receipts = _receipt_lineage(job, previous_project)
    receipts.append(render_result["receipt"])
    working_job = job.model_copy(deep=True)
    delivery = finalize_delivery(
        working_job,
        version_workspace,
        render_result["shots"],
        [candidate for report in reports for candidate in report["candidates"]],
        artifacts,
        receipts,
        project=project,
        render_result=render_result,
    )
    result = _result(delivery, render_result, reports, version, project, exclusions)
    result["requested_repair_shot_ids"] = sorted(repair_shot_ids)
    if result["status"] != "DELIVERED":
        return result

    job.artifacts = delivery["artifacts"]
    job.receipt_refs = delivery["receipt_refs"]
    job.stage_refs.update(working_job.stage_refs)
    job.stage_refs["shot_plans"] = str(
        project.path / "extensions" / NAMESPACE / "shot_plans.json"
    )
    if not repair_shot_ids:
        job.stage_refs["reviewed"] = "true"
    job.status = "DELIVERED"
    job.current_stage = "DELIVERED"
    job.progress = 1
    job.error = None
    return result
