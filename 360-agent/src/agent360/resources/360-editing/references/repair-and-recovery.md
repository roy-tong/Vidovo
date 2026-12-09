# Repair and Recovery

## Use case

A render finished with failed shots, or a job stayed `RUNNING` because its owning process exited.

## Repair

- `repair_shots(job_id)` reads the project checkpoint and repairs every shot with `render_status=FAILED`.
- `repair_shots(job_id, [shot_id, ...])` forces a targeted repair and requires selected shot IDs.
- A repair creates a new project version. Unchanged shots with valid render hashes are reused.
- If repair is incomplete, the previous delivery and active project remain available.
- Do not use repair to change editorial selection. Use candidate review or shot-plan review for that.

## Recovery

- `check_job_recovery(job_id)` is read-only. It reports owner liveness, source/project availability, failed shots and the recommended action.
- `recover_job(job_id, action)` accepts `auto`, `resume`, `repair`, `blocked` or `wait`.
- `resume` requeues the whole job from source. `repair` only marks a saved project repair-ready.
- `blocked` is explicit. `wait` leaves the interrupted job untouched.
- Recovery never claims render quality, editorial acceptance or user acceptance.

## Negative rules

- Do not call recovery on a live `RUNNING` job.
- Do not repair a discovery job or a job without a saved project.
- Do not hide a missing source or unreadable checkpoint.
- Do not treat a recovered delivery as reviewed or accepted.
