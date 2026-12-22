from datetime import datetime, timezone

import pytest

from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.paper_risk_context import PaperRiskContextProvider
from backend.app.execution.positions import ExecutionFill, PositionBook
from backend.app.execution.protocol import OrderSide
from backend.app.execution.risk_ledger import SQLitePaperRiskLedger


def test_provider_builds_context_from_saved_ledger_and_open_positions(tmp_path):
    database = tmp_path / "paper.sqlite3"
    ledger = SQLitePaperRiskLedger(database)
    ledger.record_closed_trade(
        trade_id="loss-1",
        closed_at=datetime(2026, 12, 22, 4, 0, tzinfo=timezone.utc),
        gross_pnl=-300,
    )

    book = PositionBook()
    book.apply_fill(ExecutionFill(
        fill_id="fill-1", order_id="order-1", symbol="RELIANCE",
        side=OrderSide.BUY, quantity=2, price=100,
    ))
    portfolio = PaperPortfolio(broker=PaperBroker(), book=book)
    provider = PaperRiskContextProvider(
        risk_ledger=ledger, portfolio=portfolio, start_of_day_equity=100000,
    )

    context = provider.build(
        symbol="reliance",
        as_of=datetime(2026, 12, 22, 5, 0, tzinfo=timezone.utc),
    )
    assert context.start_of_day_equity == 100000
    assert context.realized_pnl == -300
    assert context.consecutive_losses == 1
    assert context.open_positions == 1
    assert context.already_holding_symbol is True
    assert context.kill_switch_active is False


def test_provider_reads_kill_switch_from_paper_broker(tmp_path):
    portfolio = PaperPortfolio(broker=PaperBroker())
    portfolio.broker.pause_entries()
    provider = PaperRiskContextProvider(
        risk_ledger=SQLitePaperRiskLedger(tmp_path / "risk.sqlite3"),
        portfolio=portfolio,
        start_of_day_equity=100000,
    )
    context = provider.build(symbol="NIFTY")
    assert context.kill_switch_active is True


@pytest.mark.parametrize("equity", [0, -1, float("nan"), True, None])
def test_provider_rejects_untrusted_or_invalid_starting_equity(tmp_path, equity):
    with pytest.raises(ValueError, match="equity"):
        PaperRiskContextProvider(
            risk_ledger=SQLitePaperRiskLedger(tmp_path / "risk.sqlite3"),
            portfolio=PaperPortfolio(),
            start_of_day_equity=equity,
        )


def test_provider_fails_closed_when_ledger_cannot_be_read(tmp_path, monkeypatch):
    ledger = SQLitePaperRiskLedger(tmp_path / "risk.sqlite3")

    def unavailable(**_kwargs):
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr(ledger, "build_risk_context", unavailable)
    provider = PaperRiskContextProvider(
        risk_ledger=ledger,
        portfolio=PaperPortfolio(),
        start_of_day_equity=100000,
    )
    with pytest.raises(RuntimeError, match="ledger unavailable"):
        provider.build(symbol="NIFTY")
