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

## Pure-Rust Runtime Usage (`vidovo mcp` / `ovo vidovo`)

```bash
# Retrieve situational editing & cinematography strategies via whitened bilingual neural index:
ovo experience search "全景镜头跨越反本初子午线接缝闪烁且主体移动快" --product vidovo --limit 6

# Execute deterministic cut planning, hardware VideoToolbox MP4 rendering, and NLE readback:
vidovo plan-cut --input segments.json
vidovo render-mp4 --input src360.mp4 --out reel_1080p.mp4 --keyframes trajectory.json --width 1920 --height 1080
vidovo export-nle --input timeline.json --format fcpxml --out timeline.fcpxml
vidovo verify-nle --input timeline.fcpxml --reject bad_seg_01
```


## AI-Native Strategy & Execution Loop (v4 Rust Core)

For multi-step editing workflows connected to `vidovo mcp` / `ovo mcp`, use the Host-AI decision loop: `ovo_session_open` (with host-generated `expanded_queries` & `exclusions`) → `ovo_experience_catalog` when needed → `ovo_session_check` / `ovo_session_commit` (with `strategy_ids` & `depends_on` on action nodes) → `ovo_session_observe` on constraint or footage updates.
