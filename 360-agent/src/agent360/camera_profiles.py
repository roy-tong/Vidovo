"""Persist explicitly learned camera preferences as named local profiles.

A profile is a user-owned preference record, not a quality verdict or an
automatic learning store. ``learn-camera`` only proposes it from jobs the user
already reviewed; saving is a separate, named action.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from agent360.editorial import CAMERA_ACTIONS

SCHEMA = "vidovo.camera-profile/1"
STORE_SCHEMA = "vidovo.camera-profiles/1"
ACTIONS = CAMERA_ACTIONS
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")


def _root() -> Path:
    return Path(os.environ.get("VIDOVO_HOME", str(Path.home() / ".vidovo"))).expanduser()


def _path() -> Path:
    return _root() / "camera-profiles.json"


def _read() -> Dict[str, Any]:
    path = _path()
    if not path.is_file():
        return {"schema": STORE_SCHEMA, "profiles": {}}
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema") != STORE_SCHEMA or not isinstance(document.get("profiles"), dict):
        raise ValueError("camera profile store is invalid: %s" % path)
    return document


def _validate_profile(document: Any) -> Dict[str, Any]:
    if not isinstance(document, dict):
        raise ValueError("camera profile must be an object")
    if document.get("schema") != SCHEMA:
        raise ValueError("camera profile schema must be %s" % SCHEMA)
    if not isinstance(document.get("owner"), str) or not document["owner"].strip():
        raise ValueError("camera profile needs a named owner")
    action = document.get("camera_action")
    if action not in ACTIONS:
        raise ValueError("camera profile action must be one of %s" % ", ".join(ACTIONS))
    if not isinstance(document.get("examples"), list):
        raise ValueError("camera profile examples must be a list")
    if not isinstance(document.get("source_jobs"), list) or not document["source_jobs"]:
        raise ValueError("camera profile needs the reviewed source jobs")
    return document


def _write(store: Dict[str, Any]) -> Path:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     prefix=".camera-profiles-", delete=False) as stream:
        json.dump(store, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        temporary = Path(stream.name)
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    temporary.replace(path)
    return path


def save(name: str, document: Dict[str, Any], *, force: bool = False) -> Path:
    name = str(name or "").strip()
    if not NAME_RE.fullmatch(name):
        raise ValueError("profile name must be 2-64 letters, digits, dots, dashes or underscores")
    store = _read()
    existing = store["profiles"].get(name)
    if existing is not None and not force:
        raise ValueError("camera profile %r already exists; use --force to replace it" % name)
    profile = _validate_profile({**document, "schema": SCHEMA, "name": name})
    now = datetime.now(timezone.utc).isoformat()
    profile["created_at"] = (
        (existing or {}).get("created_at") or profile.get("created_at") or now
    )
    profile["updated_at"] = now
    store["profiles"][name] = profile
    return _write(store)


def delete(name: str) -> Path:
    name = str(name or "").strip()
    if not NAME_RE.fullmatch(name):
        raise ValueError("profile name must be 2-64 letters, digits, dots, dashes or underscores")
    store = _read()
    if name not in store["profiles"]:
        raise ValueError("unknown camera profile %r" % name)
    del store["profiles"][name]
    return _write(store)


def list_all() -> Dict[str, Any]:
    store = _read()
    return {"schema": STORE_SCHEMA, "profiles": {
        name: {"owner": profile.get("owner"), "camera_action": profile.get("camera_action"),
               "created_at": profile.get("created_at"),
               "updated_at": profile.get("updated_at")}
        for name, profile in sorted(store["profiles"].items())
    }, "path": str(_path())}


def resolve(name_or_path: str) -> Dict[str, Any]:
    text = str(name_or_path or "").strip()
    if not text:
        raise ValueError("camera profile reference is required")
    candidate = Path(text).expanduser()
    if candidate.is_file():
        document = json.loads(candidate.read_text(encoding="utf-8"))
    else:
        if not NAME_RE.fullmatch(text):
            raise ValueError("camera profile %r is neither a saved profile nor a JSON file" % text)
        store = _read()
        document = store["profiles"].get(text)
        if document is None:
            raise ValueError("unknown camera profile %r" % text)
    return _validate_profile(document)


def from_learning(result: Dict[str, Any], job_ids: list[str]) -> Dict[str, Any]:
    action = result.get("camera_action")
    if action not in ACTIONS:
        raise ValueError("learning did not produce a stable camera preference; nothing to save")
    owner = str(result.get("owner") or "").strip()
    if not owner:
        raise ValueError("learning result needs a named owner")
    return {
        "schema": SCHEMA, "owner": owner, "camera_action": action,
        "examples": result.get("examples") or [], "source_jobs": list(dict.fromkeys(job_ids)),
    }
