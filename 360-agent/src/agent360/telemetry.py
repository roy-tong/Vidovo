"""Thin Vidovo adapter over ``ovo_telemetry.product.ProductTelemetry`` (T2-2)."""
from __future__ import annotations

from contextlib import contextmanager

from . import __version__


def _load_factory():
    try:
        from ovo_telemetry.product import ProductTelemetry
        return ProductTelemetry
    except ImportError:
        import sys
        from pathlib import Path
        for parent in Path(__file__).resolve().parents:
            for name in ("ovo-lab", "ovo-acceptance"):
                candidate = parent / name
                if (candidate / "ovo_telemetry" / "product.py").is_file():
                    sys.path.insert(0, str(candidate))
                    from ovo_telemetry.product import ProductTelemetry
                    return ProductTelemetry
        return None


_FACTORY = _load_factory()

if _FACTORY is not None:
    _TELEMETRY = _FACTORY('vidovo', version=__version__, env_prefix='VIDOVO')
    globals().update(_TELEMETRY.exports())
else:  # standalone Vidovo without ovo-lab: stay fail-soft
    def set_entrypoint(name): return None
    def version(): return __version__
    def client(): return None
    def note_host(client_info): return None
    def emit(event_type, **kwargs): return {"recorded": False, "reason": "ovo_telemetry not importable"}
    @contextmanager
    def bind(task_id=None, run_id=None, scenario_id=None, capability_id=None): yield
    @contextmanager
    def attempt(attempt_id=None): yield attempt_id
    @contextmanager
    def span(name, *, emit=True): yield
    def new_attempt_id():
        import uuid
        return "att_" + uuid.uuid4().hex[:24]
    def flush(timeout: float = 0.5): return {"uploaded": 0, "reason": "ovo_telemetry not importable"}
    def safe_id(value): return None
