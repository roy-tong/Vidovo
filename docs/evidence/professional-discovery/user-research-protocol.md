# Vidovo professional Discovery user-research protocol

Status: **FROZEN_FOR_EXTERNAL_EXECUTION / BLOCKED**  
Scope: formative professional-workflow research only  
Current execution: participant_count **0**; all tasks **NOT_RUN**; no raw participant records exist.

This generic protocol contains no participant identities, contact details, private media paths, or secrets. Agent sessions, self-testing, developer demonstrations, synthetic fixtures, and test providers are not participants and cannot produce USER-001 evidence.

## 1. Objective and limits

Observe professional or technical panoramic creators using their own authorized footage. Compare their existing manual workflow with Vidovo-assisted work to find reproducible blockers, candidate-quality problems, and repair opportunities. Record effectiveness, efficiency, satisfaction, trust, and cognitive load in the actual context of use.

Five participants can support formative issue discovery only. Do not infer product-market fit, willingness to pay, conversion, broad retention, statistical representativeness, or commercial viability. If a core task fails, repair it and repeat a comparable real task before expanding the study.

## 2. Recruitment and context

Recruit five actual creators who already process panoramic footage and deliver reframed MP4s. Each must bring owned or explicitly authorized real footage and be able to describe the existing manual workflow. Exclude demo-only observers, synthetic-only submissions, unlicensed/sensitive footage, and anyone unable to perform the frozen tasks in the target environment.

Record only necessary context: anonymous role/experience category, original tools and NLE version, camera/projection/resolution/frame rate/duration, source SHA-256, target event, hardware/OS, Vidovo version, network, and any real provider/model and authorization scope. Do not record names, email, phone, precise address, employer, tokens, or unrelated personal paths in research records.

## 3. Consent and privacy

Before any recording, obtain separate consent for research records, optional screen/audio capture, local footage processing, any cloud frame/audio transfer, and any later reuse. Cloud processing is opt-in and revocable; original footage remains local by default. Consent for this study does not authorize DATA-001 reuse or training.

Participants may skip questions, stop, withdraw future processing, and request deletion under the consent terms. Define retention, deletion dates, backup deletion, access controls, and encryption before execution. Keep consent/contact correspondence separate from anonymous task data. A source hash can still be linkable and does not authorize publishing media.

## 4. Preconditions

Before recruitment sessions:

- Confirm applicable Gold, VLM/cost, blind-review, performance, host, installation, privacy, and license prerequisites with real evidence; unavailable optional host work remains NOT_RUN/BLOCKED.
- Freeze the build, dependencies, provider/model, hardware, footage, task instructions, delivery specifications, timing, and measures. Record deviations.
- Verify local metric functions with `.venv312/bin/python -m pytest 360-agent/tests/test_discovery_metrics.py`; this is calculation regression, not user evidence.
- Confirm no original media or cloud frame/audio transfer occurs without specific authorization.

## 5. Frozen conditions and tasks

Each participant first performs an equivalent manual baseline on the same or directly comparable authorized footage, target, and acceptance criteria. Then perform these Vidovo tasks in order without facilitator substitution or hidden retries:

1. **Find subject/event (`find-subject-event`)**: locate the predeclared subject/event and select a usable target shot. Record actual time, candidates shown/selected, first-recommendation acceptance, duplicates/waste, viewpoint problems, and whether the participant returned to the source.
2. **Compare and modify one Shot Plan (`compare-modify-shot-plan`)**: compare candidates and reasons; modify only the chosen plan. Success requires an inspectable instruction-matching change, no unrelated plan changes, and no rendering of every unselected candidate. Record time, operations, modified IDs, trust in reasons, and result verification.
3. **Deliver and optionally read back/reframe (`deliver-mp4-and-restricted-readback-reframe`)**: deliver and verify a playable MP4 to the agreed specification. Only with an authorized real NLE may the participant perform the restricted readback/reframe subtask; file-level XML/OTIO never counts as host success. Record delivery and host time separately, resources/model cost, errors, and interventions.

Use equivalent baseline tasks and do not replace difficult targets after seeing results. Technical waits, rendering, crashes, recovery, and facilitator rescue remain in reported time; pre-agreed long breaks may be listed separately. Preserve negative results.

## 6. Immutable attempt records

Create a record only after an actual attempt. During authorized execution, store anonymous attempt JSON under `artifacts/discovery/user-001/raw/{anonymous-user-id}/{task-id}/attempt-{attempt_number:03d}`. Within a participant, `(task_id, attempt_number)` is the unique key and must match directory, filename, and object fields. Never overwrite an attempt.

For each attempted frozen task, `attempt-001.json` is the only designated first attempt and has `is_designated_first_attempt=true`. Retries start at 002, are retained separately, and never rewrite first-attempt metrics. NOT_RUN tasks have no attempt file and no zero-duration success placeholder.

Each record includes task status/completion, actual baseline and assisted seconds, candidate/selected counts, modified shot IDs, return-to-source, trust/cognitive-load/satisfaction scores with reasons, context, operations, resources, interventions, output evidence, and relative evidence paths/hashes. `first_task_completed` is required only on the designated first attempt and equals that attempt's completion.

Every blocking issue must name one frozen category: missed detection, duplicate/waste, viewpoint quality, untrustworthy recommendation reason, review operation, performance, engineering interoperability, or installation/license. Link the raw attempt, reproduction source SHA-256, steps, expected/actual results, severity, evidence, reproducibility, and status.

## 7. Frozen analysis

- **First-task completion**: designated first attempts completed / designated first attempts actually made; report per person and overall. Retries are separate.
- **Target-finding time**: baseline and assisted seconds separately; candidate count is not a substitute.
- **First-recommendation acceptance**: accepted first recommendations / tasks with an actual first recommendation.
- **Modification rate**: tasks with nonempty modified shot IDs / tasks that produced a modifiable plan.
- **Returned-to-source rate**: designated first attempts returning to source / designated first attempts actually made.
- **Candidate retention**: selected / shown candidates only when shown candidates > 0; otherwise NOT_APPLICABLE.
- **Time saved**: `baseline_manual_seconds - assisted_seconds`; ratio divides by positive baseline seconds. Report per task/person and overall totals, including negative savings, using `agent360.discovery_metrics.evaluate_discovery_efficiency` where applicable.
- **Satisfaction**: preserve 1–5 trust, cognitive-load, and satisfaction distributions and reasons; do not report only averages.

Participants verify outcomes. Facilitators preserve actual outputs and clarify observations without leading participants to change initial scores. Report sample sizes, denominators, missing/excluded data, incomparable conditions, failures, and host limitations. Do not change thresholds or metric definitions after seeing results.

## 8. Current receipt and next step

USER-001/DISC-003 are BLOCKED with zero participants and zero raw records. USER-002 is BLOCKED/NOT_MADE, DATA-001 is NOT_RELEASED, and no commercial conclusion is available. Recruit and obtain consent only after the applicable prerequisites are satisfied, then execute this protocol without relabeling local tests as human evidence.
