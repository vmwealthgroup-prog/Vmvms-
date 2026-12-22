from datetime import datetime, timezone

import pytest

from backend.app.execution.risk_ledger import SQLitePaperRiskLedger


def utc(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_records_net_daily_pnl_and_loss_streak_after_restart(tmp_path):
    database = tmp_path / "risk.sqlite3"
    ledger = SQLitePaperRiskLedger(database)
    ledger.record_closed_trade(
        trade_id="trade-1", closed_at=utc(2026, 12, 22, 4),
        gross_pnl=-500, fees=20, other_costs=5,
    )
    ledger.record_closed_trade(
        trade_id="trade-2", closed_at=utc(2026, 12, 22, 5),
        gross_pnl=-100, fees=10,
    )

    recovered = SQLitePaperRiskLedger(database)
    state = recovered.snapshot(as_of=utc(2026, 12, 22, 8))
    assert state.daily_realized_pnl == -635
    assert state.consecutive_losses == 2
    assert state.closed_trade_count == 2


def test_india_trading_day_boundary_uses_local_midnight(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    ledger.record_closed_trade(
        trade_id="before-midnight", closed_at=utc(2026, 12, 21, 18, 29),
        gross_pnl=-10,
    )
    ledger.record_closed_trade(
        trade_id="after-midnight", closed_at=utc(2026, 12, 21, 18, 30),
        gross_pnl=25,
    )

    previous = ledger.snapshot(as_of=utc(2026, 12, 21, 18, 29))
    current = ledger.snapshot(as_of=utc(2026, 12, 21, 18, 30))
    assert previous.daily_realized_pnl == -10
    assert previous.closed_trade_count == 1
    assert current.daily_realized_pnl == 25
    assert current.closed_trade_count == 1


def test_profitable_or_flat_trade_resets_loss_streak(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    ledger.record_closed_trade(trade_id="loss-1", closed_at=utc(2026, 12, 22, 4), gross_pnl=-10)
    ledger.record_closed_trade(trade_id="loss-2", closed_at=utc(2026, 12, 22, 5), gross_pnl=-20)
    ledger.record_closed_trade(trade_id="flat", closed_at=utc(2026, 12, 22, 6), gross_pnl=2, fees=2)
    assert ledger.snapshot(as_of=utc(2026, 12, 22, 7)).consecutive_losses == 0


def test_identical_duplicate_is_idempotent_and_conflicting_reuse_rejected(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    args = dict(
        trade_id="trade-1", closed_at=utc(2026, 12, 22, 4),
        gross_pnl=100, fees=5,
    )
    assert ledger.record_closed_trade(**args) is True
    assert ledger.record_closed_trade(**args) is False
    with pytest.raises(ValueError, match="different outcome"):
        ledger.record_closed_trade(**{**args, "gross_pnl": 200})
    assert ledger.snapshot(as_of=utc(2026, 12, 22, 5)).closed_trade_count == 1


def test_invalid_amounts_and_naive_timestamps_are_rejected(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    with pytest.raises(ValueError, match="timezone-aware"):
        ledger.record_closed_trade(
            trade_id="naive", closed_at=datetime(2026, 12, 22),
            gross_pnl=10,
        )
    with pytest.raises(ValueError, match="finite"):
        ledger.record_closed_trade(
            trade_id="nan", closed_at=utc(2026, 12, 22), gross_pnl=float("nan"),
        )
    with pytest.raises(ValueError, match="non-negative"):
        ledger.record_closed_trade(
            trade_id="fees", closed_at=utc(2026, 12, 22), gross_pnl=10, fees=-1,
        )


def test_build_risk_context_uses_persisted_values(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    ledger.record_closed_trade(
        trade_id="loss", closed_at=utc(2026, 12, 22, 4), gross_pnl=-250,
    )
    context = ledger.build_risk_context(
        start_of_day_equity=100_000,
        unrealized_pnl=-50,
        open_positions=1,
        kill_switch_active=False,
        already_holding_symbol=False,
        as_of=utc(2026, 12, 22, 5),
    )
    assert context.realized_pnl == -250
    assert context.consecutive_losses == 1
    assert context.unrealized_pnl == -50
    assert context.open_positions == 1
