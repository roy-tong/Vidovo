# Vidovo v1.7.0

Vidovo v1.7.0 is an engineering candidate. The Vidovo and UEP packages share version 1.7.0.

- A job left `RUNNING` by an exited process becomes `INTERRUPTED` on the next service start. `vidovo job <id> --recovery` is read-only; `--recover --action auto|resume|repair|blocked` resumes from source, marks a saved project repair-ready, or blocks.
- `vidovo learn-camera --save NAME` persists an explicitly learned camera preference. `camera-profiles` lists saved profiles, `camera-profile NAME` reads one, and `edit --camera-profile` accepts a saved name or a JSON path.
- Jobs and MCP expose `recovery_check` / `recover_job`; repair still requires a delivered or recovery-marked partial job.

Tests cover dead-owner interruption, live-runner isolation, repair-ready recovery, blocking, task-result guidance and camera-profile persistence. Real long footage, aesthetic Gold Sets and native NLE host acceptance remain separate external gates.
