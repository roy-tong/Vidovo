"""Comprehensive tests for v1.16 AI Video Understanding & Highlights (AI-001 ~ AI-008)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import imageio_ffmpeg
import numpy as np

from agent360.spatial.active import ActivePerceptionDecision
from agent360.understanding import (
    DEFAULT_DETECTOR_REGISTRY,
    MultiRegionSaliencyDetector,
    MultiSubjectTracker,
    MultiViewActiveExplorer,
    SearchableAudioIndex,
    SemanticIndexStore,
    VLMEventAnalyzer,
    detect_audio_events,
    link_subjects_across_assets,
    parse_value_policy_from_prompt,
    rank_highlights_by_intent,
    recognize_event_phases,
    scan_eight_directions_erp,
    select_next_exploration_viewpoints,
)
from agent360.v2.perception import DetectedSubjectBox, SampledFrame, SharedPerceptionBundle, UtteranceSegment
from uep.vlm import CloudConsent, ModelCallBudget, VLMJudgment


def _make_two_subject_frame() -> SampledFrame:
    rgb = np.full((96, 160, 3), 25.0, dtype=np.float32)
    # Left bright warm subject (person-like vertical block)
    rgb[20:76, 15:42] = np.array([210.0, 145.0, 105.0], dtype=np.float32)
    # Right bright blue subject (distinct location & appearance)
    rgb[30:75, 115:148] = np.array([40.0, 130.0, 235.0], dtype=np.float32)
    return SampledFrame(frame_index=0, media_time_ns=0, rgb=rgb, source_width=1920, source_height=1080)


def test_ai001_pluggable_multi_subject_detector_and_registry():
    """AI-001: Multi-subject detector finds >=2 distinct regions with 24-dim embeddings; registry works."""
    det = MultiRegionSaliencyDetector()
    boxes = det.detect(_make_two_subject_frame())
    assert len(boxes) >= 2
    assert all(len(b.appearance_embedding) == 24 for b in boxes)

    backends = DEFAULT_DETECTOR_REGISTRY.list_backends()
    names = {b["name"] for b in backends}
    assert {"multi_region_saliency", "opencv_hog", "ultralytics_yolo"} <= names

    bundle = SharedPerceptionBundle()
    assert bundle.detector.provider_name == "multi_region_saliency_v2"


def test_ai002_cross_time_seam_reid_and_cross_asset_subject_association():
    """AI-002: Links subject across +/-180 deg seam, recovers after occlusion gap, and links across assets."""
    emb_alice = (0.8, 0.2, 0.1, 0.5, 0.1, 0.0)
    emb_bob = (0.1, 0.1, 0.9, 0.1, 0.4, 0.2)

    tracker_360 = MultiSubjectTracker(asset_id="cam360", is_spherical=True)
    # Frame 0: Alice at +175 deg (u ~ 0.986)
    tracker_360.update(0, [{"u": 0.986, "v": 0.5, "label": "person", "appearance_embedding": emb_alice}])
    # Frame 1: Alice crosses seam to -176 deg (u ~ 0.011)
    tracker_360.update(500_000_000, [{"u": 0.011, "v": 0.5, "label": "person", "appearance_embedding": emb_alice}])
    # Frame 2 (4s later, after occlusion): Alice reappears at yaw=0 with matching appearance -> Re-ID!
    tracker_360.update(4_500_000_000, [{"u": 0.5, "v": 0.5, "label": "person", "appearance_embedding": emb_alice}])
    assert len(tracker_360.tracks) == 1
    assert len(tracker_360.tracks[0].observations) == 3
    assert tracker_360.tracks[0].reid_recoveries == 1

    # Planar phone camera captures Alice & Bob
    tracker_phone = MultiSubjectTracker(asset_id="phone", is_spherical=False)
    tracker_phone.update(
        0,
        [
            DetectedSubjectBox("d1", "person", 0.1, 0.2, 0.2, 0.5, 0.9, emb_alice),
            DetectedSubjectBox("d2", "person", 0.6, 0.2, 0.2, 0.5, 0.9, emb_bob),
        ],
    )
    assoc = link_subjects_across_assets({"cam360": tracker_360.tracks, "phone": tracker_phone.tracks})
    cross = [e for e in assoc["entities"] if e["cross_asset"]]
    assert len(cross) == 1
    assert set(cross[0]["assets"]) == {"cam360", "phone"}


def test_ai003_audio_event_recognition_and_searchable_index(tmp_path: Path):
    """AI-003: Detects audio events from real audio stream and supports keyword/event retrieval."""
    wav = tmp_path / "tone_clip.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=500:sample_rate=16000:duration=2",
            "-c:a",
            "aac",
            str(wav),
        ],
        check=True,
    )
    events = detect_audio_events(wav)
    assert events
    assert all(ev.end_ns > ev.start_ns for ev in events)

    utts = [
        UtteranceSegment("u1", 0, 2_000_000_000, "Watch my daughter wave on the ski slope!", "speaker_0", 0.92),
        UtteranceSegment("u2", 3_000_000_000, 5_000_000_000, "Great sunset over the ridge.", "speaker_0", 0.88),
    ]
    idx = SearchableAudioIndex(utts, events)
    hits = idx.search_dialogue("daughter ski")
    assert len(hits) == 1 and hits[0].utterance_id == "u1"
    ev_hits = idx.search_events(start_ns=0, end_ns=2_000_000_000)
    assert ev_hits


def test_ai004_vlm_event_understanding_with_consent_and_grounded_fallback():
    """AI-004: Authorized VLM yields grounded VLM_INFERRED; unauthorized cloud falls back honestly."""

    class FakeVLM:
        name = "fake_vlm"
        execution_location = "cloud"

        def analyze(self, task):
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                model="test-vision",
                status="VERIFIED",
                event_type="jump_trick",
                narrative_role="climax_landing",
                rationale="Skier executes a 360 grab over the crest and lands cleanly.",
                scores={"action_value": 4.8, "event_value": 4.6, "confidence": 0.91},
                evidence_refs=task.evidence_refs,
            )

    # Without cloud consent -> honest SIGNAL_INFERRED fallback, never claims VLM_INFERRED
    unauth = VLMEventAnalyzer(FakeVLM(), cloud_authorized=False)
    res_blocked = unauth.analyze_event(
        event_id="ev1",
        asset_id="a1",
        start_ns=0,
        end_ns=4_000_000_000,
        frame_evidence_refs=["sheet_01.jpg"],
        subjects=["skier_1"],
        motion_energy=0.82,
    )
    assert res_blocked.status == "SIGNAL_INFERRED"
    assert "blocked" in res_blocked.rationale.lower()

    # With explicit CloudConsent -> VLM_INFERRED with grounded evidence_refs
    consent = CloudConsent(allowed_assets=["a1"], allow_frames=True, retention_policy="delete_after_task")
    auth = VLMEventAnalyzer(FakeVLM(), cloud_authorized=True, cloud_consent=consent, budget=ModelCallBudget(max_calls=2))
    res_ok = auth.analyze_event(
        event_id="ev1",
        asset_id="a1",
        start_ns=0,
        end_ns=4_000_000_000,
        frame_evidence_refs=["sheet_01.jpg"],
        subjects=["skier_1"],
        motion_energy=0.82,
    )
    assert res_ok.status == "VLM_INFERRED"
    assert "360 grab" in res_ok.what_happened
    assert res_ok.six_dim_value["action_value"] >= 0.90
    assert "sheet_01.jpg" in res_ok.evidence_refs


def test_ai005_multi_view_active_spherical_perception():
    """AI-005: 8-direction ERP scan finds off-axis rear activity and active loop inspects it."""
    prev_erp = np.full((64, 128, 3), 20.0, dtype=np.float32)
    curr_erp = prev_erp.copy()
    # Inject strong motion at yaw = 180 deg (u = 0.0 / 1.0 seam wrap!)
    curr_erp[20:44, 0:12] = 230.0
    curr_erp[20:44, 116:128] = 230.0

    sigs = scan_eight_directions_erp(prev_erp, curr_erp, primary_yaw_deg=0.0)
    assert len(sigs) == 8
    back = next(s for s in sigs if s.direction_name == "back")
    assert back.is_off_axis is True
    assert back.activity_score > 0.3

    next_vps = select_next_exploration_viewpoints(sigs, already_inspected=["front"], top_k=2)
    assert next_vps[0]["direction_name"] == "back"

    class LocalExplorerProvider:
        name = "local_active"
        execution_location = "local"

        def __init__(self) -> None:
            self.calls = 0

        def analyze(self, task, evidence):
            self.calls += 1
            if self.calls == 1:
                return ActivePerceptionDecision(action="request_more", confidence=0.55, rationale="need rear view")
            return ActivePerceptionDecision(action="stop", confidence=0.90, judgment="rear_overtake_confirmed")

    explorer = MultiViewActiveExplorer(LocalExplorerProvider(), max_iterations=3)
    out = explorer.explore(
        candidate_id="c1",
        asset_id="a1",
        initial_evidence_refs=["front.jpg"],
        directional_signals=sigs,
    )
    assert out["result"]["status"] == "INFERRED"
    assert "back" in out["inspected_directions"]
    assert out["off_axis_discoveries"]


def test_ai006_event_phase_and_key_action_recognition():
    """AI-006: Detects late peak phase from motion curve instead of naive midpoint."""
    # Low motion 0-6s, huge spike at 7.5-8.5s, calm 9-10s
    motion_series = [
        (t * 500_000_000, 0.95 if 15 <= t <= 17 else 0.12)
        for t in range(21)
    ]
    res = recognize_event_phases(0, 10_000_000_000, motion_series=motion_series)
    assert 7_000_000_000 <= res["key_action_time_ns"] <= 9_000_000_000
    phase_names = [p.phase for p in res["phases"]]
    assert "setup" in phase_names and "peak" in phase_names
    peak = next(p for p in res["phases"] if p.phase == "peak")
    assert peak.start_ns >= 6_500_000_000


def test_ai007_intent_driven_highlight_ranking_differentiates_prompts():
    """AI-007: Same footage with different prompts produces genuinely different top highlights."""
    events = [
        {
            "event_id": "ev_jump",
            "description": "High speed ski jump off cliff",
            "subjects": ["skier"],
            "categories": ["action"],
            "six_dim_value": {"event_value": 0.9, "visual_value": 0.5, "action_value": 0.98, "emotion_value": 0.4, "information_value": 0.1, "personal_value": 0.2},
        },
        {
            "event_id": "ev_daughter",
            "description": "Daughter smiling and waving at camera",
            "subjects": ["daughter"],
            "categories": ["emotion", "memory"],
            "six_dim_value": {"event_value": 0.6, "visual_value": 0.6, "action_value": 0.15, "emotion_value": 0.96, "information_value": 0.2, "personal_value": 0.98},
        },
        {
            "event_id": "ev_hidden_eagle",
            "description": "Eagle flying behind rider unnoticed during capture",
            "subjects": ["eagle"],
            "categories": ["visual", "discovery"],
            "is_off_axis": True,
            "six_dim_value": {"event_value": 0.82, "visual_value": 0.92, "action_value": 0.35, "emotion_value": 0.55, "information_value": 0.1, "personal_value": 0.3},
        },
    ]

    r_action = rank_highlights_by_intent(events, "找最惊险的 1 个瞬间")
    r_daughter = rank_highlights_by_intent(events, "找所有有我女儿出现的精彩画面")
    r_hidden = rank_highlights_by_intent(events, "找那些我拍摄时可能没有注意到的有趣内容")

    assert len(r_action["ranked"]) == 1
    assert r_action["ranked"][0]["event_id"] == "ev_jump"
    assert r_daughter["ranked"][0]["event_id"] == "ev_daughter"
    assert r_hidden["ranked"][0]["event_id"] == "ev_hidden_eagle"
    assert parse_value_policy_from_prompt("找最适合做封面和开场的镜头").boost_cover_opener is True


def test_ai008_persistent_semantic_index_reuse_and_search(tmp_path: Path):
    """AI-008: Persistent SHA-256 semantic index reuses cached understanding & supports multimodal search."""
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"synthetic-media-bytes-v1")
    store = SemanticIndexStore(tmp_path / "semantic_index.sqlite3")

    build_calls = 0

    def _builder(_p: Path) -> dict:
        nonlocal build_calls
        build_calls += 1
        return {
            "events": [
                {
                    "event_id": "ev_smile",
                    "start_ns": 1_000_000_000,
                    "end_ns": 4_000_000_000,
                    "what_happened": "Daughter waves happily at sunset",
                    "subjects": ["daughter"],
                    "categories": ["emotion", "visual"],
                    "is_off_axis": True,
                    "six_dim_value": {"emotion_value": 0.95, "visual_value": 0.90},
                }
            ],
            "utterances": [{"utterance_id": "u1", "start_ns": 1_000_000_000, "end_ns": 3_000_000_000, "text": "Look at the sunset!"}],
            "audio_events": [{"event_id": "a1", "label": "laughter_cheer", "start_ns": 2_000_000_000, "end_ns": 3_500_000_000}],
        }

    rec1, hit1 = store.get_or_build(media, builder=_builder)
    rec2, hit2 = store.get_or_build(media, builder=_builder)
    assert hit1 is False
    assert hit2 is True
    assert build_calls == 1
    assert rec1["asset_sha256"] == rec2["asset_sha256"]

    # Multimodal search by keyword, subject, audio event & off-axis filter
    hits = store.search(query="sunset", subject="daughter", audio_label="laughter_cheer", off_axis_only=True)
    assert len(hits) == 1
    assert hits[0]["event"]["event_id"] == "ev_smile"
