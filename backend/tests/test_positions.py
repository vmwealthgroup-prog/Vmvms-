import pytest

from backend.app.execution.positions import (
    ExecutionFill, ExecutionMode, PositionBook,
)
from backend.app.execution.protocol import OrderSide


def fill(fill_id, side, quantity, price, *, symbol="RELIANCE", mode=ExecutionMode.PAPER, multiplier=1.0):
    return ExecutionFill(fill_id, f"order-{fill_id}", symbol, side, quantity, price, mode, multiplier)


def test_buy_adds_and_updates_weighted_average():
    book = PositionBook()
    book.apply_fill(fill("f1", OrderSide.BUY, 10, 100))
    position = book.apply_fill(fill("f2", OrderSide.BUY, 10, 110))
    assert position.signed_quantity == 20
    assert position.average_price == 105
    assert position.realized_pnl == 0


def test_partial_sell_realizes_pnl_and_retains_average_cost():
    book = PositionBook()
    book.apply_fill(fill("f1", OrderSide.BUY, 10, 100))
    position = book.apply_fill(fill("f2", OrderSide.SELL, 4, 120))
    assert position.signed_quantity == 6
    assert position.average_price == 100
    assert position.realized_pnl == 80


def test_full_close_and_reversal_are_accounted_for():
    book = PositionBook()
    book.apply_fill(fill("f1", OrderSide.BUY, 5, 100))
    flat = book.apply_fill(fill("f2", OrderSide.SELL, 5, 110))
    assert flat.signed_quantity == 0
    assert flat.realized_pnl == 50
    short = book.apply_fill(fill("f3", OrderSide.SELL, 3, 105))
    assert short.signed_quantity == -3
    assert short.average_price == 105
    assert short.realized_pnl == 50


def test_duplicate_fill_is_idempotent():
    book = PositionBook()
    event = fill("f1", OrderSide.BUY, 2, 100)
    first = book.apply_fill(event)
    assert book.apply_fill(event) == first
    assert book.get("RELIANCE").signed_quantity == 2


def test_paper_and_live_positions_are_separate():
    book = PositionBook()
    book.apply_fill(fill("p1", OrderSide.BUY, 1, 100))
    book.apply_fill(fill("l1", OrderSide.BUY, 2, 200, mode=ExecutionMode.LIVE))
    assert book.get("RELIANCE", ExecutionMode.PAPER).signed_quantity == 1
    assert book.get("RELIANCE", ExecutionMode.LIVE).signed_quantity == 2
    assert book.snapshot(ExecutionMode.PAPER).realized_pnl == 0


def test_mark_to_market_and_multiplier():
    book = PositionBook()
    book.apply_fill(fill("f1", OrderSide.BUY, 2, 100, multiplier=25))
    position = book.mark("RELIANCE", 104)
    assert position.unrealized_pnl == 200
    snapshot = book.snapshot()
    assert snapshot.total_pnl == 200


@pytest.mark.parametrize("quantity,price,multiplier", [(0, 100, 1), (1, 0, 1), (1, float("nan"), 1), (1, 100, 0)])
def test_rejects_invalid_fill_values(quantity, price, multiplier):
    book = PositionBook()
    with pytest.raises(ValueError):
        book.apply_fill(fill("bad", OrderSide.BUY, quantity, price, multiplier=multiplier))


def test_rejects_multiplier_change_while_open():
    book = PositionBook()
    book.apply_fill(fill("f1", OrderSide.BUY, 1, 100, multiplier=25))
    with pytest.raises(ValueError, match="multiplier"):
        book.apply_fill(fill("f2", OrderSide.BUY, 1, 101, multiplier=1))
