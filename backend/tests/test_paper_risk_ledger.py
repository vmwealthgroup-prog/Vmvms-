from datetime import date, datetime, timezone, timedelta

import pytest

from backend.app.execution.risk_ledger import SQLitePaperRiskLedger


def test_ledger_persists_daily_pnl_and_loss_streak_across_restart(tmp_path):
    database = tmp_path / "risk.sqlite3"
    ledger = SQLitePaperRiskLedger(database)
    day = datetime(2026, 12, 22, 5, 0, tzinfo=timezone.utc)
    ledger.record_closed_trade("trade-1", closed_at=day, realized_pnl=-120)
    ledger.record_closed_trade(
        "trade-2", closed_at=day + timedelta(minutes=5), realized_pnl=-30
    )

    recovered = SQLitePaperRiskLedger(database)
    snapshot = recovered.snapshot(trading_date=date(2026, 12, 22))
    assert snapshot.realized_pnl == -150
    assert snapshot.closed_trades_today == 2
    assert snapshot.consecutive_losses == 2
    assert snapshot.last_closed_at.endswith("+00:00")


def test_non_loss_resets_consecutive_loss_streak(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    start = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)
    ledger.record_closed_trade("a", closed_at=start, realized_pnl=-10)
    ledger.record_closed_trade("b", closed_at=start + timedelta(minutes=1), realized_pnl=-5)
    ledger.record_closed_trade("c", closed_at=start + timedelta(minutes=2), realized_pnl=0)
    ledger.record_closed_trade("d", closed_at=start + timedelta(minutes=3), realized_pnl=-2)
    assert ledger.snapshot(trading_date=date(2026, 12, 22)).consecutive_losses == 1


def test_exact_duplicate_is_idempotent_and_conflicting_reuse_rejected(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    closed = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)
    assert ledger.record_closed_trade("trade-1", closed_at=closed, realized_pnl=-10)
    assert not ledger.record_closed_trade("trade-1", closed_at=closed, realized_pnl=-10)
    with pytest.raises(ValueError, match="different outcome"):
        ledger.record_closed_trade("trade-1", closed_at=closed, realized_pnl=-11)
    assert ledger.snapshot(trading_date=date(2026, 12, 22)).closed_trades_today == 1


@pytest.mark.parametrize(
    "trade_id,closed_at,pnl",
    [
        ("", datetime.now(timezone.utc), 1),
        ("x", datetime.now(), 1),
        ("x", datetime.now(timezone.utc), float("nan")),
        ("x", datetime.now(timezone.utc), True),
    ],
)
def test_ledger_rejects_invalid_outcome_data(tmp_path, trade_id, closed_at, pnl):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    with pytest.raises(ValueError):
        ledger.record_closed_trade(trade_id, closed_at=closed_at, realized_pnl=pnl)


def test_snapshot_is_scoped_to_india_exchange_trading_day(tmp_path):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")
    ledger.record_closed_trade(
        "prior-day",
        closed_at=datetime(2026, 12, 21, 17, 59, tzinfo=timezone.utc),
        realized_pnl=-50,
    )
    ledger.record_closed_trade(
        "today",
        closed_at=datetime(2026, 12, 21, 18, 31, tzinfo=timezone.utc),
        realized_pnl=20,
    )
    snapshot = ledger.snapshot(trading_date=date(2026, 12, 22))
    assert snapshot.realized_pnl == 20
    assert snapshot.closed_trades_today == 1
    assert snapshot.consecutive_losses == 0
