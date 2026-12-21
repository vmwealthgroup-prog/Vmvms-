from backend.app.execution.journal import SQLiteFillJournal
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.protocol import OrderSide


def test_paper_portfolio_recovers_positions_from_durable_fills(tmp_path):
    database = tmp_path / "paper-journal.sqlite3"
    first = PaperPortfolio(journal=SQLiteFillJournal(database))
    entry = first.submit("RELIANCE", OrderSide.BUY, 5)
    first.fill_order(entry.order_id, 100, quantity=2)
    first.fill_order(entry.order_id, 102, quantity=3)

    restarted = PaperPortfolio(journal=SQLiteFillJournal(database))
    position = restarted.get_position("RELIANCE")
    assert position.signed_quantity == 5
    assert position.average_price == 101.2
    assert restarted.snapshot().realized_pnl == 0
    assert restarted.snapshot().unrealized_pnl == 0


def test_journal_replays_exit_realized_pnl_after_restart(tmp_path):
    database = tmp_path / "paper-journal.sqlite3"
    portfolio = PaperPortfolio(journal=SQLiteFillJournal(database))
    entry = portfolio.submit("NIFTY", OrderSide.BUY, 50)
    portfolio.fill_order(entry.order_id, 100)
    exit_order = portfolio.submit("NIFTY", OrderSide.SELL, 20)
    portfolio.fill_order(exit_order.order_id, 110)

    recovered = PaperPortfolio(journal=SQLiteFillJournal(database))
    position = recovered.get_position("NIFTY")
    assert position.signed_quantity == 30
    assert position.realized_pnl == 200


def test_journal_is_idempotent_and_rejects_fill_id_collision(tmp_path):
    from dataclasses import replace
    import pytest
    from backend.app.execution.positions import ExecutionFill, ExecutionMode

    journal = SQLiteFillJournal(tmp_path / "fills.sqlite3")
    fill = ExecutionFill(
        fill_id="fill-1", order_id="order-1", symbol="INFY",
        side=OrderSide.BUY, quantity=2, price=1500,
        execution_mode=ExecutionMode.PAPER,
    )
    assert journal.append(fill) is True
    assert journal.append(fill) is False
    assert journal.count() == 1
    assert journal.load_fills() == [fill]
    with pytest.raises(ValueError, match="different journal data"):
        journal.append(replace(fill, price=1501))


def test_fill_journal_rejects_invalid_fill_values_before_persisting(tmp_path):
    from dataclasses import replace
    import pytest
    from backend.app.execution.positions import ExecutionFill, ExecutionMode

    journal = SQLiteFillJournal(tmp_path / "validated-fills.sqlite3")
    valid = ExecutionFill(
        fill_id="valid-1", order_id="order-1", symbol="INFY",
        side=OrderSide.BUY, quantity=2, price=1500,
        execution_mode=ExecutionMode.PAPER,
    )
    invalid_fills = [
        replace(valid, quantity=True),
        replace(valid, price=float("nan")),
        replace(valid, price=float("inf")),
        replace(valid, multiplier=0),
        replace(valid, fill_id=" "),
    ]
    for invalid in invalid_fills:
        with pytest.raises(ValueError):
            journal.append(invalid)
    assert journal.count() == 0


def test_paper_order_store_rejects_live_execution_fill(tmp_path):
    import pytest
    from backend.app.execution.journal import SQLitePaperOrderStore
    from backend.app.execution.positions import ExecutionFill, ExecutionMode

    store = SQLitePaperOrderStore(tmp_path / "paper-only.sqlite3")
    fill = ExecutionFill(
        fill_id="live-1", order_id="order-1", symbol="INFY",
        side=OrderSide.BUY, quantity=1, price=1500,
        execution_mode=ExecutionMode.LIVE,
    )
    with pytest.raises(ValueError, match="non-paper"):
        store.record_fill(object(), fill)
