"""Pre-edit 6-view panoramic contact sheets, VLM direction/event guidance, and pre-render semantic critic."""

from __future__ import annotations

import base64
import json
import math
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

import numpy as np
from PIL import Image, ImageDraw
from pydantic import Field

from agent360.editorial import CameraAction, EditorialModel
from uep.reproject import render_perspective
from uep.spatial import quaternion_from_euler
from uep.vlm import CloudConsent, VLMJudgment, VLMTask, VLMTaskRouter

CONTACT_SHEET_VIEWS: tuple[tuple[int, str], ...] = (
    (0, "0 deg (Front)"),
    (60, "+60 deg (Front-Right)"),
    (120, "+120 deg (Back-Right)"),
    (180, "180 deg (Back)"),
    (-120, "-120 deg (Back-Left)"),
    (-60, "-60 deg (Front-Left)"),
)


class VLMPreEditDirection(EditorialModel):
    schema_: Literal["org.ovolab.vidovo.vlm-pre-edit/1"] = Field(
        default="org.ovolab.vidovo.vlm-pre-edit/1", alias="schema"
    )
    candidate_id: str
    status: Literal["APPLIED", "UNAVAILABLE", "BLOCKED", "FAILED"]
    event_type: Optional[str] = None
    relevance_score: Optional[float] = Field(default=None, ge=0.0, le=5.0)
    recommended_action: Optional[CameraAction] = None
    start_yaw_deg: Optional[float] = None
    start_pitch_deg: Optional[float] = None
    end_yaw_deg: Optional[float] = None
    end_pitch_deg: Optional[float] = None
    start_hfov_deg: Optional[float] = None
    end_hfov_deg: Optional[float] = None
    rationale: Optional[str] = None
    evidence_ref: Optional[str] = None


class SemanticPreflightReport(EditorialModel):
    schema_: Literal["org.ovolab.vidovo.semantic-preflight/1"] = Field(
        default="org.ovolab.vidovo.semantic-preflight/1", alias="schema"
    )
    shot_id: str
    status: Literal["PASS", "REWORK_REQUIRED", "UNAVAILABLE", "BLOCKED", "FAILED"]
    fit: Optional[Literal["strong", "partial", "weak"]] = None
    horizon_tilted: bool = False
    occluded: bool = False
    subject_clipped: bool = False
    redundant_with_previous: bool = False
    suggested_yaw_delta_deg: float = 0.0
    suggested_pitch_delta_deg: float = 0.0
    suggested_hfov_delta_deg: float = 0.0
    rationale: Optional[str] = None
    evidence_refs: list[str] = Field(default_factory=list)


def yaw_pitch_deg_to_xyz(yaw_deg: float, pitch_deg: float = 0.0) -> tuple[float, float, float]:
    """Convert yaw/pitch (deg) into canonical +Y-up, +Z-forward unit direction vector."""
    yaw = math.radians(yaw_deg)
    pitch = math.radians(max(-85.0, min(85.0, pitch_deg)))
    cp = math.cos(pitch)
    return (
        round(cp * math.sin(yaw), 6),
        round(math.sin(pitch), 6),
        round(cp * math.cos(yaw), 6),
    )


def build_panoramic_contact_sheet(
    erp_rgb: np.ndarray,
    output_path: Path,
    *,
    tile_width: int = 320,
    tile_height: int = 180,
    hfov_deg: float = 90.0,
) -> Path:
    """Render a 2x3 six-direction labeled perspective contact sheet from a single ERP frame."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas = Image.new("RGB", (tile_width * 3, tile_height * 2), (16, 16, 16))
    draw = ImageDraw.Draw(canvas)
    hfov_rad = math.radians(hfov_deg)
    for idx, (yaw_deg, label) in enumerate(CONTACT_SHEET_VIEWS):
        quat = quaternion_from_euler(yaw_rad=math.radians(yaw_deg))
        tile_rgb = render_perspective(erp_rgb, tile_width, tile_height, hfov_rad, quat)
        tile_img = Image.fromarray(tile_rgb.astype(np.uint8), mode="RGB")
        col = idx % 3
        row = idx // 3
        ox, oy = col * tile_width, row * tile_height
        canvas.paste(tile_img, (ox, oy))
        draw.rectangle([ox + 4, oy + 4, ox + 175, oy + 24], fill=(0, 0, 0))
        draw.text((ox + 8, oy + 8), label, fill=(255, 255, 255))
    canvas.save(output_path, format="JPEG", quality=85)
    return output_path


def _extract_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(line for line in lines if not line.strip().startswith("```")).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("VLM response did not contain a JSON object")
    parsed = json.loads(text[start:end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("VLM response JSON must be an object")
    return parsed


class OpenAICompatibleVLMProvider:
    """Zero-dependency OpenAI/Aries vision provider strictly accepting authorized derived image frames only."""

    name = "openai_compatible_vision"
    execution_location: Literal["local", "cloud"] = "cloud"

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: float = 45.0,
        prompt_builder=None,
    ) -> None:
        self._api_key = api_key or os.environ.get("ARIES_API_KEY") or os.environ.get("OPENAI_API_KEY")
        self._base_url = (
            base_url
            or os.environ.get("ARIES_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
            or "https://api.openai.com/v1"
        ).rstrip("/")
        self.model = model or os.environ.get("VIDOVO_VLM_MODEL") or "gpt-5.6-luna"
        self.timeout_seconds = timeout_seconds
        self._prompt_builder = prompt_builder

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    def _encode_image_data_url(self, image_path: Path) -> str:
        suffix = image_path.suffix.lower()
        if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
            raise ValueError(f"only derived image frames may be submitted to VLM: {image_path.name}")
        mime = "image/jpeg" if suffix in {".jpg", ".jpeg"} else f"image/{suffix[1:]}"
        encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{encoded}"

    def _call_chat_completions(self, prompt: str, image_paths: Sequence[Path]) -> dict[str, Any]:
        if not self._api_key:
            raise RuntimeError("VLM API key is not configured")
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for img_path in image_paths:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": self._encode_image_data_url(img_path)},
                }
            )
        body = json.dumps(
            {
                "model": self.model,
                "messages": [{"role": "user", "content": content}],
                "temperature": 0.1,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            url=f"{self._base_url}/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            # Never leak authorization headers or API keys in error messages.
            raise RuntimeError(f"VLM HTTP error {exc.code}") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"VLM network error: {exc.reason}") from None
        text = raw["choices"][0]["message"]["content"]
        return _extract_json_object(text)

    def analyze(self, task: VLMTask) -> VLMJudgment:
        if not self.configured:
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                model=self.model,
                status="UNAVAILABLE",
                evidence_refs=task.evidence_refs,
                error="VLM API key not configured",
            )
        image_paths = [Path(ref) for ref in task.evidence_refs]
        prompt = (
            self._prompt_builder(task)
            if self._prompt_builder is not None
            else (
                "Inspect these derived 360 panoramic viewport frames and respond ONLY with a JSON object "
                "containing: event_type, narrative_role, rationale, scores (object of 0..5 numeric fields)."
            )
        )
        try:
            parsed = self._call_chat_completions(prompt, image_paths)
        except Exception as exc:
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                model=self.model,
                status="FAILED",
                evidence_refs=task.evidence_refs,
                cloud_used=True,
                cloud_submission="ATTEMPTED",
                error=str(exc)[:200],
            )
        raw_scores = parsed.get("scores") if isinstance(parsed.get("scores"), dict) else {}
        numeric_scores: dict[str, float] = {}
        for k, v in raw_scores.items():
            if isinstance(v, (int, float)) and math.isfinite(float(v)):
                numeric_scores[str(k)] = float(v)
        # Also carry directional recommendations inside numeric_scores for deterministic downstream parsing.
        for key in (
            "start_yaw_deg", "start_pitch_deg", "end_yaw_deg", "end_pitch_deg",
            "start_hfov_deg", "end_hfov_deg", "relevance_score",
            "suggested_yaw_delta_deg", "suggested_pitch_delta_deg", "suggested_hfov_delta_deg",
            "horizon_tilted", "occluded", "subject_clipped", "redundant_with_previous",
        ):
            val = parsed.get(key)
            if isinstance(val, bool):
                numeric_scores[key] = 1.0 if val else 0.0
            elif isinstance(val, (int, float)) and math.isfinite(float(val)):
                numeric_scores[key] = float(val)
        return VLMJudgment(
            candidate_id=task.candidate_id,
            provider=self.name,
            model=self.model,
            status="UNVERIFIED",
            event_type=str(parsed.get("event_type")) if parsed.get("event_type") else None,
            narrative_role=str(parsed.get("recommended_action") or parsed.get("fit") or parsed.get("narrative_role") or ""),
            rationale=str(parsed.get("rationale") or "")[:500] or None,
            scores=numeric_scores,
            evidence_refs=task.evidence_refs,
            cloud_used=True,
            cloud_submission="CONFIRMED",
        )


def vlm_plan_candidate_direction(
    *,
    router: Optional[VLMTaskRouter],
    asset_id: str,
    candidate_id: str,
    source_range_ns: tuple[int, int],
    contact_sheet_path: Path,
) -> VLMPreEditDirection:
    """Use a 6-direction panoramic contact sheet to choose semantic yaw/pitch/FOV before planning."""
    if router is None:
        return VLMPreEditDirection(
            candidate_id=candidate_id,
            status="UNAVAILABLE",
            evidence_ref=str(contact_sheet_path),
        )
    judgment = router.analyze(
        VLMTask(
            task_type="photography_value",
            candidate_id=candidate_id,
            asset_id=asset_id,
            source_range_ns=[source_range_ns[0], source_range_ns[1]],
            evidence_refs=[str(contact_sheet_path)],
            evidence_kind="frames",
            requires_cloud=router.provider.execution_location == "cloud",
        )
    )
    if judgment.status in ("UNAVAILABLE", "BLOCKED", "FAILED"):
        return VLMPreEditDirection(
            candidate_id=candidate_id,
            status=judgment.status,
            rationale=judgment.error,
            evidence_ref=str(contact_sheet_path),
        )
    sc = judgment.scores
    action = judgment.narrative_role if judgment.narrative_role in ("Static", "Pan", "Zoom", "Follow", "Reveal") else None
    return VLMPreEditDirection(
        candidate_id=candidate_id,
        status="APPLIED",
        event_type=judgment.event_type,
        relevance_score=sc.get("relevance_score"),
        recommended_action=action,  # type: ignore[arg-type]
        start_yaw_deg=sc.get("start_yaw_deg"),
        start_pitch_deg=sc.get("start_pitch_deg", 0.0) if "start_yaw_deg" in sc else None,
        end_yaw_deg=sc.get("end_yaw_deg"),
        end_pitch_deg=sc.get("end_pitch_deg", 0.0) if "end_yaw_deg" in sc else None,
        start_hfov_deg=sc.get("start_hfov_deg"),
        end_hfov_deg=sc.get("end_hfov_deg"),
        rationale=judgment.rationale,
        evidence_ref=str(contact_sheet_path),
    )


def vlm_semantic_preflight_critic(
    *,
    router: Optional[VLMTaskRouter],
    asset_id: str,
    shot_id: str,
    source_range_ns: tuple[int, int],
    derived_frame_paths: Sequence[Path],
) -> SemanticPreflightReport:
    """Inspect derived start/mid/end frames before final delivery to catch tilt, occlusion or weak fit."""
    refs = [str(p) for p in derived_frame_paths]
    if router is None:
        return SemanticPreflightReport(shot_id=shot_id, status="UNAVAILABLE", evidence_refs=refs)
    judgment = router.analyze(
        VLMTask(
            task_type="photography_value",
            candidate_id=shot_id,
            asset_id=asset_id,
            source_range_ns=[source_range_ns[0], source_range_ns[1]],
            evidence_refs=refs,
            evidence_kind="frames",
            requires_cloud=router.provider.execution_location == "cloud",
        )
    )
    if judgment.status in ("UNAVAILABLE", "BLOCKED", "FAILED"):
        return SemanticPreflightReport(
            shot_id=shot_id, status=judgment.status, rationale=judgment.error, evidence_refs=refs
        )
    sc = judgment.scores
    fit = judgment.narrative_role if judgment.narrative_role in ("strong", "partial", "weak") else "partial"
    horizon_tilted = bool(sc.get("horizon_tilted", 0.0) >= 0.5)
    occluded = bool(sc.get("occluded", 0.0) >= 0.5)
    clipped = bool(sc.get("subject_clipped", 0.0) >= 0.5)
    redundant = bool(sc.get("redundant_with_previous", 0.0) >= 0.5)
    needs_rework = fit == "weak" or horizon_tilted or occluded or clipped or redundant
    return SemanticPreflightReport(
        shot_id=shot_id,
        status="REWORK_REQUIRED" if needs_rework else "PASS",
        fit=fit,  # type: ignore[arg-type]
        horizon_tilted=horizon_tilted,
        occluded=occluded,
        subject_clipped=clipped,
        redundant_with_previous=redundant,
        suggested_yaw_delta_deg=float(sc.get("suggested_yaw_delta_deg", 0.0)),
        suggested_pitch_delta_deg=float(sc.get("suggested_pitch_delta_deg", 0.0)),
        suggested_hfov_delta_deg=float(sc.get("suggested_hfov_delta_deg", 0.0)),
        rationale=judgment.rationale,
        evidence_refs=refs,
    )
