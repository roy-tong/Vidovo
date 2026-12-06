def test_cost_ledger_enforces_budget_and_reports_per_hour_cost():
    import pytest
    from agent360.cost import BudgetLimits, CostLedger

    ledger = CostLedger(BudgetLimits(max_vlm_calls=1, max_tokens=100))
    ledger.record_vlm(tokens=60, usd=0.01)
    with pytest.raises(ValueError, match="VLM call budget"):
        ledger.record_vlm(tokens=1, usd=0.01)
    token_ledger = CostLedger(BudgetLimits(max_vlm_calls=2, max_tokens=100))
    with pytest.raises(ValueError, match="token budget"):
        token_ledger.record_vlm(tokens=101, usd=0.01)

    report = ledger.report(source_duration_ns=1_000_000_000_000, elapsed_seconds=12, disk_bytes=1024)
    assert report["vlm_calls"] == 1
    assert report["tokens"] == 60
    assert report["usd_per_source_hour"] == 0.036
    assert report["elapsed_seconds"] == 12
