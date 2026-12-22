from datetime import datetime, timezone, timedelta

import pytest

from backend.app.execution.risk_ledger import SQLitePaperRiskLedger


def utc(day, hour=0, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)


def test_ledger_persists_daily_net_pnl_and_loss_streak_across_restart(tmp_path):
    database = tmp_path / "risk.sqlite3"
    ledger = SQLitePaperRiskLedger(database)
    ledger.record_closed_trade(
        trade_id="trade-1", closed_at=utc(22, 5), gross_pnl=-120
    )
    ledger.record_closed_trade(
        trade_id="trade-2", closed_at=utc(22, 5, 5), gross_pnl=-30
    )

    recovered = SQLitePaperRiskLedger(database)
    snapshot = recovered.snapshot(as_of=utc(22, 6))
    assert snapshot.daily_realized_pnl == -150
    assert snapshot.closed_trade_count == 2
    assert snapshot.consecutive_losses == 2


def test_non_loss_resets_consecutive_loss_streak(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    ledger.record_closed_trade(trade_id="a", closed_at=utc(22, 9), gross_pnl=-10)
    ledger.record_closed_trade(trade_id="b", closed_at=utc(22, 9, 1), gross_pnl=-5)
    ledger.record_closed_trade(trade_id="c", closed_at=utc(22, 9, 2), gross_pnl=0)
    ledger.record_closed_trade(trade_id="d", closed_at=utc(22, 9, 3), gross_pnl=-2)
    assert ledger.snapshot(as_of=utc(22, 10)).consecutive_losses == 1


def test_exact_duplicate_is_idempotent_and_conflicting_reuse_rejected(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    closed = utc(22, 9)
    args = dict(trade_id="trade-1", closed_at=closed, gross_pnl=-10)
    assert ledger.record_closed_trade(**args) is True
    assert ledger.record_closed_trade(**args) is False
    with pytest.raises(ValueError, match="different outcome"):
        ledger.record_closed_trade(**{**args, "gross_pnl": -11})
    assert ledger.snapshot(as_of=utc(22, 10)).closed_trade_count == 1


@pytest.mark.parametrize(
    "trade_id,closed_at,pnl",
    [
        ("", utc(22), 1),
        ("x", datetime(2026, 12, 22), 1),
        ("x", utc(22), float("nan")),
        ("x", utc(22), True),
    ],
)
def test_ledger_rejects_invalid_outcome_data(tmp_path, trade_id, closed_at, pnl):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    with pytest.raises(ValueError):
        ledger.record_closed_trade(
            trade_id=trade_id, closed_at=closed_at, gross_pnl=pnl
        )


def test_snapshot_is_scoped_to_india_exchange_trading_day(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    ledger.record_closed_trade(
        trade_id="prior-day",
        closed_at=datetime(2026, 12, 21, 17, 59, tzinfo=timezone.utc),
        gross_pnl=-50,
    )
    ledger.record_closed_trade(
        trade_id="today",
        closed_at=datetime(2026, 12, 21, 18, 31, tzinfo=timezone.utc),
        gross_pnl=20,
    )
    snapshot = ledger.snapshot(as_of=datetime(2026, 12, 21, 19, tzinfo=timezone.utc))
    assert snapshot.daily_realized_pnl == 20
    assert snapshot.closed_trade_count == 1
    assert snapshot.consecutive_losses == 0
