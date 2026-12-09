# Camera Profiles

## Use case

A named owner has at least two delivered, reviewed edit jobs and wants a reusable default camera action.

## Learning

- `learn_camera_preference(job_ids, owner)` requires at least two distinct delivered, reviewed edit jobs.
- Only selected `HUMAN_VERIFIED` shot plans count.
- A job contributes a vote only when all of its selected verified plans share one action.
- The result is a proposal. It returns `camera_action=null` without at least two votes and a strict lead.
- Saving is separate: use `learn-camera --save NAME` (or the host's equivalent explicit save).

## Storage and precedence

- Saved profiles live in `VIDOVO_HOME/camera-profiles.json` or `~/.vidovo/camera-profiles.json`.
- The store is local, private (`0600`) and never uploaded by this feature.
- A profile is a named preference record, not a quality verdict, identity or training sample.
- `edit --camera-profile NAME` or `edit --camera-profile path.json` applies the learned action.
- An explicit `camera_action` in the current request overrides the learned action.

## Removal and retention

- `camera-profile NAME --delete` removes the saved profile. There is no cloud copy.
- Profiles do not expire automatically; they remain until the owner deletes or replaces them.
- Do not treat a profile as authorization to train a model or to reuse a user's footage.
