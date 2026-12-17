"""AI-008: Persistent Semantic Index & Multimodal Search Store.

Persists L0-L6 understanding results (subject tracks, utterances, audio events, semantic events,
6-dim value scores, off-axis viewpoint observations) keyed by media SHA-256 so subsequent edits,
revisions, Discovery 2.0 queries, and visual/audio search reuse existing understanding with zero
redundant recomputation.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from uep.project import sha256_file

SEMANTIC_INDEX_SCHEMA = "vidovo.semantic-index/1"
INDEX_SCHEMA_VERSION = "1"


class SemanticIndexStore:
    """SQLite-backed persistent multimodal semantic index keyed by media content SHA-256."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS asset_semantics (
                    asset_sha256 TEXT NOT NULL,
                    schema_version TEXT NOT NULL,
                    asset_id TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (asset_sha256, schema_version)
                )
                """
            )
            conn.commit()

    def put(
        self,
        *,
        asset_sha256: str,
        asset_id: str,
        source_path: str | Path,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        record = {
            "schema": SEMANTIC_INDEX_SCHEMA,
            "asset_sha256": asset_sha256,
            "asset_id": asset_id,
            "source_path": str(source_path),
            "updated_at": now,
            "tracks": list(payload.get("tracks") or []),
            "utterances": list(payload.get("utterances") or []),
            "audio_events": list(payload.get("audio_events") or []),
            "events": list(payload.get("events") or []),
            "viewpoints": list(payload.get("viewpoints") or []),
            "metadata": dict(payload.get("metadata") or {}),
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO asset_semantics (asset_sha256, schema_version, asset_id, source_path, updated_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(asset_sha256, schema_version) DO UPDATE SET
                    asset_id = excluded.asset_id,
                    source_path = excluded.source_path,
                    updated_at = excluded.updated_at,
                    payload_json = excluded.payload_json
                """,
                (asset_sha256, INDEX_SCHEMA_VERSION, asset_id, str(source_path), now, json.dumps(record, ensure_ascii=False)),
            )
            conn.commit()
        return record

    def get(self, asset_sha256: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM asset_semantics WHERE asset_sha256 = ? AND schema_version = ?",
                (asset_sha256, INDEX_SCHEMA_VERSION),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["payload_json"])

    def get_or_build(
        self,
        media_path: Path,
        *,
        asset_id: Optional[str] = None,
        builder: Callable[[Path], dict[str, Any]],
        force_rebuild: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        """Return ``(record, cache_hit)``; avoids re-running perception when media hash is indexed."""
        resolved = Path(media_path).resolve()
        digest = sha256_file(resolved)
        if not force_rebuild:
            cached = self.get(digest)
            if cached is not None:
                return cached, True
        payload = builder(resolved)
        stored = self.put(
            asset_sha256=digest,
            asset_id=asset_id or resolved.stem,
            source_path=resolved,
            payload=payload,
        )
        return stored, False

    def list_assets(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT asset_sha256, asset_id, source_path, updated_at FROM asset_semantics WHERE schema_version = ? ORDER BY updated_at DESC",
                (INDEX_SCHEMA_VERSION,),
            ).fetchall()
        return [dict(r) for r in rows]

    def search(
        self,
        *,
        query: str = "",
        subject: Optional[str] = None,
        category: Optional[str] = None,
        audio_label: Optional[str] = None,
        min_dimension_value: Optional[tuple[str, float]] = None,
        off_axis_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Multimodal search across all indexed events, utterances, subjects, and audio events."""
        tokens = [t.strip().lower() for t in query.split() if t.strip()]
        hits: list[dict[str, Any]] = []

        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM asset_semantics WHERE schema_version = ?",
                (INDEX_SCHEMA_VERSION,),
            ).fetchall()

        for row in rows:
            rec = json.loads(row["payload_json"])
            asset_id = rec["asset_id"]
            source_path = rec["source_path"]
            utterances = rec.get("utterances") or []
            audio_events = rec.get("audio_events") or []

            for ev in rec.get("events") or []:
                if off_axis_only and not (ev.get("is_off_axis") or ev.get("hidden_moment")):
                    continue
                if subject:
                    subjs = " ".join(str(s) for s in (ev.get("subjects") or ev.get("subject_ids") or ())).lower()
                    desc = str(ev.get("what_happened") or ev.get("description") or "").lower()
                    if subject.lower() not in subjs and subject.lower() not in desc:
                        continue
                if category:
                    cats = {str(c).lower() for c in (ev.get("categories") or ())}
                    if category.lower() not in cats:
                        continue
                if min_dimension_value is not None:
                    dim_key, threshold = min_dimension_value
                    dims = ev.get("six_dim_value") or {}
                    if float(dims.get(dim_key, 0.0)) < threshold:
                        continue
                if audio_label:
                    ev_s = int(ev.get("start_ns", 0))
                    ev_e = int(ev.get("end_ns", 0))
                    has_aud = any(
                        a.get("label") == audio_label and int(a.get("end_ns", 0)) >= ev_s and int(a.get("start_ns", 0)) <= ev_e
                        for a in audio_events
                    )
                    if not has_aud:
                        continue
                if tokens:
                    ev_s = int(ev.get("start_ns", 0))
                    ev_e = int(ev.get("end_ns", 0))
                    utt_text = " ".join(
                        str(u.get("text", ""))
                        for u in utterances
                        if int(u.get("end_ns", 0)) >= ev_s and int(u.get("start_ns", 0)) <= ev_e
                    )
                    hay = " ".join(
                        [
                            str(ev.get("what_happened") or ""),
                            str(ev.get("description") or ""),
                            str(ev.get("event_type") or ""),
                            " ".join(str(s) for s in (ev.get("subjects") or ev.get("subject_ids") or ())),
                            " ".join(str(c) for c in (ev.get("categories") or ())),
                            utt_text,
                        ]
                    ).lower()
                    if not any(tok in hay for tok in tokens):
                        continue

                hits.append(
                    {
                        "asset_id": asset_id,
                        "asset_sha256": rec["asset_sha256"],
                        "source_path": source_path,
                        "event": ev,
                    }
                )
        return hits
