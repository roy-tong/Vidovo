"""Repeatable editorial review for frozen source and task conditions."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, model_validator

from agent360.editorial import EVENT_TAXONOMY, CameraAction, EditorialModel, NonBlank, Scene, TimeRange
from agent360.jobs import JobManifest
from agent360.spatial.workflows import NAMESPACE
from uep.evaluation import PairwiseComparison, summarize_pairwise, temporal_iou
from uep.project import UEPProject

Rating = Annotated[int, Field(strict=True, ge=1, le=5)]
Ratio = Annotated[float, Field(ge=0, le=1)]
ReviewerRole = Literal["EXPERT", "TARGET_USER", "INDEPENDENT"]
Baseline = Literal["VIDOVO", "HUMAN_PRO", "INSTA360_STUDIO", "DJI"]
RootCause = Literal["Understand", "Viewpoint", "Composition", "Motion", "Director", "Render", "UX"]
DefectSeverity = Literal["S0", "S1", "S2", "S3"]
HardFailure = Literal[
    "required_event_missing", "key_action_out_of_frame", "wrong_identity_or_event",
    "severe_stitching_or_corruption", "unreadable_interaction", "severe_av_desync",
    "unplayable_output", "explicit_request_unmet",
]
TECHNICAL_CHALLENGES = (
    "fast_motion",
    "subject_occlusion",
    "sudden_out_of_frame",
    "multi_subject_motion",
    "near_stitch_seam",
    "near_spherical_pole",
    "low_light",
    "complex_background",
    "imu_anomaly",
    "missing_audio",
    "low_source_resolution",
    "long_idle_footage",
)
SHOT_WEIGHTS = (20, 20, 15, 15, 10, 10, 10)
FILM_WEIGHTS = (25, 25, 15, 20, 10, 5)
MIN_IOU = 0.3


class ReferenceEvent(EditorialModel):
    event_id: NonBlank
    event_type: NonBlank
    grade: Literal["S", "A", "B", "C"]
    acceptable_ranges_ns: list[TimeRange] = Field(min_length=1)
    acceptable_viewpoints: list[NonBlank] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_ranges(self):
        if any(start >= end for start, end in self.acceptable_ranges_ns):
            raise ValueError("reference ranges must be non-empty")
        return self


class Prediction(EditorialModel):
    candidate_id: NonBlank
    event_type: NonBlank | None = None
    range_ns: TimeRange

    @model_validator(mode="after")
    def check_range(self):
        if self.range_ns[0] >= self.range_ns[1]:
            raise ValueError("prediction range must be non-empty")
        return self


class ShotObservation(EditorialModel):
    shot_id: NonBlank
    motion: CameraAction
    peak_visible_ratio: Ratio | None = None
    evidence_ref: NonBlank | None = None
    objective_metrics: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_evidence(self):
        if self.peak_visible_ratio is not None and not self.evidence_ref:
            raise ValueError("peak visible ratio requires a measurement reference")
        return self


class DefectRecord(EditorialModel):
    defect_id: NonBlank
    description: NonBlank
    root_cause: RootCause
    severity: DefectSeverity
    recommendation: NonBlank


class ShotRating(EditorialModel):
    mos: Rating
    dimensions: tuple[Rating, Rating, Rating, Rating, Rating, Rating, Rating]


class HumanReview(EditorialModel):
    reviewer_id: NonBlank
    role: ReviewerRole
    blind: Literal[True]
    evidence_ref: NonBlank
    shot_ratings: dict[str, ShotRating]
    film_mos: Rating
    film_dimensions: tuple[Rating, Rating, Rating, Rating, Rating, Rating]
    hard_failures: list[HardFailure]


class TechnicalReview(EditorialModel):
    evidence_ref: NonBlank
    major_defects: list[NonBlank] = Field(default_factory=list)
    defects: list[DefectRecord] = Field(default_factory=list)
    hard_failures: list[HardFailure] = Field(default_factory=list)
    av_sync_error_frames: Annotated[float, Field(ge=0)] | None = None


class MethodRun(EditorialModel):
    method: Baseline
    version: NonBlank
    artifact_ref: NonBlank
    candidates: list[Prediction] | None = None
    selected: list[Prediction] | None = None
    shots: list[ShotObservation] | None = None
    reviews: list[HumanReview] = Field(default_factory=list)
    technical: TechnicalReview | None = None
    objective_summary: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_identities(self):
        for predictions in (self.candidates, self.selected):
            if predictions is not None:
                _require_unique([item.candidate_id for item in predictions], "candidate IDs")
        shot_ids = [shot.shot_id for shot in self.shots or []]
        _require_unique(shot_ids, "shot IDs")
        _require_unique([review.reviewer_id.casefold() for review in self.reviews], "reviewers")
        if any(not review.shot_ratings.keys() <= set(shot_ids) for review in self.reviews):
            raise ValueError("shot ratings must refer to known rendered shots")
        if self.candidates is not None and not {
            item.candidate_id for item in self.selected or []
        } <= {item.candidate_id for item in self.candidates}:
            raise ValueError("selected IDs must occur in the candidate pool")
        return self


def _require_unique(values: list[str], name: str) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"{name} must be unique")


class BenchmarkCase(EditorialModel):
    case_id: NonBlank
    session_id: NonBlank
    split: Literal["TRAIN", "VALIDATION", "TEST"] = "TEST"
    scene: Scene
    intent: NonBlank
    source_kind: Literal["REAL_WORLD_GOLD", "REAL_WORLD_UNANNOTATED", "SYNTHETIC_FIXTURE"]
    source_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    source_duration_ns: int = Field(gt=0)
    source_has_audio: bool
    target_duration_ns: int = Field(gt=0)
    aspect_ratio: Literal["16:9", "9:16"]
    challenges: list[NonBlank] = Field(default_factory=list)
    reference_reviewers: list[NonBlank] = Field(default_factory=list)
    adjudication_ref: NonBlank | None = None
    source_authorization_ref: NonBlank | None = None
    events: list[ReferenceEvent] = Field(default_factory=list)
    required_event_ids: list[NonBlank] = Field(default_factory=list)
    blind_pairs: list[PairwiseComparison] = Field(default_factory=list)
    runs: list[MethodRun] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_conditions(self):
        _require_unique([item.event_id for item in self.events], "gold event IDs")
        _require_unique([item.method for item in self.runs], "baseline methods")
        _require_unique(self.required_event_ids, "required event IDs")
        if not set(self.required_event_ids) <= {item.event_id for item in self.events if item.grade != "C"}:
            raise ValueError("required event IDs must refer to S/A/B reference events")
        methods = {run.method for run in self.runs}
        ratings = set()
        for pair in self.blind_pairs:
            labels = tuple(sorted((pair.left_system, pair.right_system)))
            rating = (pair.reviewer.strip().casefold(), labels)
            if not set(labels) <= methods or rating in ratings or not pair.evidence or not rating[0]:
                raise ValueError("blind pairs require recorded runs, unique reviewers per pair and evidence")
            ratings.add(rating)
        _require_unique([name.casefold() for name in self.reference_reviewers], "reference reviewers")
        ranges = [
            interval for event in self.events for interval in event.acceptable_ranges_ns
        ] + [
            prediction.range_ns for run in self.runs
            for prediction in [*(run.candidates or []), *(run.selected or [])]
        ]
        if any(end > self.source_duration_ns for _, end in ranges):
            raise ValueError("benchmark time ranges must be inside the frozen source")
        return self

    @property
    def gold_ready(self) -> bool:
        return (self.source_kind == "REAL_WORLD_GOLD" and len(self.reference_reviewers) >= 2
                and bool(self.adjudication_ref) and bool(self.source_authorization_ref))


class BenchmarkInput(EditorialModel):
    schema_: Literal["org.ovolab.vidovo.editorial-benchmark/1"] = Field(alias="schema")
    dataset_version: NonBlank
    cases: list[BenchmarkCase] = Field(min_length=1)

    @model_validator(mode="after")
    def check_splits(self):
        _require_unique([case.case_id for case in self.cases], "benchmark case IDs")
        partitions = {}
        sources = {}
        for case in self.cases:
            identity = (case.scene, case.source_duration_ns, case.source_has_audio)
            if sources.setdefault(case.source_sha256, identity) != identity:
                raise ValueError("the same frozen source needs consistent scene, duration and audio")
            for key in (("session", case.session_id), ("source", case.source_sha256)):
                if partitions.setdefault(key, case.split) != case.split:
                    raise ValueError("the same capture session or source cannot cross splits")
        return self


def _event_match(prediction: Prediction, event: ReferenceEvent, *, require_type: bool) -> float:
    if require_type and prediction.event_type != event.event_type:
        return 0.0
    return max(temporal_iou(prediction.range_ns, interval) for interval in event.acceptable_ranges_ns)


def _matches(predictions: list[Prediction], events: list[ReferenceEvent], *,
             require_type: bool) -> list[dict]:
    """Maximum-cardinality one-to-one matching, preferring stronger edges locally."""
    options = []
    for prediction in predictions:
        overlaps = [
            (_event_match(prediction, event, require_type=require_type), index)
            for index, event in enumerate(events)
        ]
        options.append(sorted(
            ((overlap, index) for overlap, index in overlaps if overlap >= MIN_IOU),
            key=lambda item: (-item[0], events[item[1]].event_id),
        ))

    assigned = {}

    def assign(prediction_index: int, visited: set[int]) -> bool:
        for overlap, event_index in options[prediction_index]:
            if event_index in visited:
                continue
            visited.add(event_index)
            previous = assigned.get(event_index)
            if previous is None or assign(previous[0], visited):
                assigned[event_index] = (prediction_index, overlap)
                return True
        return False

    for index in sorted(range(len(predictions)), key=lambda i: predictions[i].candidate_id):
        assign(index, set())
    return [
        {"candidate_id": predictions[index].candidate_id, "event_id": events[event_index].event_id,
         "temporal_iou": overlap}
        for event_index, (index, overlap) in sorted(assigned.items())
    ]


def _weighted(scores, weights) -> float:
    return sum(score * weight for score, weight in zip(scores, weights)) / 5


def _mean(values) -> float | None:
    values = list(values)
    return mean(values) if values else None


def _fraction(matches: int, total: int) -> dict:
    return {"matches": matches, "total": total, "value": matches / total if total else None}


def _gate(value, threshold, *, observed, direction="min", applicable=True) -> dict:
    status = "UNCHECKED"
    if not applicable:
        status = "NOT_APPLICABLE"
    elif observed and value is not None:
        passed = value >= threshold if direction == "min" else value <= threshold
        status = "PASS" if passed else "FAIL"
    return {"value": value, "threshold": threshold, "direction": direction, "status": status}


def _run_report(case: BenchmarkCase, run: MethodRun) -> dict:
    priority_events = [event for event in case.events if event.grade in ("S", "A")]
    valid_highlights = [event for event in case.events if event.grade != "C"]
    found = _matches(run.candidates or [], priority_events, require_type=False)
    selected = _matches(run.selected or [], valid_highlights, require_type=True)
    recall = _fraction(len(found), len(priority_events))
    precision = _fraction(len(selected), len(run.selected or []))
    follows = [shot for shot in run.shots or [] if shot.motion == "Follow"]
    peak_visibility = min(
        (shot.peak_visible_ratio for shot in follows if shot.peak_visible_ratio is not None),
        default=None,
    )
    reviewed_shots = run.shots or []
    review_ready = (
        len(run.reviews) >= 3
        and {review.role for review in run.reviews} == {"EXPERT", "TARGET_USER", "INDEPENDENT"}
    )
    shot_mos = {
        role: _mean(rating.mos for review in run.reviews if review.role == role
                    for rating in review.shot_ratings.values())
        for role in ("EXPERT", "TARGET_USER", "INDEPENDENT")
    }
    film_mos = {
        role: _mean(review.film_mos for review in run.reviews if review.role == role)
        for role in shot_mos
    }
    full_shot_panel = bool(reviewed_shots) and all(
        len(review.shot_ratings) == len(reviewed_shots) for review in run.reviews
    )
    shot_scores = {
        shot.shot_id: _mean(
            _weighted(review.shot_ratings[shot.shot_id].dimensions, SHOT_WEIGHTS)
            for review in run.reviews if shot.shot_id in review.shot_ratings
        ) for shot in reviewed_shots
    }
    film_score = _mean(_weighted(review.film_dimensions, FILM_WEIGHTS) for review in run.reviews)
    hard_failures = {failure for review in run.reviews for failure in review.hard_failures}
    if run.technical:
        hard_failures.update(run.technical.hard_failures)
    if peak_visibility == 0:
        hard_failures.add("key_action_out_of_frame")

    release_evidence = case.gold_ready and case.split == "TEST"
    if release_evidence and run.selected is not None:
        selected_events = {match["event_id"] for match in selected}
        if set(case.required_event_ids) - selected_events:
            hard_failures.add("required_event_missing")
    gates = {
        "candidate_recall": _gate(recall["value"], 0.9,
                                  observed=release_evidence and run.candidates is not None,
                                  applicable=bool(priority_events) or not release_evidence),
        "selected_precision": _gate(precision["value"], 0.8,
                                    observed=release_evidence and run.selected is not None),
        "follow_peak_visibility": _gate(
            peak_visibility, 0.95,
            observed=release_evidence and all(shot.peak_visible_ratio is not None for shot in follows),
            applicable=run.shots is None or bool(follows),
        ),
        "shot_mos": _gate(min((v for v in shot_mos.values() if v is not None), default=None), 4.0,
                          observed=release_evidence and review_ready and full_shot_panel),
        "film_mos": _gate(min((v for v in film_mos.values() if v is not None), default=None), 4.0,
                          observed=release_evidence and review_ready),
        "major_defects": _gate(
            (
                len(run.technical.major_defects)
                + sum(1 for item in run.technical.defects if item.severity == "S0")
            ) if run.technical else None,
            0,
            observed=release_evidence, direction="max",
        ),
        "av_sync": _gate(
            run.technical.av_sync_error_frames if run.technical else None, 1,
            observed=release_evidence, direction="max", applicable=case.source_has_audio,
        ),
        "film_score": _gate(film_score, 80, observed=release_evidence and review_ready),
    }
    statuses = {gate["status"] for gate in gates.values()}
    verdict = "FAIL" if hard_failures or "FAIL" in statuses else (
        "UNCHECKED" if "UNCHECKED" in statuses else "PASS"
    )
    defects_by_root_cause: dict[str, int] = defaultdict(int)
    defect_records = []
    if run.technical:
        for defect in run.technical.defects:
            defects_by_root_cause[defect.root_cause] += 1
            defect_records.append(defect.model_dump(mode="json"))

    return {
        "method": run.method, "version": run.version, "artifact_ref": run.artifact_ref,
        "status": verdict, "gates": gates, "hard_failures": sorted(hard_failures),
        "candidate_recall": recall, "selected_precision": precision,
        "candidate_matches": found, "selected_matches": selected,
        "shot_mos_by_role": shot_mos, "film_mos_by_role": film_mos,
        "shot_scores": shot_scores, "film_score": film_score,
        "film_grade": next((letter for cutoff, letter in
                            ((90, "S"), (80, "A"), (70, "B"), (60, "C"), (0, "D"))
                            if film_score is not None and film_score >= cutoff), None),
        "reviewer_count": len(run.reviews),
        "defects": defect_records,
        "defects_by_root_cause": dict(sorted(defects_by_root_cause.items())),
        "objective_summary": run.objective_summary,
    }


def evaluate_editorial_benchmark(document: BenchmarkInput, previous: dict | None = None) -> dict:
    cases = []
    groups = defaultdict(list)
    gold_test_sources = defaultdict(set)
    gold_test_event_keys = set()
    for case in document.cases:
        if case.split == "TEST" and case.gold_ready:
            gold_test_sources[case.scene].add(case.source_sha256)
            gold_test_event_keys.update((case.source_sha256, event.event_id) for event in case.events)
        results = [_run_report(case, run) for run in case.runs]
        frozen = case.model_dump(mode="json", exclude={"runs", "blind_pairs"})
        fingerprint = hashlib.sha256(json.dumps(frozen, sort_keys=True).encode()).hexdigest()
        receipt = case.model_dump(mode="json", exclude={"runs", "events", "blind_pairs"})
        pairs = defaultdict(list)
        for pair in case.blind_pairs:
            pairs[tuple(sorted((pair.left_system, pair.right_system)))].append(pair)
        receipt.update(
            gold_ready=case.gold_ready, runs=results, conditions_sha256=fingerprint,
            blind_pairwise=[
                {"opponent": right, **summarize_pairwise(group, system=left)}
                for (left, right), group in sorted(pairs.items())
            ],
        )
        cases.append(receipt)
        if case.split == "TEST":
            groups[(case.scene, case.intent)].append(next(
                (run["status"] for run in results if run["method"] == "VIDOVO"), "UNCHECKED",
            ))

    def aggregate(statuses):
        return "FAIL" if "FAIL" in statuses else (
            "PASS" if statuses and all(status == "PASS" for status in statuses) else "UNCHECKED"
        )

    strata = [
        {"scene": scene, "intent": intent, "case_count": len(statuses), "status": aggregate(statuses)}
        for (scene, intent), statuses in sorted(groups.items())
    ]
    counts = {scene: len(gold_test_sources[scene]) for scene in EVENT_TAXONOMY}
    pilot_ready = min(counts.values()) >= 8 and len(gold_test_event_keys) >= 150
    pilot_ready &= all(
        {"HUMAN_PRO", "INSTA360_STUDIO", "DJI", "VIDOVO"} <= {run.method for run in case.runs}
        for case in document.cases if case.split == "TEST" and case.gold_ready
    )
    strata_status = aggregate([item["status"] for item in strata])
    report = {
        "schema": "org.ovolab.vidovo.editorial-benchmark-report/1",
        "dataset_version": document.dataset_version,
        "status": strata_status if pilot_ready or strata_status == "FAIL" else "UNCHECKED",
        "pilot": {"status": "PASS" if pilot_ready else "UNCHECKED", "target_sources": 56,
                  "target_events": 150, "gold_test_sources_by_scene": counts,
                  "gold_test_event_count": len(gold_test_event_keys)},
        "cases": cases,
        "strata": strata,
    }

    if previous is not None:
        report["comparison"] = compare_editorial_reports(report, previous)
    return report


def compare_editorial_reports(current: dict, previous: dict) -> list[dict]:
    if previous.get("schema") != current["schema"]:
        raise ValueError("previous report must be an editorial benchmark report")
    if previous["dataset_version"] != current["dataset_version"]:
        raise ValueError("version comparison requires the same frozen dataset version")
    previous_cases = {case["case_id"]: case for case in previous["cases"]}
    comparisons = []
    for case in current["cases"]:
        prior = previous_cases.get(case["case_id"])
        if prior is None or prior["conditions_sha256"] != case["conditions_sha256"]:
            comparisons.append({"case_id": case["case_id"], "status": "UNCHECKED",
                                "reason": "missing or changed frozen conditions"})
            continue
        previous_runs = {run["method"]: run for run in prior["runs"]}
        for run in case["runs"]:
            old = previous_runs.get(run["method"])
            if old is None:
                continue
            deltas = {}
            for metric, new_gate in run["gates"].items():
                old_gate = old["gates"][metric]
                checked = {"PASS", "FAIL"}
                deltas[metric] = (
                    new_gate["value"] - old_gate["value"]
                    if new_gate["status"] in checked and old_gate["status"] in checked else None
                )
            comparisons.append({
                "case_id": case["case_id"], "method": run["method"],
                "previous_version": old["version"], "current_version": run["version"],
                "status": "CHECKED" if any(value is not None for value in deltas.values()) else "UNCHECKED",
                "metric_deltas": deltas,
            })
    return comparisons


def method_run_from_job(job: JobManifest, version: str) -> MethodRun:
    if job.mode != "edit" or job.status not in ("DELIVERED", "PARTIAL"):
        raise ValueError("benchmark export requires a terminal edit job")
    pools = [item for item in job.artifacts if item.kind == "candidate_pool" and item.uri]
    if len(pools) != 1:
        raise ValueError("benchmark export requires exactly one source candidate pool")
    project = UEPProject.open(Path(job.stage_refs["project_path"]))
    payload = project.read_extension(NAMESPACE, "shot_plans")
    pool = json.loads(Path(pools[0].uri).read_text(encoding="utf-8"))
    predictions = {}
    for candidate in pool["candidates"]:
        local_id = candidate["candidate_id"]
        predictions[local_id] = Prediction(
            candidate_id=local_id, range_ns=candidate["source_range_ns"],
            event_type=candidate["event"]["type"] if candidate.get("editorial") else None,
        )

    planned = {item["plan"]["shot_id"]: item["plan"] for item in payload["candidates"]}
    rendered = set(payload["rendered_shot_ids"])
    rendered_bindings = [binding for binding in project.shots() if binding.shot_id in rendered]
    selected = []
    shots = []
    for binding in rendered_bindings:
        plan = planned[binding.shot_id]
        prediction = predictions[plan["local_candidate_id"]]
        selected.append(Prediction(
            candidate_id=prediction.candidate_id,
            event_type=prediction.event_type, range_ns=binding.source_range_ns,
        ))
        sampling_qa = plan.get("sampling_qa") or {}
        motion_qa = plan.get("motion_qa") or {}
        comp_qa = plan.get("composition_qa") or {}
        completeness_qa = plan.get("completeness_qa") or {}
        objective = {
            "min_sampling_ratio": sampling_qa.get("min_sampling_ratio"),
            "local_min_sampling_ratio": sampling_qa.get("local_min_sampling_ratio"),
            "upsampling_required": sampling_qa.get("upsampling_required"),
            "max_angular_speed_rad_s": motion_qa.get("max_angular_speed_rad_s"),
            "max_angular_acceleration_rad_s2": motion_qa.get("max_angular_acceleration_rad_s2"),
            "max_angular_jerk_rad_s3": motion_qa.get("max_angular_jerk_rad_s3"),
            "overshoot_count": motion_qa.get("overshoot_count"),
            "reversal_count": motion_qa.get("reversal_count"),
            "anchor_error": comp_qa.get("anchor_error"),
            "subject_occupancy": comp_qa.get("subject_occupancy"),
            "horizon_error_deg": comp_qa.get("horizon_error_deg"),
            "spherical_safety_score": comp_qa.get("spherical_safety_score"),
            "track_spherical_completeness": completeness_qa.get("min_subject_completeness"),
            "viewpoint": (plan.get("editorial") or {}).get("viewpoint"),
            "scale": (plan.get("editorial") or {}).get("scale"),
        }
        shots.append(
            ShotObservation(
                shot_id=binding.shot_id,
                motion=plan["camera_action"],
                objective_metrics={k: v for k, v in objective.items() if v is not None},
            )
        )
    reel = next((item.uri for item in job.artifacts if item.artifact_id == "highlight_reel"), None)
    delivery_path = Path(job.stage_refs["project_path"]).parent / "delivery.json"
    objective_summary: dict[str, Any] = {}
    selected_ids = [item.candidate_id for item in selected]
    if selected_ids:
        objective_summary["duplicate_event_rate"] = round(
            (len(selected_ids) - len(set(selected_ids))) / len(selected_ids), 4
        )
    if delivery_path.is_file():
        delivery = json.loads(delivery_path.read_text(encoding="utf-8"))
        av_delta = delivery.get("av_duration_delta_ns")
        if av_delta is not None:
            objective_summary["measured_av_duration_delta_ns"] = av_delta
            objective_summary["delivery_receipt_ref"] = str(delivery_path)
    return MethodRun(
        method="VIDOVO", version=version, artifact_ref=reel or str(project.path),
        candidates=list(predictions.values()), selected=selected, shots=shots,
        objective_summary=objective_summary,
    )


def render_benchmark_markdown_report(report: dict) -> str:
    """Render a Section 11 standardized human-readable Markdown review report from benchmark JSON."""
    lines = [
        "# VIDOVO 全景剪辑质量评测报告",
        "",
        f"- **数据集版本**：`{report['dataset_version']}`",
        f"- **综合结论**：`{report['status']}`",
        f"- **Pilot 完整度**：`{report['pilot']['status']}`"
        f"（金标素材 {sum(report['pilot']['gold_test_sources_by_scene'].values())}/{report['pilot']['target_sources']}，"
        f"标注事件 {report['pilot']['gold_test_event_count']}/{report['pilot']['target_events']}）",
        "",
        "## 1. 分层门禁总览（按场景与用户意图）",
        "",
        "| 场景 | 用户意图 | 用例数 | 结论 |",
        "| --- | --- | ---: | --- |",
    ]
    for item in report.get("strata", []):
        lines.append(f"| {item['scene']} | {item['intent']} | {item['case_count']} | `{item['status']}` |")

    lines.extend(["", "## 2. 逐用例详细评价", ""])
    for case in report.get("cases", []):
        lines.extend([
            f"### 用例 `{case['case_id']}`（{case['scene']} / {case['aspect_ratio']}）",
            "",
            f"- 拍摄会话：`{case['session_id']}` · 划分：`{case['split']}` · 来源等级：`{case['source_kind']}` · 金标就绪：`{case['gold_ready']}`",
            f"- 用户需求：{case['intent']}",
            f"- 冻结条件指纹：`{case['conditions_sha256'][:16]}`",
            "",
            "| 方法 | 版本 | 召回率 | 入选精度 | Follow可见率 | 镜头MOS(最低角色) | 成片MOS(最低角色) | 成片分/等级 | 结论 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for run in case.get("runs", []):
            g = run["gates"]
            fmt = lambda v: "N/A" if v is None else f"{v:.3f}" if isinstance(v, float) else str(v)
            film_str = f"{run['film_score']:.1f} ({run['film_grade']})" if run["film_score"] is not None else "N/A"
            lines.append(
                f"| {run['method']} | `{run['version']}` | {fmt(g['candidate_recall']['value'])} "
                f"| {fmt(g['selected_precision']['value'])} | {fmt(g['follow_peak_visibility']['value'])} "
                f"| {fmt(g['shot_mos']['value'])} | {fmt(g['film_mos']['value'])} "
                f"| {film_str} | `{run['status']}` |"
            )
            if run.get("hard_failures"):
                lines.append(f"  - 一票否决触发：`{', '.join(run['hard_failures'])}`")
            if run.get("defects"):
                lines.extend([
                    "",
                    "| 缺陷 ID | 分类 | 严重度 | 问题描述 | 修复建议 |",
                    "| --- | --- | --- | --- | --- |",
                ])
                for defect in run["defects"]:
                    lines.append(
                        f"| `{defect['defect_id']}` | {defect['root_cause']} | `{defect['severity']}` "
                        f"| {defect['description']} | {defect['recommendation']} |"
                    )
        lines.append("")

    if report.get("comparison"):
        lines.extend([
            "## 3. 版本对比",
            "",
            "| 用例 | 方法 | 上一版本 | 当前版本 | 状态 | 指标变化 |",
            "| --- | --- | --- | --- | --- | --- |",
        ])
        for comp in report["comparison"]:
            deltas = comp.get("metric_deltas") or {}
            delta_str = ", ".join(f"{k}:{v:+.3f}" for k, v in deltas.items() if v is not None) or "UNCHECKED"
            lines.append(
                f"| `{comp['case_id']}` | {comp.get('method', '-')} | `{comp.get('previous_version', '-')}` "
                f"| `{comp.get('current_version', '-')}` | `{comp['status']}` | {delta_str} |"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def build_pilot_benchmark_scaffold(dataset_version: str = "pilot-v1-scaffold") -> dict[str, Any]:
    """Build the 56-case Pilot Benchmark scaffold (7 scenes x 8 cases) and shot rubric slots."""
    scene_intents = {
        "sports": ["剪一段滑雪/运动集锦", "找出所有精彩跳跃与过弯"],
        "family": ["制作家庭回忆短片", "保留亲子互动与笑容反应"],
        "travel": ["制作旅行记录", "突出景观揭示与环境尺度"],
        "pets": ["剪出宠物最搞笑和可爱的瞬间", "保留宠物奔跑与互动"],
        "social": ["制作社交短视频", "保留群体欢呼与人物互动反应"],
        "performance": ["剪出演唱/赛事高潮与观众反应", "找出所有舞台高光"],
        "pov": ["做一段第一视角冒险体验视频", "保持路线连贯与环境变化"],
    }
    cases = []
    challenge_idx = 0
    for scene in EVENT_TAXONOMY:
        intents = scene_intents[scene]
        for slot in range(1, 9):
            case_challenges = [
                TECHNICAL_CHALLENGES[challenge_idx % len(TECHNICAL_CHALLENGES)],
                TECHNICAL_CHALLENGES[(challenge_idx + 1) % len(TECHNICAL_CHALLENGES)],
            ]
            challenge_idx += 2
            cases.append(
                {
                    "case_id": f"pilot-{scene}-{slot:02d}",
                    "session_id": f"TODO-session-{scene}-{slot:02d}",
                    "split": "TEST",
                    "scene": scene,
                    "intent": intents[(slot - 1) % len(intents)],
                    "source_kind": "REAL_WORLD_UNANNOTATED",
                    "source_sha256": f"{slot:064x}",
                    "source_duration_ns": 180_000_000_000,
                    "source_has_audio": True,
                    "target_duration_ns": 30_000_000_000,
                    "aspect_ratio": "9:16" if slot % 4 == 0 else "16:9",
                    "challenges": case_challenges,
                    "reference_reviewers": [],
                    "adjudication_ref": None,
                    "source_authorization_ref": None,
                    "events": [],
                    "required_event_ids": [],
                    "runs": [],
                }
            )
    shot_library_targets = {
        scene: {
            "excellent_target": 5,
            "pass_target": 5,
            "mediocre_target": 5,
            "fail_target": 5,
            "collected_count": 0,
        }
        for scene in EVENT_TAXONOMY
    }
    return {
        "schema": "org.ovolab.vidovo.editorial-benchmark/1",
        "dataset_version": dataset_version,
        "cases": cases,
        "shot_library_plan": shot_library_targets,
        "baselines_required": ["HUMAN_PRO", "INSTA360_STUDIO", "DJI", "VIDOVO"],
    }


def import_gold_review_package(package_dir: Path) -> dict[str, Any]:
    """Bridge a Vidovo gold-review package directory into editorial-benchmark HumanReview records."""
    package_dir = Path(package_dir)
    manifest_path = package_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"gold review manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    adjudication_path = package_dir / "adjudication.json"
    adjudication = (
        json.loads(adjudication_path.read_text(encoding="utf-8"))
        if adjudication_path.is_file() else {}
    )
    reviewer_files = sorted(package_dir.glob("reviewer-*.json"))
    human_reviews = []
    reviewers_found = []
    for rf in reviewer_files:
        doc = json.loads(rf.read_text(encoding="utf-8"))
        reviewer_id = doc.get("reviewer") or rf.stem
        if doc.get("reviewer_kind") == "HUMAN" and doc.get("reviewed_at"):
            reviewers_found.append(reviewer_id)
            shot_ratings = {}
            for item in doc.get("shots", []):
                mos = item.get("mos")
                if isinstance(mos, int) and 1 <= mos <= 5:
                    shot_ratings[item["shot_id"]] = {
                        "mos": mos,
                        "dimensions": item.get("dimensions") or [mos] * 7,
                    }
            if shot_ratings:
                mean_mos = max(1, min(5, round(mean(v["mos"] for v in shot_ratings.values()))))
                human_reviews.append(
                    {
                        "reviewer_id": reviewer_id,
                        "role": doc.get("role") if doc.get("role") in ("EXPERT", "TARGET_USER", "INDEPENDENT") else "INDEPENDENT",
                        "blind": True,
                        "evidence_ref": str(rf),
                        "shot_ratings": shot_ratings,
                        "film_mos": doc.get("film_mos") or mean_mos,
                        "film_dimensions": doc.get("film_dimensions") or [mean_mos] * 6,
                        "hard_failures": doc.get("hard_failures") or [],
                    }
                )
    return {
        "schema": "org.ovolab.vidovo.gold-review-bridge/1",
        "package_dir": str(package_dir),
        "shot_count": len(manifest.get("shots", [])),
        "human_reviewers": reviewers_found,
        "adjudication_status": adjudication.get("status", "UNREVIEWED"),
        "ready_for_benchmark": (
            len(reviewers_found) >= 2 and adjudication.get("status") == "RESOLVED"
        ),
        "reviews": human_reviews,
    }
