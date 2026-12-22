import pytest

from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.positions import PositionBook
from backend.app.execution.protocol import OrderSide


def test_pending_paper_order_does_not_create_position_until_explicit_fill():
    broker = PaperBroker()
    book = PositionBook()
    order = broker.submit("RELIANCE", OrderSide.BUY, 10, limit_price=100)
    assert order.status == "PENDING"
    assert book.get("RELIANCE").signed_quantity == 0

    fill = broker.fill_order(order.order_id, 101, quantity=4)
    position = book.apply_fill(fill)
    assert position.signed_quantity == 4
    assert position.average_price == 101
    assert broker.get_order(order.order_id).status == "PARTIALLY_FILLED"
    assert broker.get_order(order.order_id).remaining_quantity == 6


def test_partial_then_full_paper_fills_reconcile_position():
    broker = PaperBroker()
    book = PositionBook()
    order = broker.submit("NIFTY-OPTION", OrderSide.BUY, 50, limit_price=100)
    first = broker.fill_order(order.order_id, 100, quantity=20)
    second = broker.fill_order(order.order_id, 105, quantity=30)
    book.apply_fill(first)
    position = book.apply_fill(second)

    assert position.signed_quantity == 50
    assert position.average_price == 103
    assert broker.get_order(order.order_id).status == "FILLED"
    assert broker.get_order(order.order_id).remaining_quantity == 0


def test_paper_broker_rejects_overfill_and_fill_after_completion():
    broker = PaperBroker()
    order = broker.submit("RELIANCE", OrderSide.BUY, 2)
    with pytest.raises(ValueError, match="exceeds remaining"):
        broker.fill_order(order.order_id, 100, quantity=3)
    broker.fill_order(order.order_id, 100)
    with pytest.raises(ValueError, match="Terminal"):
        broker.fill_order(order.order_id, 101)


def test_paper_broker_rejects_unknown_order_and_invalid_fill_price():
    broker = PaperBroker()
    with pytest.raises(ValueError, match="Unknown"):
        broker.fill_order("missing", 100)
    order = broker.submit("RELIANCE", OrderSide.BUY, 1)
    with pytest.raises(ValueError, match="finite and positive"):
        broker.fill_order(order.order_id, float("nan"))
