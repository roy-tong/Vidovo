from __future__ import annotations

from agent360.edit_journal import ShotPlanJournal


def test_journal_records_and_undoes_plan_revisions(tmp_path):
    journal = ShotPlanJournal(tmp_path / "shot_plan.jsonl")
    first = {"shot_id": "s1", "keyframes": [{"t": 0, "yaw": 0}]}
    second = {"shot_id": "s1", "keyframes": [{"t": 0, "yaw": 0}, {"t": 1, "yaw": 10}]}
    r1 = journal.record(first, actor="qa", reason="initial")
    r2 = journal.record(second, actor="qa", reason="adjust yaw")
    assert r1["revision"] == 1 and r2["revision"] == 2
    assert journal.latest() == second
    assert journal.previous() == first
    restored = journal.undo(actor="qa", reason="revert")
    assert restored == first
    assert journal.latest() == first
    assert len(journal.revisions()) == 3


def test_journal_returns_none_when_there_is_no_previous_plan(tmp_path):
    journal = ShotPlanJournal(tmp_path / "shot_plan.jsonl")
    assert journal.latest() is None
    assert journal.previous() is None
    assert journal.undo() is None
