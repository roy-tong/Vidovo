"""Read an ``ovo.storyboard-handoff/1`` object produced by Folovo.

The reader is intentionally narrow: it validates the contract, preserves the
source approval and returns the shots. It does not infer camera motion, copy
footage or claim editorial acceptance.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA = "ovo.storyboard-handoff/1"
CONFIRMATION_SCHEMA = "folovo.approval-confirmation/1"
REQUIRED = ("schema", "handoff_id", "source", "storyboard", "shots", "approval", "boundary")


def _load_approval_secret(
    *,
    secret: Optional[bytes | str] = None,
    secret_path: Optional[str | Path] = None,
) -> Optional[bytes]:
    if secret is not None:
        raw = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
        return raw if len(raw) >= 16 else None
    path = (
        Path(secret_path).expanduser()
        if secret_path is not None
        else (
            Path(os.environ["FOLOVO_APPROVAL_SECRET"]).expanduser()
            if os.environ.get("FOLOVO_APPROVAL_SECRET")
            else Path.home() / ".folovo" / "approval-secret"
        )
    )
    if not path.is_file():
        return None
    data = path.read_bytes()
    if data.endswith(b"\n"):
        data = data[:-1]
    if data.endswith(b"\r"):
        data = data[:-1]
    return data if len(data) >= 16 else None


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def load_storyboard(
    path: str | Path,
    *,
    verify_signature: bool = True,
    secret: Optional[bytes | str] = None,
    secret_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_storyboard(
        document,
        verify_signature=verify_signature,
        secret=secret,
        secret_path=secret_path,
    )


def validate_storyboard(
    document: Dict[str, Any],
    *,
    verify_signature: bool = True,
    secret: Optional[bytes | str] = None,
    secret_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    if not isinstance(document, dict):
        raise ValueError("storyboard handoff must be an object")
    if document.get("schema") != SCHEMA:
        raise ValueError("storyboard handoff schema must be %s" % SCHEMA)
    missing = [key for key in REQUIRED if key not in document]
    if missing:
        raise ValueError("storyboard handoff missing %s" % ", ".join(missing))
    shots: List[Dict[str, Any]] = document.get("shots") or []
    if not shots:
        raise ValueError("storyboard handoff requires at least one shot")
    for index, shot in enumerate(shots, 1):
        if not isinstance(shot, dict) or not shot.get("shot_id") or not shot.get("sources"):
            raise ValueError("shot %d needs shot_id and sources" % index)

    source = document.get("source")
    if not isinstance(source, dict):
        raise ValueError("storyboard handoff source must be an object")
    approval = document.get("approval")
    if not isinstance(approval, dict):
        raise ValueError("storyboard handoff approval must be an object")
    if not approval.get("actor") or not approval.get("content_sha256"):
        raise ValueError("storyboard handoff requires a named approval and content hash")

    # Cross-field integrity: approval content hash and review_id must match source
    if str(approval.get("content_sha256") or "") != str(source.get("content_sha256") or ""):
        raise ValueError(
            "storyboard handoff approval.content_sha256 does not match source.content_sha256"
        )
    if source.get("review_id") and approval.get("review_id") != source.get("review_id"):
        raise ValueError(
            "storyboard handoff approval.review_id does not match source.review_id"
        )

    if verify_signature:
        token = str(approval.get("confirmation_token") or "").strip()
        if not token or "." not in token:
            raise ValueError(
                "storyboard handoff requires a signed approval.confirmation_token "
                "(bare actor/review_id is not verifiable human approval)"
            )
        body, signature = token.rsplit(".", 1)
        expected_sig_field = str(approval.get("approval_signature") or "").strip()
        if expected_sig_field and expected_sig_field != f"hmac-sha256:{signature}":
            raise ValueError("storyboard handoff approval_signature does not match confirmation_token")
        key = _load_approval_secret(secret=secret, secret_path=secret_path)
        if key is None:
            raise ValueError(
                "storyboard handoff signature verification failed: approval secret is unavailable"
            )
        expected_hmac = hmac.new(key, body.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected_hmac):
            raise ValueError("storyboard handoff approval confirmation signature is invalid")
        try:
            payload = json.loads(_unb64(body).decode("utf-8"))
        except Exception as exc:
            raise ValueError("storyboard handoff confirmation_token payload is invalid") from exc
        if payload.get("schema") != CONFIRMATION_SCHEMA:
            raise ValueError("storyboard handoff confirmation_token schema is invalid")
        if (
            payload.get("project_id") != source.get("project_id")
            or payload.get("draft_id") != source.get("draft_id")
            or payload.get("content_sha256") != source.get("content_sha256")
            or payload.get("actor") != approval.get("actor")
            or (approval.get("review_id") and payload.get("review_id") != approval.get("review_id"))
        ):
            raise ValueError(
                "storyboard handoff confirmation_token payload does not match source/approval metadata"
            )
    return document


def shot_payloads(document: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return the fields Vidovo's planner can consume, without inventing any."""
    payloads = []
    for shot in document.get("shots") or []:
        payloads.append({
            "shot_id": shot["shot_id"],
            "index": shot.get("index"),
            "description": shot.get("description", ""),
            "camera": dict(shot.get("camera") or {}),
            "text_blocks": list(shot.get("text_blocks") or []),
            "media": list(shot.get("media") or []),
            "sources": list(shot.get("sources") or []),
        })
    return payloads
