"""Multi-angle cinematography option generation & viewpoint proposal reports."""

from __future__ import annotations

import math
from typing import Any, Optional, Sequence

from agent360.highlight.contracts import ShotDesign
from agent360.highlight.viewpoints import yaw_pitch_deg
from agent360.spatial.graph import SpatialGraph
from agent360.spatial.planning import ShotPlanV2
from uep.spatial import quaternion_from_euler

def _wrap_deg(angle_deg: float) -> float:
    wrapped = (float(angle_deg) + 180.0) % 360.0 - 180.0
    return 180.0 if wrapped == -180.0 else wrapped


def preferred_viewpoint_from_shot_design(shot: ShotDesign) -> dict[str, Any]:
    """Convert a HighlightDocument ShotDesign (viewpoint + camera_path) into ShotPlanV2.preferred_viewpoint."""
    vp = shot.viewpoint
    payload: dict[str, Any] = {
        "shot_id": shot.shot_id,
        "event_id": shot.event_id,
        "scheme": shot.scheme,
        "label": f"{shot.scheme} ({vp.angle_class})",
        "yaw_deg": float(vp.yaw_deg),
        "pitch_deg": float(vp.pitch_deg),
        "roll_deg": float(vp.roll_deg),
        "hfov_deg": float(vp.hfov_deg),
        "allow_off_subject": True,
    }
    if shot.camera_path is not None and shot.camera_path.keyframes:
        payload["move"] = shot.camera_path.move
        payload["keyframes"] = [
            {
                "media_time_ns": int(kf.media_time_ns),
                "yaw_deg": float(kf.yaw_deg),
                "pitch_deg": float(kf.pitch_deg),
                "roll_deg": float(kf.roll_deg),
                "hfov_deg": float(kf.hfov_deg),
                "quaternion_wxyz": list(kf.quaternion_wxyz),
            }
            for kf in shot.camera_path.keyframes
        ]
    return payload


def preferred_viewpoint_for_intent(
    intent,
    graph: SpatialGraph,
    target_subject: str,
    source_range_ns: tuple[int, int],
) -> Optional[dict[str, Any]]:
    """Derive a concrete preferred_viewpoint when the user's prompt asks for a specific framing role."""
    pref = getattr(intent, "viewpoint_preference", None)
    focus = getattr(intent, "subject_focus", None)
    if not pref and not focus:
        return None
    if pref == "rider_follow" and focus != "road_ahead":
        # Default subject tracking already follows the primary subject; keep standard tracking unless overridden.
        return None

    base_yaw = 0.0
    base_pitch = 0.0
    start_ns, end_ns = source_range_ns
    if target_subject != "scene_anchor":
        obj = next((item for item in graph.objects if item.object_id == target_subject), None)
        if obj and obj.tracks:
            obs = [
                o
                for track in obj.tracks
                for o in track.observations
                if start_ns <= o.media_time_ns <= end_ns
            ]
            if not obs:
                obs = [o for track in obj.tracks for o in track.observations]
            if obs:
                mid = obs[len(obs) // 2]
                base_yaw, base_pitch = yaw_pitch_deg(mid.direction_xyz)

    if focus == "road_ahead" or pref == "road_pov":
        road_obj = next(
            (item for item in graph.objects if item.object_id in ("road_ahead", "road", "path_ahead") and item.tracks),
            None,
        )
        road_observations = [
            observation
            for track in (road_obj.tracks if road_obj is not None else [])
            for observation in track.observations
            if start_ns <= observation.media_time_ns <= end_ns
        ]
        if not road_observations:
            return None
        road_obs = road_observations[len(road_observations) // 2]
        road_yaw, road_pitch = yaw_pitch_deg(road_obs.direction_xyz)
        return {
            "shot_id": f"intent_road_pov_{target_subject}",
            "scheme": "road_pov",
            "label": "第一人称道路",
            "yaw_deg": round(road_yaw, 2),
            "pitch_deg": round(road_pitch, 2),
            "roll_deg": 0.0,
            "hfov_deg": 94.0,
            "allow_off_subject": True,
            "evidence_status": "OBSERVED",
            "evidence_refs": [road_obs.observation_id],
        }
    if pref == "third_person_env" or focus == "environment":
        env_yaw = base_yaw
        return {
            "shot_id": f"intent_third_person_env_{target_subject}",
            "scheme": "third_person_env",
            "label": "第三人称环境",
            "yaw_deg": round(env_yaw, 2),
            "pitch_deg": max(-12.0, min(12.0, round(base_pitch - 2.0, 2))),
            "roll_deg": 0.0,
            "hfov_deg": 100.0,
            "allow_off_subject": True,
        }
    if pref == "dynamic_reveal":
        return {
            "shot_id": f"intent_dynamic_reveal_{target_subject}",
            "scheme": "dynamic_reveal",
            "label": "动态拉远揭示",
            "yaw_deg": round(base_yaw, 2),
            "pitch_deg": max(-12.0, min(12.0, round(base_pitch, 2))),
            "end_yaw_deg": round(base_yaw, 2),
            "end_pitch_deg": max(-10.0, min(15.0, round(base_pitch + 3.0, 2))),
            "roll_deg": 0.0,
            "hfov_deg": 68.0,
            "end_hfov_deg": 104.0,
            "allow_off_subject": True,
        }
    return None


def build_multi_angle_option_report(
    *,
    event_id: str,
    source_range_ns: tuple[int, int],
    base_yaw_deg: float,
    base_pitch_deg: float,
    existing_shots: Sequence[ShotDesign] = (),
    spatial_evidence: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Build evidence-supported camera options and explicit rejection reasons."""
    existing_by_scheme = {shot.scheme: shot for shot in existing_shots}
    evidence = spatial_evidence or {}
    rejected: list[dict[str, str]] = []
    start_ns, end_ns = source_range_ns

    def _kf_pair(
        yaw0: float,
        pitch0: float,
        fov0: float,
        yaw1: Optional[float] = None,
        pitch1: Optional[float] = None,
        fov1: Optional[float] = None,
    ) -> list[dict[str, Any]]:
        y1 = yaw0 if yaw1 is None else yaw1
        p1 = pitch0 if pitch1 is None else pitch1
        f1 = fov0 if fov1 is None else fov1
        q0 = quaternion_from_euler(math.radians(yaw0), math.radians(-pitch0), 0.0).tolist()
        q1 = quaternion_from_euler(math.radians(y1), math.radians(-p1), 0.0).tolist()
        return [
            {
                "media_time_ns": int(start_ns),
                "yaw_deg": round(yaw0, 2),
                "pitch_deg": round(pitch0, 2),
                "roll_deg": 0.0,
                "hfov_deg": round(fov0, 2),
                "quaternion_wxyz": q0,
            },
            {
                "media_time_ns": int(end_ns),
                "yaw_deg": round(y1, 2),
                "pitch_deg": round(p1, 2),
                "roll_deg": 0.0,
                "hfov_deg": round(f1, 2),
                "quaternion_wxyz": q1,
            },
        ]

    options: list[dict[str, Any]] = []

    # 1. Subject / Rider Follow (mapped to best_moment shot if available)
    best = existing_by_scheme.get("best_moment")
    if best is not None:
        pv = preferred_viewpoint_from_shot_design(best)
        pv["angle_key"] = "rider_follow"
        pv["label"] = "主体跟拍"
        pv["description"] = "优先保留主体与核心动作，稳定跟随。"
        options.append(pv)
    else:
        options.append(
            {
                "shot_id": f"{event_id}_rider_follow",
                "event_id": event_id,
                "angle_key": "rider_follow",
                "scheme": "best_moment",
                "label": "主体跟拍",
                "description": "优先保留主体与核心动作，稳定跟随。",
                "yaw_deg": round(base_yaw_deg, 2),
                "pitch_deg": round(base_pitch_deg, 2),
                "roll_deg": 0.0,
                "hfov_deg": 78.0,
                "allow_off_subject": True,
                "keyframes": _kf_pair(base_yaw_deg, base_pitch_deg, 78.0),
            }
        )

    # 2. Road POV requires an explicit observed road direction (never self-attested from heuristic natural shot).
    natural = existing_by_scheme.get("natural")
    road_evidence = evidence.get("road") if isinstance(evidence.get("road"), dict) else {}
    has_observed_road = road_evidence.get("yaw_deg") is not None
    if has_observed_road:
        road_yaw = float(road_evidence["yaw_deg"])
        road_pitch = float(road_evidence.get("pitch_deg", -4.0))
        road_shot_id = f"{event_id}_road_pov"
        options.append(
            {
                "shot_id": road_shot_id,
                "event_id": event_id,
                "angle_key": "road_pov",
                "scheme": "road_pov",
                "label": "第一人称道路",
                "description": "面向已观测道路与弯道走势，地平线水平锁定。",
                "yaw_deg": round(_wrap_deg(road_yaw), 2),
                "pitch_deg": round(road_pitch, 2),
                "roll_deg": 0.0,
                "hfov_deg": float(road_evidence.get("hfov_deg", 94.0)),
                "allow_off_subject": True,
                "evidence_status": "OBSERVED" if road_evidence.get("evidence_refs") else "USER_DECLARED",
                "evidence_refs": list(road_evidence.get("evidence_refs") or []),
                "keyframes": _kf_pair(road_yaw, road_pitch, float(road_evidence.get("hfov_deg", 94.0))),
            }
        )
    elif natural is not None:
        # Without independent road direction observation, present honestly as an alternate angle.
        alt_yaw = float(natural.viewpoint.yaw_deg)
        alt_pitch = float(natural.viewpoint.pitch_deg)
        options.append(
            {
                "shot_id": natural.shot_id,
                "event_id": event_id,
                "angle_key": "alternate_view",
                "scheme": "natural",
                "label": "备选视角 B",
                "description": "方向语义未独立确认，提供另一组球面取景供直接看画面选择。",
                "yaw_deg": round(_wrap_deg(alt_yaw), 2),
                "pitch_deg": round(alt_pitch, 2),
                "roll_deg": 0.0,
                "hfov_deg": float(natural.viewpoint.hfov_deg),
                "allow_off_subject": True,
                "evidence_status": "INFERRED",
                "evidence_refs": [natural.shot_id],
                "keyframes": _kf_pair(alt_yaw, alt_pitch, float(natural.viewpoint.hfov_deg)),
            }
        )
        rejected.append({"angle_key": "road_pov", "reason": "road_direction_evidence_missing"})
    else:
        rejected.append({"angle_key": "road_pov", "reason": "road_direction_evidence_missing"})

    # 3. Environment view widens an observed direction instead of inventing a physical position.
    environment_evidence = evidence.get("environment") if isinstance(evidence.get("environment"), dict) else {}
    env_yaw = float(environment_evidence.get("yaw_deg", base_yaw_deg))
    env_pitch = float(environment_evidence.get("pitch_deg", max(-12.0, min(12.0, base_pitch_deg - 2.0))))
    env_hfov = float(environment_evidence.get("hfov_deg", 100.0))
    options.append(
        {
            "shot_id": f"{event_id}_third_person_env",
            "event_id": event_id,
            "angle_key": "third_person_env",
            "scheme": "third_person_env",
            "label": "第三人称环境",
            "description": "在已观测方向上拓宽视野，交代主体与环境尺度。",
            "yaw_deg": round(_wrap_deg(env_yaw), 2),
            "pitch_deg": round(env_pitch, 2),
            "roll_deg": 0.0,
            "hfov_deg": env_hfov,
            "allow_off_subject": True,
            "evidence_status": (
                "OBSERVED" if environment_evidence.get("evidence_refs")
                else "USER_DECLARED" if environment_evidence else "INFERRED"
            ),
            "evidence_refs": list(environment_evidence.get("evidence_refs") or ([best.shot_id] if best else [])),
            "keyframes": _kf_pair(env_yaw, env_pitch, env_hfov),
        }
    )

    # 4. Reveal requires an observed destination direction distinct from existing static views.
    cinematic = existing_by_scheme.get("cinematic")
    reveal_evidence = evidence.get("reveal") if isinstance(evidence.get("reveal"), dict) else {}
    if cinematic is not None or reveal_evidence.get("end_yaw_deg") is not None:
        reveal_shot_id = cinematic.shot_id if cinematic is not None else f"{event_id}_dynamic_reveal"
        reveal_start_yaw = float(reveal_evidence.get("start_yaw_deg", base_yaw_deg))
        reveal_end_yaw = float(
            reveal_evidence.get("end_yaw_deg", cinematic.viewpoint.yaw_deg if cinematic is not None else base_yaw_deg)
        )
        reveal_end_pitch = float(
            reveal_evidence.get(
                "end_pitch_deg",
                cinematic.viewpoint.pitch_deg if cinematic is not None else max(-10.0, min(15.0, base_pitch_deg + 3.0)),
            )
        )
        reveal_end_hfov = float(reveal_evidence.get("end_hfov_deg", 104.0))
        # Guard against near-duplicate start/end framing colliding with third_person_env.
        start_delta = abs(_wrap_deg(reveal_start_yaw - env_yaw))
        end_delta = abs(_wrap_deg(reveal_end_yaw - env_yaw))
        if start_delta < 12.0 and end_delta < 12.0 and not reveal_evidence:
            rejected.append({"angle_key": "dynamic_reveal", "reason": "redundant_with_environment_view"})
        else:
            options.append(
                {
                    "shot_id": reveal_shot_id,
                    "event_id": event_id,
                    "angle_key": "dynamic_reveal",
                    "scheme": "cinematic",
                    "label": "动态拉远揭示",
                    "description": "从主体出发平滑拉远，揭示已有观测证据的空间方向。",
                    "yaw_deg": round(_wrap_deg(reveal_start_yaw), 2),
                    "pitch_deg": round(base_pitch_deg, 2),
                    "end_yaw_deg": round(_wrap_deg(reveal_end_yaw), 2),
                    "end_pitch_deg": round(reveal_end_pitch, 2),
                    "roll_deg": 0.0,
                    "hfov_deg": 68.0,
                    "end_hfov_deg": reveal_end_hfov,
                    "allow_off_subject": True,
                    "evidence_status": (
                        "OBSERVED" if reveal_evidence.get("evidence_refs") or cinematic is not None
                        else "USER_DECLARED" if reveal_evidence else "INFERRED"
                    ),
                    "evidence_refs": list(reveal_evidence.get("evidence_refs") or ([cinematic.shot_id] if cinematic else [])),
                    "keyframes": _kf_pair(
                        reveal_start_yaw,
                        base_pitch_deg,
                        68.0,
                        reveal_end_yaw,
                        reveal_end_pitch,
                        reveal_end_hfov,
                    ),
                }
            )
    else:
        rejected.append({"angle_key": "dynamic_reveal", "reason": "reveal_destination_evidence_missing"})
    for option in options:
        option.setdefault("evidence_status", "OBSERVED" if best is not None else "INFERRED")
        option.setdefault("evidence_refs", [best.shot_id] if best is not None else [])
    return {"event_id": event_id, "options": options, "rejected_options": rejected}


def build_multi_angle_options_for_event(
    *,
    event_id: str,
    source_range_ns: tuple[int, int],
    base_yaw_deg: float,
    base_pitch_deg: float,
    existing_shots: Sequence[ShotDesign] = (),
    spatial_evidence: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    return build_multi_angle_option_report(
        event_id=event_id,
        source_range_ns=source_range_ns,
        base_yaw_deg=base_yaw_deg,
        base_pitch_deg=base_pitch_deg,
        existing_shots=existing_shots,
        spatial_evidence=spatial_evidence,
    )["options"]


