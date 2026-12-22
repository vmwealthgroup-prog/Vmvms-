from datetime import datetime, timezone

import pytest

from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.protective_exits import PaperProtectiveExitManager
from backend.app.execution.protocol import OrderSide
from backend.app.market_data.models import Candle


def bar(*, open_price=100, high=101, low=99, close=100, complete=True):
    return Candle(
        symbol="RELIANCE",
        timestamp=datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc),
        open=open_price, high=high, low=low, close=close,
        volume=1000, complete=complete,
    )


def opened_long(*, quantity=4, broker=None):
    portfolio = PaperPortfolio(broker=broker)
    entry = portfolio.submit("RELIANCE", OrderSide.BUY, quantity, limit_price=100)
    portfolio.fill_order(entry.order_id, 100)
    manager = PaperProtectiveExitManager(portfolio)
    manager.register(entry.order_id, stop_price=95, target_price=110)
    return portfolio, entry, manager


def test_long_target_triggers_one_paper_exit_and_flattens_position():
    portfolio, entry, manager = opened_long()
    events = manager.process_completed_candle(
        bar(open_price=105, high=112, low=101, close=110)
    )
    assert len(events) == 1
    assert events[0]["reason"] == "TARGET"
    assert events[0]["fill_price"] == 110
    assert events[0]["execution_mode"] == "PAPER"
    assert portfolio.get_position("RELIANCE").signed_quantity == 0
    assert portfolio.snapshot().realized_pnl == 40
    assert manager.process_completed_candle(
        bar(open_price=105, high=112, low=101, close=110)
    ) == []


def test_stop_wins_when_both_levels_touch_and_gap_is_adverse():
    portfolio, _, manager = opened_long()
    events = manager.process_completed_candle(
        bar(open_price=90, high=112, low=89, close=100)
    )
    assert events[0]["reason"] == "STOP_LOSS"
    assert events[0]["fill_price"] == 90
    assert portfolio.get_position("RELIANCE").signed_quantity == 0
    assert portfolio.snapshot().realized_pnl == -40


def test_short_target_exit_is_buy_to_cover():
    portfolio = PaperPortfolio()
    entry = portfolio.submit("RELIANCE", OrderSide.SELL, 3, limit_price=100)
    portfolio.fill_order(entry.order_id, 100)
    manager = PaperProtectiveExitManager(portfolio)
    manager.register(entry.order_id, stop_price=105, target_price=90)

    events = manager.process_completed_candle(
        bar(open_price=95, high=101, low=89, close=91)
    )
    assert events[0]["reason"] == "TARGET"
    assert events[0]["fill_price"] == 90
    assert portfolio.get_position("RELIANCE").signed_quantity == 0
    assert portfolio.snapshot().realized_pnl == 30


def test_protective_exit_can_reduce_position_when_entry_kill_switch_is_active():
    broker = PaperBroker()
    portfolio, _, manager = opened_long(broker=broker)
    broker.pause_entries()
    events = manager.process_completed_candle(
        bar(open_price=109, high=111, low=100, close=110)
    )
    assert events[0]["reason"] == "TARGET"
    assert portfolio.get_position("RELIANCE").signed_quantity == 0
    with pytest.raises(ValueError, match="kill switch"):
        portfolio.submit("RELIANCE", OrderSide.BUY, 1)


def test_partial_entry_remainder_is_cancelled_before_protective_flatten():
    portfolio = PaperPortfolio()
    entry = portfolio.submit("RELIANCE", OrderSide.BUY, 5, limit_price=100)
    portfolio.fill_order(entry.order_id, 100, quantity=2)
    manager = PaperProtectiveExitManager(portfolio)
    manager.register(entry.order_id, stop_price=95, target_price=110)

    events = manager.process_completed_candle(
        bar(open_price=94, high=100, low=93, close=94)
    )
    assert events[0]["quantity"] == 2
    assert portfolio.get_position("RELIANCE").signed_quantity == 0
    assert portfolio.broker.get_order(entry.order_id).status == "CANCELLED"


def test_pending_unfilled_entry_does_not_create_protected_position():
    portfolio = PaperPortfolio()
    entry = portfolio.submit("RELIANCE", OrderSide.BUY, 2)
    manager = PaperProtectiveExitManager(portfolio)
    manager.register(entry.order_id, stop_price=95, target_price=110)
    assert manager.process_completed_candle(
        bar(open_price=100, high=115, low=90, close=105)
    ) == []
    assert portfolio.get_position("RELIANCE").signed_quantity == 0


def test_manager_rejects_incomplete_candle_and_invalid_levels():
    portfolio, entry, manager = opened_long()
    with pytest.raises(ValueError, match="completed candle"):
        manager.process_completed_candle(bar(complete=False))
    with pytest.raises(ValueError, match="Long protection"):
        manager.register(entry.order_id, stop_price=111, target_price=110)


def test_portfolio_exit_api_is_reduce_only():
    portfolio, _, _ = opened_long()
    with pytest.raises(ValueError, match="reduce"):
        portfolio.submit_exit("RELIANCE", OrderSide.BUY, 1)
    with pytest.raises(ValueError, match="exceed"):
        portfolio.submit_exit("RELIANCE", OrderSide.SELL, 5)


def test_protective_plan_survives_restart_and_exit_is_not_repeated(tmp_path):
    from backend.app.execution.journal import SQLitePaperOrderStore

    database = tmp_path / "paper-protection.sqlite3"
    first = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    entry = first.submit("RELIANCE", OrderSide.BUY, 4, limit_price=100)
    first.fill_order(entry.order_id, 100)
    first_manager = PaperProtectiveExitManager(first)
    first_manager.register(entry.order_id, stop_price=95, target_price=110)

    recovered = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    recovered_manager = PaperProtectiveExitManager(recovered)
    events = recovered_manager.process_completed_candle(
        bar(open_price=109, high=111, low=101, close=110)
    )
    assert len(events) == 1
    assert events[0]["reason"] == "TARGET"
    assert recovered.get_position("RELIANCE").signed_quantity == 0
    assert recovered.snapshot().realized_pnl == 40

    restarted_again = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    restarted_manager = PaperProtectiveExitManager(restarted_again)
    assert restarted_manager.process_completed_candle(
        bar(open_price=109, high=111, low=101, close=110)
    ) == []
    assert restarted_again.snapshot().realized_pnl == 40
