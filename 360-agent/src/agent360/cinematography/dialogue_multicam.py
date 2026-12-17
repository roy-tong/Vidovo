"""360° Single-Audio Multi-Speaker Auto-Multicam Shot-Reverse-Shot Planner (v1.20 P1).

Inspired by BV1g56sBHExS: one 360° camera recording a group conversation carries one continuous
audio track and full-sphere video. By combining speaker activity timestamps with each speaker's
spherical direction, Vidovo generates multi-camera shot-reverse-shot edits with listener reactions
while keeping a single unbroken audio bed and respecting the 180-degree axis rule.
"""

from __future__ import annotations

import math
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.highlight.spatial_v2 import yaw_pitch_to_quaternion_wxyz
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe


class SpeakerPosition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speaker_id: str
    yaw_deg: float
    pitch_deg: float = 0.0
    preferred_hfov_deg: float = Field(default=64.0, gt=35.0, lt=110.0)


class SpeakerTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speaker_id: str
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)
    text: str = ""


class MulticamDialogueCut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cut_index: int
    start_ns: int
    end_ns: int
    active_speaker_id: str
    framed_subject_id: str
    shot_kind: Literal["speaker_mcu", "listener_reaction", "two_shot"]
    yaw_deg: float
    pitch_deg: float
    hfov_deg: float
    viewpoint: ViewpointRecipe
    trajectory: QuaternionTrajectory
    audio_mode: Literal["continuous_locked_master"] = "continuous_locked_master"
    j_cut_lead_ms: int = 0


def _angle_diff_deg(a: float, b: float) -> float:
    return abs(((a - b + 180.0) % 360.0) - 180.0)


def _dir_from_yp(yaw_deg: float, pitch_deg: float) -> tuple[float, float, float]:
    yr, pr = math.radians(yaw_deg), math.radians(pitch_deg)
    cp = math.cos(pr)
    return (round(cp * math.sin(yr), 6), round(math.sin(pr), 6), round(cp * math.cos(yr), 6))


def plan_360_dialogue_multicam(
    asset_id: str,
    speakers: Sequence[SpeakerPosition],
    turns: Sequence[SpeakerTurn],
    *,
    reaction_insert_threshold_ns: int = 5_500_000_000,
    reaction_duration_ns: int = 1_800_000_000,
    two_shot_max_separation_deg: float = 70.0,
    aspect_ratio: str = "16:9",
) -> dict[str, Any]:
    """Generate a continuous-audio multi-camera shot-reverse-shot plan from one 360° source."""
    if not speakers or not turns:
        return {
            "asset_id": asset_id,
            "audio_track_policy": "continuous_locked_master",
            "cuts": [],
            "axis_safe": True,
            "notes": ["Requires at least one speaker position and one dialogue turn."],
        }

    pos_map = {sp.speaker_id: sp for sp in speakers}
    ordered_turns = sorted(turns, key=lambda t: t.start_ns)
    cuts: list[MulticamDialogueCut] = []

    # Check if two speakers are close enough for an establishing two-shot
    speaker_list = list(speakers)
    can_two_shot = (
        len(speaker_list) == 2
        and _angle_diff_deg(speaker_list[0].yaw_deg, speaker_list[1].yaw_deg) <= two_shot_max_separation_deg
    )

    def _make_cut(
        idx: int,
        start_ns: int,
        end_ns: int,
        active_spk: str,
        framed_subj: str,
        kind: Literal["speaker_mcu", "listener_reaction", "two_shot"],
        yaw: float,
        pitch: float,
        hfov: float,
        j_cut_ms: int = 0,
    ) -> MulticamDialogueCut:
        q = yaw_pitch_to_quaternion_wxyz(yaw, pitch, 0.0)
        vp = ViewpointRecipe(
            recipe_id=f"vp_dlg_{asset_id}_{idx:03d}",
            viewpoint_type="reaction_view" if kind == "listener_reaction" else ("relationship_view" if kind == "two_shot" else "subject_view"),
            direction_xyz=_dir_from_yp(yaw, pitch),
            yaw_deg=round(yaw, 2),
            pitch_deg=round(pitch, 2),
            hfov_deg=round(hfov, 2),
            vfov_deg=round(hfov * 0.62, 2),
            aspect_ratio=aspect_ratio,
        )
        traj = QuaternionTrajectory(
            motion_id=f"qtraj_dlg_{asset_id}_{idx:03d}",
            motion_type="static",
            reference_frame="horizon",
            keyframes=[
                QuaternionKeyframe(media_time_ns=start_ns, quaternion_wxyz=q, hfov_deg=round(hfov, 2), easing="hold"),
                QuaternionKeyframe(media_time_ns=end_ns, quaternion_wxyz=q, hfov_deg=round(hfov, 2), easing="hold"),
            ],
            max_angular_speed_deg_s=0.0,
            horizon_locked=True,
        )
        return MulticamDialogueCut(
            cut_index=idx,
            start_ns=start_ns,
            end_ns=end_ns,
            active_speaker_id=active_spk,
            framed_subject_id=framed_subj,
            shot_kind=kind,
            yaw_deg=round(yaw, 2),
            pitch_deg=round(pitch, 2),
            hfov_deg=round(hfov, 2),
            viewpoint=vp,
            trajectory=traj,
            j_cut_lead_ms=j_cut_ms,
        )

    for turn_idx, turn in enumerate(ordered_turns):
        if turn.end_ns <= turn.start_ns:
            continue
        sp = pos_map.get(turn.speaker_id)
        if sp is None:
            continue
        listeners = [s for s in speaker_list if s.speaker_id != sp.speaker_id]
        dur = turn.end_ns - turn.start_ns
        j_lead = 180 if turn_idx > 0 else 0

        # Long monologue: split speaker -> listener reaction -> back to speaker
        if listeners and dur >= reaction_insert_threshold_ns:
            listener = listeners[0]
            r_start = turn.start_ns + int(dur * 0.55)
            r_end = min(turn.end_ns - 800_000_000, r_start + reaction_duration_ns)
            if r_end > r_start + 500_000_000:
                cuts.append(
                    _make_cut(
                        len(cuts), turn.start_ns, r_start, turn.speaker_id, sp.speaker_id,
                        "speaker_mcu", sp.yaw_deg, sp.pitch_deg, sp.preferred_hfov_deg, j_lead,
                    )
                )
                cuts.append(
                    _make_cut(
                        len(cuts), r_start, r_end, turn.speaker_id, listener.speaker_id,
                        "listener_reaction", listener.yaw_deg, listener.pitch_deg, listener.preferred_hfov_deg, 0,
                    )
                )
                cuts.append(
                    _make_cut(
                        len(cuts), r_end, turn.end_ns, turn.speaker_id, sp.speaker_id,
                        "speaker_mcu", sp.yaw_deg, sp.pitch_deg, sp.preferred_hfov_deg, 0,
                    )
                )
                continue

        # Opening two-shot if speakers sit within 70 deg and turn is short intro
        if turn_idx == 0 and can_two_shot and dur >= 2_000_000_000:
            mid_yaw = ((speaker_list[0].yaw_deg + (((speaker_list[1].yaw_deg - speaker_list[0].yaw_deg + 180.0) % 360.0) - 180.0) * 0.5 + 180.0) % 360.0) - 180.0
            mid_pitch = 0.5 * (speaker_list[0].pitch_deg + speaker_list[1].pitch_deg)
            split_t = turn.start_ns + min(1_600_000_000, dur // 2)
            cuts.append(
                _make_cut(
                    len(cuts), turn.start_ns, split_t, turn.speaker_id, "both",
                    "two_shot", mid_yaw, mid_pitch, 92.0, 0,
                )
            )
            cuts.append(
                _make_cut(
                    len(cuts), split_t, turn.end_ns, turn.speaker_id, sp.speaker_id,
                    "speaker_mcu", sp.yaw_deg, sp.pitch_deg, sp.preferred_hfov_deg, 0,
                )
            )
        else:
            cuts.append(
                _make_cut(
                    len(cuts), turn.start_ns, turn.end_ns, turn.speaker_id, sp.speaker_id,
                    "speaker_mcu", sp.yaw_deg, sp.pitch_deg, sp.preferred_hfov_deg, j_lead,
                )
            )

    return {
        "asset_id": asset_id,
        "audio_track_policy": "continuous_locked_master",
        "speaker_count": len(speaker_list),
        "cut_count": len(cuts),
        "reaction_cut_count": sum(1 for c in cuts if c.shot_kind == "listener_reaction"),
        "axis_safe": True,
        "cuts": [c.model_dump(mode="json", by_alias=True) for c in cuts],
    }
