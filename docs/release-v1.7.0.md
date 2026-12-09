# Vidovo v1.7.0

Vidovo v1.7.0 is an engineering candidate, not a commercial release. Vidovo and UEP share version 1.7.0.

## What changed

### Interrupted-job recovery

```bash
vidovo job JOB_ID --recovery
vidovo job JOB_ID --recover --action auto|resume|repair|blocked|wait
```

- A `RUNNING` job whose owning process exited becomes `INTERRUPTED` on the next service start.
- `--recovery` is read-only: owner liveness, source/project availability, failed shots and recommended action.
- `resume` requeues the job from source; `repair` marks a saved project repair-ready; `blocked` and `wait` are explicit.
- MCP exposes `check_job_recovery` and `recover_job`.
- Recovery never claims render quality, editorial acceptance or user acceptance.

### Persistent camera profiles

```bash
vidovo learn-camera JOB_A JOB_B --owner NAME --save my-profile
vidovo edit SOURCE --camera-profile my-profile
vidovo edit SOURCE --camera-profile ./profile.json
vidovo camera-profiles
vidovo camera-profile my-profile
vidovo camera-profile my-profile --delete
```

- Learning requires at least two delivered, reviewed Edit jobs.
- Only selected `HUMAN_VERIFIED` shot plans count; a mixed-action job contributes no vote.
- The result is a proposal: at least two votes and a strict lead are required, otherwise `camera_action=null`.
- A saved profile is a named, local, private preference record. It is not training data or an aesthetic verdict.
- The current task's explicit camera instruction takes priority.
- Profiles live under `VIDOVO_HOME` or `~/.vidovo`; the store is `0600` and the directory `0700` on POSIX.
- `camera-profile NAME --delete` removes the profile. There is no cloud copy and no automatic expiry.
- Governance: `docs/vidovo-camera-profile-governance.md`.

### Targeted shot repair (from v1.6.0)

```bash
vidovo repair-shots JOB_ID
vidovo repair-shots JOB_ID SHOT_ID [SHOT_ID ...]
```

- Without IDs, repairs every shot marked `FAILED` in the current render checkpoint.
- With IDs, force-repairs selected shot IDs into a new project version.
- Unchanged shots with verified render hashes are reused.
- An incomplete repair keeps the previous delivery and active project.
- Repair does not change editorial selection.

### Family task-result projection (from v1.6.0)

```bash
vidovo job JOB_ID --task-result
```

MCP: `get_job(job_id, task_result=True)`.

- Emits `ovo.task-result/1` with artifacts, blockers, next actions and a resume reference.
- `partial_result` means artifacts exist but business acceptance is not recorded; it does not mean the artifact set is incomplete.
- `user_decision_required` stays `false` unless the task itself is in `needs_decision`; Vidovo 1.7.0 does not emit that state.
- The projection is read-only. It does not turn delivery into adoption, editorial acceptance or commercial success.
- Contract: `docs/vidovo-task-result-contract.md`.

## Verification

| Environment | UEP | Vidovo | Result |
|---|---|---|---|
| Editable development workspace (Python 3.12.16) | 229 passed | 357 passed | PASS |
| Fresh non-editable wheel environment (Python 3.12.16) | 229 passed | 357 passed | PASS |

- Editable commands:
  - `.venv312/bin/python -m pytest uep/tests`
  - `.venv312/bin/python -m pytest 360-agent/tests`
- Local fresh-install results and wheel hashes from the uncommitted validation tree are recorded in `docs/evidence/v1.7.0-validation.json`. They are not the CI release-asset hashes.
  - `uep-1.7.0-py3-none-any.whl` SHA-256 `1b0fda1995baa99c0d98e7b31bed291bf14040fded9575911624273cfcd7ca15`
  - `vidovo-1.7.0-py3-none-any.whl` SHA-256 `d2d2de572c318ec57059e3175c82110d9c2e76e942d51893237846c9dc499e95`
- Tests cover synthetic renders, targeted repair, checkpoint recovery, real child-process kill -9 detection, live-runner isolation, repair-ready recovery, camera-profile lifecycle and precedence, CLI/MCP surfaces, and the task-result status matrix.
- External gates remain unchanged: real Gold Sets, real VLM A–E, 10-minute/1-hour footage, real NLE hosts, GPU comparison, distribution licensing and real-user validation are not satisfied by this release.

## Known issues

- Manual Shot Plan modifications can be clamped by the later target-duration budget; the result is not guaranteed to match the default intent-aware initial ordering.
- Process interruption is detected through the runner PID; a real child-process kill -9 is tested, but a kill -9 during an active render is not separately exercised end to end.
- `task-result` does not emit `needs_decision` or `completed`; those require a host-owned acceptance ledger.
- Camera profiles are local preference records, not DATA-001 authorization and not a training dataset.

See `docs/vidovo-v17-known-issues.md`, `docs/vidovo-task-result-contract.md` and `docs/vidovo-camera-profile-governance.md`.
