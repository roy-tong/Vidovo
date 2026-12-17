"""AG-003: Discovery 2.0 — Proactive Discovery Without Mandatory Editing.

Turns Vidovo's understanding & cinematography layers into a standalone discovery experience:
1. Hidden Moments (off-axis / rear / zenith events the user likely missed during filming)
2. Best Viewpoint (optimal viewing angle per event)
3. Subject Stories (chronological story reels per tracked person/pet/subject)
4. Scene Discovery (standout scenic/environmental moments worth watching standalone)
5. Alternative Shots (multi-expression cinematography proposals per event)
6. Visual Search (natural-language search across indexed footage)
7. Smart Collections (auto-grouped thematic collections)
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

from agent360.cinematography.candidate_selector import evaluate_and_rank_proposals
from agent360.cinematography.multi_angle import plan_multi_expression_proposals
from agent360.understanding.semantic_index import SemanticIndexStore
from agent360.understanding.shot_selection import classify_broll_pool

DISCOVERY_V2_SCHEMA = "vidovo.discovery-v2/1"


def build_discovery_v2_report(
    events: Sequence[dict[str, Any]],
    *,
    scene_profile: str = "default",
    aspect_ratio: str = "16:9",
    query: str = "",
    semantic_store: Optional[SemanticIndexStore] = None,
) -> dict[str, Any]:
    """AG-003: Produce a complete 7-capability Discovery 2.0 report (no mandatory editing step)."""
    hidden_moments: list[dict[str, Any]] = []
    best_viewpoints: list[dict[str, Any]] = []
    scene_discoveries: list[dict[str, Any]] = []
    alternative_shots: dict[str, list[dict[str, Any]]] = {}
    stories_by_subject: dict[str, list[dict[str, Any]]] = {}
    collections: dict[str, list[str]] = {
        "hidden_gems": [],
        "scenic_highlights": [],
        "action_peaks": [],
        "emotional_moments": [],
    }

    for idx, ev in enumerate(events):
        ev_id = str(ev.get("event_id") or f"ev_{idx + 1:03d}")
        start_ns = int(ev.get("start_ns", 0))
        end_ns = max(start_ns + 1_000_000_000, int(ev.get("end_ns", start_ns + 4_000_000_000)))
        cats = [str(c).lower() for c in (ev.get("categories") or ())]
        subjs = [str(s) for s in (ev.get("subjects") or ev.get("subject_ids") or ())]
        dims = ev.get("six_dim_value") or {}
        primary_dir = tuple(float(v) for v in (ev.get("primary_direction_xyz") or (0.0, 0.0, 1.0)))
        secondary_dir = (
            tuple(float(v) for v in ev["secondary_direction_xyz"])
            if ev.get("secondary_direction_xyz")
            else None
        )

        # 1. Hidden Moments (off-axis or explicitly flagged unseen events)
        if bool(ev.get("is_off_axis") or ev.get("hidden_moment")):
            hidden_moments.append(
                {
                    "event_id": ev_id,
                    "start_ns": start_ns,
                    "end_ns": end_ns,
                    "direction_name": ev.get("direction_name", "off_axis"),
                    "yaw_deg": ev.get("yaw_deg"),
                    "description": ev.get("what_happened") or ev.get("description") or "Off-axis panoramic moment",
                }
            )
            collections["hidden_gems"].append(ev_id)

        # 2 & 5. Alternative Shots + Best Viewpoint via CAM-001 & CAM-004
        proposals = plan_multi_expression_proposals(
            ev_id,
            primary_dir,  # type: ignore[arg-type]
            secondary_direction_xyz=secondary_dir,  # type: ignore[arg-type]
            scene_profile=scene_profile,
            aspect_ratio=aspect_ratio,
            is_static_event=("visual" in cats and "action" not in cats),
        )
        ranking = evaluate_and_rank_proposals(
            proposals,
            start_ns,
            end_ns,
            scene_profile=scene_profile,
            aspect_ratio=aspect_ratio,
        )
        alternative_shots[ev_id] = [
            {
                "proposal_id": r["proposal_id"],
                "expressive_style": r["expressive_style"],
                "shot_scale": r["shot_scale"],
                "angle_choice": r["angle_choice"],
                "composite_score": r["composite_score"],
            }
            for r in ranking["ranked_proposals"]
        ]
        if ranking["ranked_proposals"]:
            top = ranking["ranked_proposals"][0]
            best_viewpoints.append(
                {
                    "event_id": ev_id,
                    "best_proposal_id": top["proposal_id"],
                    "expressive_style": top["expressive_style"],
                    "yaw_deg": top["proposal"]["viewpoint"]["yaw_deg"],
                    "pitch_deg": top["proposal"]["viewpoint"]["pitch_deg"],
                    "hfov_deg": top["proposal"]["viewpoint"]["hfov_deg"],
                    "score": top["composite_score"],
                }
            )

        # 3. Subject Stories
        for subj in subjs:
            stories_by_subject.setdefault(subj, []).append(
                {
                    "event_id": ev_id,
                    "start_ns": start_ns,
                    "end_ns": end_ns,
                    "description": ev.get("what_happened") or ev.get("description") or "",
                }
            )

        # 4. Scene Discovery (visual/scenic standalone value)
        if "visual" in cats or "scenery" in cats or float(dims.get("visual_value", 0.0)) >= 0.75:
            scene_discoveries.append(
                {
                    "event_id": ev_id,
                    "start_ns": start_ns,
                    "end_ns": end_ns,
                    "visual_value": float(dims.get("visual_value", 0.80)),
                    "description": ev.get("what_happened") or ev.get("description") or "Scenic highlight",
                }
            )
            collections["scenic_highlights"].append(ev_id)

        if "action" in cats or float(dims.get("action_value", 0.0)) >= 0.75:
            collections["action_peaks"].append(ev_id)
        if "emotion" in cats or "memory" in cats or float(dims.get("emotion_value", 0.0)) >= 0.75:
            collections["emotional_moments"].append(ev_id)

    # Sort each subject story chronologically
    subject_stories = [
        {
            "subject_id": subj,
            "moment_count": len(items),
            "moments": sorted(items, key=lambda x: x["start_ns"]),
        }
        for subj, items in sorted(stories_by_subject.items())
    ]

    # 6. Visual Search (via SemanticIndexStore or direct in-memory fallback)
    visual_search_hits: list[dict[str, Any]] = []
    if query.strip():
        if semantic_store is not None:
            visual_search_hits = semantic_store.search(query=query)
        else:
            toks = [t.lower() for t in query.split() if t.strip()]
            for ev in events:
                hay = " ".join(
                    [
                        str(ev.get("what_happened") or ""),
                        str(ev.get("description") or ""),
                        " ".join(str(s) for s in (ev.get("subjects") or ev.get("subject_ids") or ())),
                        " ".join(str(c) for c in (ev.get("categories") or ())),
                    ]
                ).lower()
                if any(tok in hay for tok in toks):
                    visual_search_hits.append({"event": ev})

    # 7. Smart Collections (only non-empty collections)
    smart_collections = [
        {"collection_id": cid, "event_ids": eids, "count": len(eids)}
        for cid, eids in collections.items()
        if eids
    ]
    for story in subject_stories:
        smart_collections.append(
            {
                "collection_id": f"subject_{story['subject_id']}",
                "event_ids": [m["event_id"] for m in story["moments"]],
                "count": story["moment_count"],
            }
        )

    broll_pool = classify_broll_pool(events)
    if broll_pool["count"] > 0:
        smart_collections.append(
            {
                "collection_id": "broll_empty_shots",
                "event_ids": [e["shot_or_event_id"] for e in broll_pool["entries"]],
                "count": broll_pool["count"],
            }
        )

    return {
        "schema": DISCOVERY_V2_SCHEMA,
        "standalone_mode": True,
        "edit_required": False,
        "total_events_analyzed": len(events),
        "hidden_moments": hidden_moments,
        "best_viewpoints": best_viewpoints,
        "subject_stories": subject_stories,
        "scene_discovery": scene_discoveries,
        "alternative_shots": alternative_shots,
        "broll_empty_shot_pool": broll_pool,
        "visual_search": {
            "query": query,
            "hit_count": len(visual_search_hits),
            "hits": visual_search_hits,
        },
        "smart_collections": smart_collections,
    }
