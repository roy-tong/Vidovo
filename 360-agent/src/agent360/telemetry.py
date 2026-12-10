"""Optional Vidovo adapter for the shared OVO telemetry client.

Job manifests and runner files remain authoritative. This module projects job
state transitions and recovery actions; it never turns DELIVERED into user
acceptance and never marks a checked result as verified quality.
"""
from __future__ import annotations

import atexit
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional

PRODUCT = "vidovo"
_ENTRYPOINT = "cli"
_CLIENT: Optional[Any] = None
_MODULE: Optional[Any] = None
_RESOLVED = False
_HOST_SOURCE = "none"


def set_entrypoint(name: str) -> None:
    global _ENTRYPOINT
    _ENTRYPOINT = name if name in ("cli", "mcp", "skill", "http", "job", "sdk") else "cli"


def version() -> str:
    env = os.environ.get("OVO_PRODUCT_VERSION")
    if env:
        return env
    try:
        from . import __version__
        return str(__version__)
    except Exception:
        return "0.0.0"


def _load():
    global _MODULE, _RESOLVED
    if _RESOLVED:
        return _MODULE
    _RESOLVED = True
    try:
        import ovo_telemetry as module  # type: ignore
        _MODULE = module
        return module
    except ImportError:
        pass
    roots = []
    env = os.environ.get("OVO_LAB_HOME") or os.environ.get("OVO_ACCEPTANCE_HOME")
    if env:
        roots.append(Path(env).expanduser())
    for parent in Path(__file__).resolve().parents:
        for name in ("ovo-lab", "ovo-acceptance"):
            candidate = parent / name
            if (candidate / "ovo_telemetry" / "client.py").is_file():
                roots.append(candidate)
    for root in roots:
        text = str(root)
        added = text not in sys.path
        if added:
            sys.path.insert(0, text)
        try:
            import ovo_telemetry as module  # type: ignore
            _MODULE = module
            return module
        except ImportError:
            if added and text in sys.path:
                sys.path.remove(text)
    return None


def client():
    global _CLIENT
    if _CLIENT is not None:
        return _CLIENT
    module = _load()
    if module is None:
        return None
    try:
        _CLIENT = module.TelemetryClient(
            PRODUCT, version(), entrypoint=_ENTRYPOINT,
            transport_kind=os.environ.get("OVO_TELEMETRY_TRANSPORT", "local"),
            host=os.environ.get("OVO_HOST", ""),
            host_version=os.environ.get("OVO_HOST_VERSION", ""),
            host_identity_source=(_HOST_SOURCE if _HOST_SOURCE != "none"
                                  else ("environment" if os.environ.get("OVO_HOST") else "none")),
            auto_flush=True,
        )
    except Exception:
        _CLIENT = None
    return _CLIENT



def note_host(client_info) -> None:
    """Record an MCP client declaration; never treat it as authentication."""
    global _HOST_SOURCE
    try:
        info = client_info if isinstance(client_info, dict) else {}
        name = str(info.get("name") or "").strip()
        version = str(info.get("version") or "").strip()
        if not name:
            return
        _HOST_SOURCE = "mcp_client_info"
        os.environ.setdefault("OVO_HOST", name)
        if version:
            os.environ.setdefault("OVO_HOST_VERSION", version)
        current = _CLIENT
        if current is not None:
            current.configure_runtime(host=name, host_version=version or "unknown",
                                      host_identity_source="mcp_client_info",
                                      host_identity_strength="declared")
    except Exception:
        pass

def emit(event_type: str, **kwargs) -> Dict[str, Any]:
    try:
        current = client()
        if current is None:
            return {"recorded": False, "reason": "ovo_telemetry not importable"}
        return current.record(event_type, **kwargs)
    except Exception as error:  # fail-open
        return {"recorded": False, "reason": "telemetry_error",
                "detail": "%s: %s" % (type(error).__name__, str(error)[:120])}


@contextmanager
def bind(task_id=None, run_id=None, scenario_id=None, capability_id=None):
    current = client()
    if current is None:
        yield
        return
    with current.task(task_id, run_id=run_id, scenario_id=scenario_id,
                      capability_id=capability_id):
        yield




@contextmanager
def attempt(attempt_id=None):
    bind_attempt = getattr(client(), "attempt", None)
    if bind_attempt is None:
        yield attempt_id
        return
    with bind_attempt(attempt_id) as value:
        yield value


def new_attempt_id() -> str:
    import uuid
    return "att_" + uuid.uuid4().hex[:24]


@contextmanager
def span(name: str, *, emit: bool = True):
    current = client()
    if current is None:
        yield
        return
    with current.span(name, emit=emit):
        yield


def _flush_on_exit() -> None:
    try:
        current = client()
        if current is not None:
            current.shutdown(flush_timeout=0.5)
    except Exception:
        pass


atexit.register(_flush_on_exit)

def flush(timeout: float = 0.5) -> Dict[str, Any]:
    current = client()
    if current is None:
        return {"uploaded": 0, "reason": "ovo_telemetry not importable"}
    return current.flush(timeout=timeout)


def safe_id(value) -> Optional[str]:
    text = str(value or "").strip()
    return text if text and len(text) <= 96 and all(
        char.isalnum() or char in "._:-" for char in text) else None
