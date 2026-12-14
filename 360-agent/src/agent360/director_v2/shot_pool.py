"""DIR-502, DIR-503, DIR-505: Unified Shot Pool, Cross-Engine Score Calibration & 12 Shot Roles."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional, Sequence

from agent360.v2.contracts import CandidateShotV2, EngineKind, ShotRoleV2
from agent360.v2.recipes import CropRecipe, ViewpointRecipe


@dataclass(frozen=True)
class EngineCalibrationCurve:
    """Affine calibration mapping raw engine score -> common acceptance-probability scale [0, 100]."""

    engine: EngineKind
    slope: float = 1.0
    intercept: float = 0.0
    version: str = "1.0-prior"
    calibration_status: Literal["EMPIRICAL", "PRIOR_UNVERIFIED"] = "PRIOR_UNVERIFIED"

    def calibrate(self, raw_score: float) -> float:
        return round(max(0.0, min(100.0, raw_score * self.slope + self.intercept)), 2)


class ScoreCalibrator:
    """DIR-503: Align Spatial and Planar scores onto one comparable acceptance scale."""

    def __init__(
        self,
        *,
        spatial_curve: Optional[EngineCalibrationCurve] = None,
        planar_curve: Optional[EngineCalibrationCurve] = None,
    ) -> None:
        self.curves: dict[EngineKind, EngineCalibrationCurve] = {
            "SPATIAL": spatial_curve or EngineCalibrationCurve(engine="SPATIAL", slope=1.0, intercept=0.0),
            "PLANAR": planar_curve or EngineCalibrationCurve(engine="PLANAR", slope=1.0, intercept=0.0),
        }

    def fit_from_gold_pairs(
        self,
        engine: EngineKind,
        pairs: Sequence[tuple[float, float]],
        *,
        version: str = "2.0-gold",
    ) -> EngineCalibrationCurve:
        """Fit least-squares affine calibration from (raw_score, human_acceptance_0_100) pairs."""
        if len(pairs) < 2:
            raise ValueError("at least 2 calibration pairs required")
        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]
        mean_x = sum(xs) / len(xs)
        mean_y = sum(ys) / len(ys)
        var_x = sum((x - mean_x) ** 2 for x in xs)
        slope = (
            sum((x - mean_x) * (y - mean_y) for x, y in pairs) / var_x
            if var_x > 1e-9
            else 1.0
        )
        intercept = mean_y - slope * mean_x
        curve = EngineCalibrationCurve(
            engine=engine,
            slope=round(slope, 4),
            intercept=round(intercept, 4),
            version=version,
            calibration_status="EMPIRICAL",
        )
        self.curves[engine] = curve
        return curve

    def calibrate_shot(self, shot: CandidateShotV2) -> CandidateShotV2:
        curve = self.curves[shot.engine]
        combined_raw = 0.55 * shot.event_value + 0.45 * shot.shot_quality
        calibrated = curve.calibrate(combined_raw)
        return shot.model_copy(
            update={
                "calibrated_score": calibrated,
                "score_calibration_version": curve.version,
            }
        )


def classify_shot_roles(shot: CandidateShotV2) -> list[ShotRoleV2]:
    """DIR-505: Assign any of the 12 narrative Shot Roles purely from semantics, never engine type."""
    roles: list[ShotRoleV2] = list(shot.shot_roles)
    cats = set(shot.categories)
    scale = shot.shot_scale.upper()

    if shot.event_value >= 84.0 and "PEAK" not in roles:
        roles.append("PEAK")
    if ("action" in cats or "achievement" in cats) and "ACTION" not in roles:
        roles.append("ACTION")
    if ("emotion" in cats or "interaction" in cats) and "REACTION" not in roles:
        roles.append("REACTION")
    if ("dialogue" in cats or "knowledge" in cats) and "CONTEXT" not in roles:
        roles.append("CONTEXT")
    if ("visual" in cats or "spatial" in cats) and scale in ("WS", "EWS", "MLS"):
        if "ESTABLISHING" not in roles:
            roles.append("ESTABLISHING")
        if "CLOSURE" not in roles:
            roles.append("CLOSURE")
    if scale in ("CU", "ECU") and "DETAIL" not in roles:
        roles.append("DETAIL")
    if "discovery" in cats or "narrative" in cats:
        if "TRANSITION" not in roles:
            roles.append("TRANSITION")
    if isinstance(shot.framing_recipe, ViewpointRecipe):
        if shot.framing_recipe.viewpoint_type == "pov_view" and "HOOK" not in roles:
            roles.append("HOOK")
        if shot.framing_recipe.viewpoint_type == "reveal_view" and "TRANSITION" not in roles:
            roles.append("TRANSITION")
    if isinstance(shot.framing_recipe, CropRecipe):
        if shot.framing_recipe.composition_type == "negative_space" and "BREATHING" not in roles:
            roles.append("BREATHING")
    if shot.event_value >= 78.0 and shot.shot_quality >= 75.0 and "HOOK" not in roles:
        roles.append("HOOK")
    if not roles:
        roles.append("B_ROLL")
    return list(dict.fromkeys(roles))


class UnifiedShotPool:
    """DIR-502: Unified candidate pool ingesting both Spatial and Planar CandidateShotV2."""

    def __init__(self, calibrator: Optional[ScoreCalibrator] = None) -> None:
        self.calibrator = calibrator or ScoreCalibrator()
        self._shots: dict[str, CandidateShotV2] = {}

    def add(self, shot: CandidateShotV2) -> CandidateShotV2:
        roles = classify_shot_roles(shot)
        enriched = self.calibrator.calibrate_shot(shot.model_copy(update={"shot_roles": roles}))
        self._shots[enriched.shot_id] = enriched
        return enriched

    def extend(self, shots: Sequence[CandidateShotV2]) -> list[CandidateShotV2]:
        return [self.add(s) for s in shots]

    def all_shots(self) -> list[CandidateShotV2]:
        return list(self._shots.values())

    def by_engine(self, engine: EngineKind) -> list[CandidateShotV2]:
        return [s for s in self._shots.values() if s.engine == engine]

    def by_role(self, role: ShotRoleV2) -> list[CandidateShotV2]:
        return [s for s in self._shots.values() if role in s.shot_roles]

    def filter_subjects(
        self,
        *,
        include_subjects: Sequence[str] = (),
        exclude_subjects: Sequence[str] = (),
    ) -> list[CandidateShotV2]:
        inc = set(include_subjects)
        exc = set(exclude_subjects)
        out: list[CandidateShotV2] = []
        for s in self._shots.values():
            s_subjs = set(s.subject_ids)
            if exc and (s_subjs & exc):
                continue
            if inc and not (s_subjs & inc):
                continue
            out.append(s)
        return out
