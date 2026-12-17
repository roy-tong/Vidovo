---
name: vidovo-editing-skills
description: Structured professional spatial cinematography and film-editing knowledge system (31 skills across 8 categories, 5 constraint tiers, explicit creative exceptions, and A/B ablation controls).
---

# Vidovo Editing Skills System (`v1.22`)

Instead of dumping tutorial transcripts into unstructured RAG, Vidovo organizes professional cinematography and film-editing judgment into **31 structured `EditingSkill` contracts** (`schema: vidovo.editing-skill/1`) across **8 categories**:

1. `cinematography/` — `panoramic-reframing`, `composition`, `subject-tracking`, `camera-motion`, `shot-scale`
2. `selection/` — `event-selection`, `action-selection`, `b-roll-selection`, `material-recovery`
3. `storytelling/` — `three-act`, `emotional-arc`, `montage`, `thematic-edit`
4. `sequencing/` — `action-reaction`, `continuity`, `motion-match`, `contrast-cut`
5. `rhythm/` — `visual-rhythm`, `beat-alignment`, `tension-and-release`
6. `sound/` — `ambience`, `dialogue`, `sound-design`
7. `genres/` — `sports`, `travel`, `family-memory`, `documentary`, `cinematic-montage`
8. `review/` — `shot-review`, `sequence-review`, `final-film-review`

## Five-Tier Constraint Hierarchy

| Tier | Precedence | Behavior |
| --- | --- | --- |
| `HARD_CONSTRAINT` | 5 | Absolute physical & engineering invariants; never ablated or overridden |
| `DEFAULT_RULE` | 4 | Enforced by default; relaxed only when explicit `exception_triggers` match |
| `PERSONAL_PREFERENCE` | 3 | User-specific taste learned from feedback & local revisions |
| `CREATIVE_STRATEGY` | 2 | Expressive directorial techniques invoked when context fits |
| `SOFT_PREFERENCE` | 1 | Default craft heuristics |

## Runtime Usage

```python
from agent360.editing_skills import EditingSkillRegistry

registry = EditingSkillRegistry.load_default()
decision = registry.evaluate_rule_applicability(
    "sequencing/continuity",
    active_context_tags=["stylized_contrast"],
)
```
