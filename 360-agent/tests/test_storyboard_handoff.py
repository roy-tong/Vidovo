from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent360.storyboard import SCHEMA, load_storyboard, shot_payloads, validate_storyboard

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "ovo-lab" / "examples" / "storyboard-handoff.json"


def test_reads_the_folovo_handoff_fixture():
    if not EXAMPLE.is_file():
        pytest.skip("ovo-lab storyboard fixture not present")
    document = load_storyboard(EXAMPLE)
    assert document["schema"] == SCHEMA
    assert document["approval"]["actor"]
    payloads = shot_payloads(document)
    assert len(payloads) == len(document["shots"])
    assert payloads[0]["shot_id"] == document["shots"][0]["shot_id"]


def test_rejects_a_handoff_without_approval():
    if not EXAMPLE.is_file():
        pytest.skip("ovo-lab storyboard fixture not present")
    document = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    document.pop("approval")
    with pytest.raises(ValueError, match="approval"):
        validate_storyboard(document)
