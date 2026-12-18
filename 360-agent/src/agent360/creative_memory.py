"""AG-004: Personal Creative Memory (7-Domain Long-Term Memory Isolated from Task Overrides).

Upgrades Vidovo's local Camera Profile into a 7-domain Personal Creative Memory:
1. people_memory (explicitly user-authorized family/friends/important subjects ONLY)
2. content_preferences (action / scenery / emotion / documentary affinities)
3. cinematography_preferences (shot scale, FOV, composition, motion amplitude)
4. editing_preferences (pace, shot length, transition style)
5. audio_preferences (original audio / ambient / music balance)
6. task_history (past tasks & explicit revision outcomes)
7. negative_preferences (EXPLICITLY disliked effects/styles — NEVER inferred merely because
   a shot was not picked in one task!)

Strictly separates three layers:
- objective_quality (stored per asset/shot, never overwritten by preferences)
- long_term_memory (persistent across tasks, updated only via explicit user preference/signal)
- task_override (scoped strictly to one task_id, never mutates long_term_memory)
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from agent360.runtime import default_runtime_root

CREATIVE_MEMORY_SCHEMA = "vidovo.personal-creative-memory/1"


class PersonalCreativeMemoryStore:
    """Durable local Personal Creative Memory enforcing strict layer separation."""

    def __init__(self, root: Optional[Path] = None) -> None:
        base = Path(root) if root is not None else default_runtime_root()
        self.path = base.expanduser().resolve() / "personal_creative_memory.json"

    def _empty(self) -> dict[str, Any]:
        return {
            "schema": CREATIVE_MEMORY_SCHEMA,
            "revision": 0,
            "updated_at": "",
            "long_term_memory": {
                "people_memory": {},
                "content_preferences": {},
                "cinematography_preferences": {},
                "editing_preferences": {},
                "audio_preferences": {},
                "task_history": [],
                "negative_preferences": [],
            },
            "task_overrides": {},
            "objective_quality_records": {},
            "preference_events": [],
        }

    def load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return self._empty()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return self._empty()
        if not isinstance(data, dict) or data.get("schema") != CREATIVE_MEMORY_SCHEMA:
            return self._empty()
        return data

    def _save(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload["revision"] = int(payload.get("revision") or 0) + 1
        payload["updated_at"] = datetime.now(timezone.utc).isoformat()
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def register_authorized_person(
        self,
        person_id: str,
        *,
        display_name: str,
        relationship: str = "family",
        user_authorized: bool = False,
    ) -> dict[str, Any]:
        """Store a person in people_memory ONLY when user_authorized=True."""
        if not user_authorized:
            raise ValueError("people_memory requires explicit user_authorized=True")
        data = self.load()
        entry = {
            "person_id": person_id.strip(),
            "display_name": display_name.strip(),
            "relationship": relationship.strip(),
            "user_authorized": True,
            "registered_at": datetime.now(timezone.utc).isoformat(),
        }
        data["long_term_memory"]["people_memory"][entry["person_id"]] = entry
        self._save(data)
        return entry

    def update_domain_preferences(
        self,
        domain: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        valid = {
            "content_preferences",
            "cinematography_preferences",
            "editing_preferences",
            "audio_preferences",
        }
        if domain not in valid:
            raise ValueError(f"invalid preference domain: {domain!r}; expected one of {sorted(valid)}")
        data = self.load()
        data["long_term_memory"][domain].update(updates)
        data.setdefault("preference_events", []).append(
            {
                "action": "update",
                "domain": domain,
                "keys": sorted(updates),
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self._save(data)
        return data["long_term_memory"][domain]

    def remove_domain_preference(self, domain: str, key: str) -> bool:
        valid = {"content_preferences", "cinematography_preferences", "editing_preferences", "audio_preferences"}
        if domain not in valid:
            raise ValueError(f"invalid preference domain: {domain!r}")
        data = self.load()
        removed = data["long_term_memory"][domain].pop(key, None) is not None
        if removed:
            data.setdefault("preference_events", []).append(
                {
                    "action": "remove",
                    "domain": domain,
                    "keys": [key],
                    "recorded_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            self._save(data)
        return removed

    def delete_authorized_person(self, person_id: str) -> bool:
        data = self.load()
        removed = data["long_term_memory"]["people_memory"].pop(person_id, None) is not None
        if removed:
            self._save(data)
        return removed

    def clear_task_override(self, task_id: str) -> bool:
        data = self.load()
        removed = data["task_overrides"].pop(task_id, None) is not None
        if removed:
            self._save(data)
        return removed

    def record_shot_decision(
        self,
        *,
        task_id: str,
        shot_id: str,
        selected: bool,
        objective_quality_score: float,
        explicit_long_term_dislike: bool = False,
        dislike_tag: Optional[str] = None,
    ) -> dict[str, Any]:
        """Record a shot decision while keeping objective quality separate and NEVER inferring
        negative_preferences merely because a shot was unselected in one edit."""
        data = self.load()
        data["objective_quality_records"][shot_id] = {
            "shot_id": shot_id,
            "objective_quality": round(float(objective_quality_score), 4),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        added_negative = False
        if (not selected) and explicit_long_term_dislike and dislike_tag:
            tag = dislike_tag.strip()
            if tag and tag not in data["long_term_memory"]["negative_preferences"]:
                data["long_term_memory"]["negative_preferences"].append(tag)
                added_negative = True
        data["long_term_memory"]["task_history"].append(
            {
                "task_id": task_id,
                "shot_id": shot_id,
                "selected": bool(selected),
                "explicit_long_term_dislike": bool(explicit_long_term_dislike),
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self._save(data)
        return {
            "shot_id": shot_id,
            "objective_quality_preserved": True,
            "added_to_negative_preferences": added_negative,
        }

    def set_task_override(self, task_id: str, overrides: dict[str, Any]) -> dict[str, Any]:
        """Set one-off task requirements without mutating long_term_memory."""
        data = self.load()
        data["task_overrides"][task_id.strip()] = {
            "overrides": dict(overrides),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._save(data)
        return data["task_overrides"][task_id.strip()]

    def resolve_effective_profile(self, task_id: Optional[str] = None) -> dict[str, Any]:
        """Merge long_term_memory with optional single-task overrides for execution only."""
        data = self.load()
        lt = data["long_term_memory"]
        overrides = (data["task_overrides"].get(task_id.strip()) or {}).get("overrides", {}) if task_id else {}
        return {
            "long_term_memory": lt,
            "task_override": overrides,
            "effective_content": {**lt["content_preferences"], **overrides.get("content", {})},
            "effective_cinematography": {**lt["cinematography_preferences"], **overrides.get("cinematography", {})},
            "effective_editing": {**lt["editing_preferences"], **overrides.get("editing", {})},
            "effective_audio": {**lt["audio_preferences"], **overrides.get("audio", {})},
            "preference_provenance": {
                domain: {
                    key: ("task_override" if key in overrides.get(override_key, {}) else "long_term_memory")
                    for key in set(lt[domain]).union(overrides.get(override_key, {}))
                }
                for domain, override_key in (
                    ("content_preferences", "content"),
                    ("cinematography_preferences", "cinematography"),
                    ("editing_preferences", "editing"),
                    ("audio_preferences", "audio"),
                )
            },
            "preference_events": list(data.get("preference_events") or []),
            "negative_preferences": list(lt["negative_preferences"]),
        }
