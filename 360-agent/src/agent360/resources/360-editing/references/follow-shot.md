# Follow Shot

## Use case
Tracked subject moves through a verified event and the user wants the subject to remain visible.

## Preconditions
- The target ObjectTrack belongs to the referenced Graph Revision.
- The subject has at least two usable observations; otherwise recommend Static or abstain.
- Source range, horizon reference and aspect ratio are known.

## Allowed tools (instructional scope, not security enforcement)
- plan_shots
- review_shot_plans
- render_selected_shots

The MCP client and server remain responsible for authorization, input validation, audit and user confirmation. This list does not establish a sandbox or cross-client permission guarantee.

Follow the [main Skill's privacy and NLE constraints](../SKILL.md#delivery-contract).

## Positive strategy
- Preserve movement direction and subject completeness.
- Recommend two or three alternatives with concise reasons.
- Render only the explicitly selected Shot Plan.

## Negative rules
- Do not invent a subject, event or tracking confidence.
- Do not switch Graph Revision silently.
- Do not render every candidate.
- Do not expose raw trajectory values as the primary user explanation.

## Validation
- Shot Plan references the original Graph Revision.
- Targeted modification increments only that Plan Revision.
- Deterministic QA passes before delivery.
