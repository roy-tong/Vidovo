from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence


def append_failure_receipt(
    path: Path,
    *,
    stage: str,
    code: str,
    message: str,
    refs: Optional[Sequence[str]] = None,
) -> dict:
    """Append one visible failure record without hiding the original exception."""
    record = {
        "schema": "org.ovolab.vidovo.failure-receipt/1",
        "at": datetime.now(timezone.utc).isoformat(),
        "stage": str(stage),
        "code": str(code),
        "message": str(message)[:1000],
        "refs": list(refs or []),
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record
