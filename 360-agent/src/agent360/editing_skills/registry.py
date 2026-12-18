"""KNO-01 & KNO-02 (v1.22): Structured Editing Skills System, 5-Tier Constraint Hierarchy & Ablation Engine.

Organizes professional cinematography and film-editing craft across 8 categories (31 skills),
replacing naive transcript RAG with structured decision skills containing explicit ``exceptions``
and a 5-tier constraint hierarchy:
1. ``HARD_CONSTRAINT`` — never violated (corrupt frames, wrong projection, illegal timestamps, optical-center physics).
2. ``DEFAULT_RULE`` — active by default (e.g. avoid accidental 180-axis crossing or edge human distortion),
   overridable ONLY when an explicit creative exception trigger matches.
3. ``SOFT_PREFERENCE`` — default craft heuristics (ease-in-out reveals, short-long alternation).
4. ``CREATIVE_STRATEGY`` — expressive techniques (tiny planet, intentional jump-cut, silence-before-drop).
5. ``PERSONAL_PREFERENCE`` — user-learned taste (raw ambient sound, minimal transitions, contemplative pace).

Also supports per-skill / per-category ablation toggles (Section 15) so every skill can be proven
via controlled A/B experiments or retired as foundation models evolve.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

EditingSkillCategory = Literal[
    "cinematography",
    "selection",
    "storytelling",
    "sequencing",
    "rhythm",
    "sound",
    "genres",
    "review",
]

ALL_EDITING_SKILL_CATEGORIES: tuple[EditingSkillCategory, ...] = (
    "cinematography",
    "selection",
    "storytelling",
    "sequencing",
    "rhythm",
    "sound",
    "genres",
    "review",
)

ConstraintTier = Literal[
    "HARD_CONSTRAINT",
    "DEFAULT_RULE",
    "SOFT_PREFERENCE",
    "CREATIVE_STRATEGY",
    "PERSONAL_PREFERENCE",
]

CONSTRAINT_TIER_PRECEDENCE: dict[ConstraintTier, int] = {
    "HARD_CONSTRAINT": 5,
    "DEFAULT_RULE": 4,
    "PERSONAL_PREFERENCE": 3,
    "CREATIVE_STRATEGY": 2,
    "SOFT_PREFERENCE": 1,
}


class EditingSkill(BaseModel):
    """Section 9: Complete 10-field professional Editing Skill contract + 5-tier constraint level."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["vidovo.editing-skill/1"] = Field(
        default="vidovo.editing-skill/1", alias="schema"
    )
    skill_id: str
    name: str
    category: EditingSkillCategory
    constraint_tier: ConstraintTier
    purpose: str
    applicable_context: list[str] = Field(min_length=1)
    preconditions: list[str] = Field(min_length=1)
    decision_guidance: list[str] = Field(min_length=1)
    tools: list[str] = Field(min_length=1)
    positive_examples: list[str] = Field(min_length=1)
    negative_examples: list[str] = Field(min_length=1)
    exceptions: list[str] = Field(min_length=1)
    exception_triggers: list[str] = Field(default_factory=list)
    evaluation: list[str] = Field(min_length=1)
    evidence: list[str] = Field(min_length=1)


class SkillApplicabilityDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: str
    constraint_tier: ConstraintTier
    enforced: bool
    ablated: bool = False
    overridden_by_exception: bool = False
    matched_exception_triggers: list[str] = Field(default_factory=list)
    rationale: str


class EditingSkillRegistry:
    """Queryable Editing Skills catalog with exception resolution and A/B ablation support."""

    def __init__(
        self,
        skills: Sequence[EditingSkill],
        *,
        disabled_skill_ids: Iterable[str] = (),
        disabled_categories: Iterable[EditingSkillCategory] = (),
    ) -> None:
        self._all_skills: dict[str, EditingSkill] = {s.skill_id: s for s in skills}
        self._disabled_ids: set[str] = set(disabled_skill_ids)
        self._disabled_cats: set[str] = set(disabled_categories)

    @classmethod
    def load_default(
        cls,
        *,
        disabled_skill_ids: Iterable[str] = (),
        disabled_categories: Iterable[EditingSkillCategory] = (),
    ) -> "EditingSkillRegistry":
        catalog_path = (
            Path(__file__).resolve().parents[1]
            / "resources"
            / "editing-skills"
            / "catalog.json"
        )
        raw = json.loads(catalog_path.read_text(encoding="utf-8"))
        skills = [EditingSkill.model_validate(item) for item in raw["skills"]]
        return cls(
            skills,
            disabled_skill_ids=disabled_skill_ids,
            disabled_categories=disabled_categories,
        )

    def with_ablation(
        self,
        *,
        disabled_skill_ids: Iterable[str] = (),
        disabled_categories: Iterable[EditingSkillCategory] = (),
    ) -> "EditingSkillRegistry":
        """Create an ablated copy of the registry for controlled A/B skill-value experiments.

        Note: ``HARD_CONSTRAINT`` skills cannot be ablated out of safety checks.
        """
        safe_disabled = {
            sid
            for sid in disabled_skill_ids
            if sid not in self._all_skills or self._all_skills[sid].constraint_tier != "HARD_CONSTRAINT"
        }
        return EditingSkillRegistry(
            list(self._all_skills.values()),
            disabled_skill_ids=self._disabled_ids | safe_disabled,
            disabled_categories=self._disabled_cats | set(disabled_categories),
        )

    def is_ablated(self, skill: EditingSkill) -> bool:
        if skill.constraint_tier == "HARD_CONSTRAINT":
            return False
        return (skill.skill_id in self._disabled_ids) or (skill.category in self._disabled_cats)

    @property
    def all_skills(self) -> list[EditingSkill]:
        return list(self._all_skills.values())

    @property
    def active_skills(self) -> list[EditingSkill]:
        return [s for s in self._all_skills.values() if not self.is_ablated(s)]

    def get(self, skill_id: str) -> EditingSkill:
        if skill_id not in self._all_skills:
            raise KeyError(f"Unknown editing skill_id: {skill_id}")
        return self._all_skills[skill_id]

    def decision_policy(self, skill_id: str) -> dict[str, Any]:
        skill = self.get(skill_id)
        status = "DEFAULT_ENABLED" if skill.constraint_tier == "HARD_CONSTRAINT" else "EXPERIMENTAL"
        if self.is_ablated(skill):
            status = "DISABLED_FOR_ABLATION"
        return {
            "skill_id": skill.skill_id,
            "applicability": list(skill.applicable_context),
            "trigger": list(skill.preconditions),
            "constraints": list(skill.decision_guidance),
            "exceptions": list(skill.exceptions),
            "expected_benefit": skill.purpose,
            "evidence": list(skill.evidence),
            "evaluation": list(skill.evaluation),
            "status": status,
            "evidence_boundary": "Catalog evidence supports applicability; controlled quality gain requires ablation results.",
        }

    def query_skills(
        self,
        *,
        category: Optional[EditingSkillCategory] = None,
        context_tags: Sequence[str] = (),
        constraint_tier: Optional[ConstraintTier] = None,
        include_ablated: bool = False,
    ) -> list[EditingSkill]:
        pool = self.all_skills if include_ablated else self.active_skills
        results: list[EditingSkill] = []
        tag_set = {t.lower() for t in context_tags}
        for s in pool:
            if category is not None and s.category != category:
                continue
            if constraint_tier is not None and s.constraint_tier != constraint_tier:
                continue
            if tag_set:
                ctx_tokens = {c.lower() for c in s.applicable_context}
                if "all" not in ctx_tokens and not (
                    tag_set & ctx_tokens
                    or any(t in c for t in tag_set for c in ctx_tokens)
                ):
                    continue
            results.append(s)
        results.sort(key=lambda x: (-CONSTRAINT_TIER_PRECEDENCE[x.constraint_tier], x.skill_id))
        return results

    def evaluate_rule_applicability(
        self,
        skill_id: str,
        *,
        active_context_tags: Sequence[str] = (),
        allow_creative_override: bool = True,
    ) -> SkillApplicabilityDecision:
        """KNO-02: Resolve whether a skill is enforced, ablated, or legitimately broken via its Exceptions."""
        skill = self.get(skill_id)
        if skill.constraint_tier == "HARD_CONSTRAINT":
            return SkillApplicabilityDecision(
                skill_id=skill.skill_id,
                constraint_tier=skill.constraint_tier,
                enforced=True,
                ablated=False,
                overridden_by_exception=False,
                rationale="HARD_CONSTRAINT is absolute and cannot be ablated or overridden by creative style.",
            )
        if self.is_ablated(skill):
            return SkillApplicabilityDecision(
                skill_id=skill.skill_id,
                constraint_tier=skill.constraint_tier,
                enforced=False,
                ablated=True,
                overridden_by_exception=False,
                rationale=f"Skill '{skill.skill_id}' disabled via ablation configuration.",
            )

        ctx_low = {t.lower() for t in active_context_tags}
        matched = [
            trig for trig in skill.exception_triggers if trig.lower() in ctx_low
        ]
        if allow_creative_override and matched:
            return SkillApplicabilityDecision(
                skill_id=skill.skill_id,
                constraint_tier=skill.constraint_tier,
                enforced=False,
                ablated=False,
                overridden_by_exception=True,
                matched_exception_triggers=matched,
                rationale=(
                    f"Rule '{skill.skill_id}' ({skill.constraint_tier}) intentionally relaxed by "
                    f"exception triggers {matched}: {skill.exceptions[0]}"
                ),
            )

        return SkillApplicabilityDecision(
            skill_id=skill.skill_id,
            constraint_tier=skill.constraint_tier,
            enforced=True,
            ablated=False,
            overridden_by_exception=False,
            rationale=f"Active {skill.constraint_tier} guidance applied.",
        )

    def build_director_skill_digest(
        self,
        *,
        scene_profile: str,
        structure_strategy: str,
        edit_style_mode: str = "continuity",
    ) -> dict[str, Any]:
        """Compile an actionable skill brief for the Creative Director Agent."""
        tags = [scene_profile, structure_strategy, edit_style_mode, "all"]
        matched = self.query_skills(context_tags=tags)
        enforced: list[str] = []
        relaxed: list[str] = []
        for sk in matched:
            dec = self.evaluate_rule_applicability(sk.skill_id, active_context_tags=tags)
            if dec.enforced:
                enforced.append(sk.skill_id)
            elif dec.overridden_by_exception:
                relaxed.append(sk.skill_id)
        return {
            "active_skill_count": len(enforced),
            "enforced_skill_ids": enforced,
            "exception_relaxed_skill_ids": relaxed,
            "categories_covered": sorted({s.category for s in matched}),
        }


#: Critic finding codes that a skill is responsible for enforcing (see
#: ``multi_level_critic._skill_enforced`` call sites). Codes not listed here are
#: template/emotion/provenance guards with no single owning skill.
CODE_SKILL_MAP: dict[str, str] = {
    "E01": "cinematography/composition",
    "E02": "cinematography/composition",
    "E03": "cinematography/camera-motion",
    "E04": "cinematography/camera-motion",
    "E05": "cinematography/camera-motion",
    "E06": "selection/action-selection",
    "E07": "rhythm/visual-rhythm",
    "E08": "rhythm/visual-rhythm",
    "E09": "rhythm/visual-rhythm",
    "E10": "rhythm/visual-rhythm",
    "E11": "rhythm/visual-rhythm",
}


def skill_utilization(reports: Sequence[Any]) -> dict[str, dict[str, Any]]:
    """Count which skills produced findings across finished critic reports (VID-179).

    A skill that never attributes a finding over many real reports is a
    retirement *candidate*; this only reports counts, it never retires anything.
    """
    registry = EditingSkillRegistry.load_default()
    counts = {skill.skill_id: {"attributed_findings": 0, "reports_with_finding": 0} for skill in registry.all_skills}
    for report in reports:
        codes = set(report.get("all_error_codes") or []) if isinstance(report, dict) else set(getattr(report, "all_error_codes", []) or [])
        seen_skills = set()
        for code in codes:
            skill_id = CODE_SKILL_MAP.get(str(code))
            if skill_id and skill_id in counts:
                counts[skill_id]["attributed_findings"] += 1
                seen_skills.add(skill_id)
        for skill_id in seen_skills:
            counts[skill_id]["reports_with_finding"] += 1
    return counts


def retirement_candidates(reports: Sequence[Any], *, min_reports: int = 5) -> dict[str, Any]:
    """Skills with zero attributed findings across at least ``min_reports`` reports.

    The result is a review list with evidence, never an automatic removal: a
    skill may be doing preventive work (shaping plans before the critic runs)
    that finding counts cannot see.
    """
    reports = list(reports)
    counts = skill_utilization(reports)
    enough = len(reports) >= min_reports
    candidates = sorted(
        skill_id for skill_id, row in counts.items()
        if row["attributed_findings"] == 0
    ) if enough else []
    return {
        "schema": "vidovo.skill-retirement-review/1",
        "report_count": len(reports),
        "min_reports": min_reports,
        "status": "review_ready" if enough else "insufficient_evidence",
        "candidates": candidates,
        "utilization": counts,
        "boundary": (
            "zero attributed findings is a reason to review a skill, not to remove it; selection or retirement is a "
            "named human decision recorded against the skill id"
        ),
    }
