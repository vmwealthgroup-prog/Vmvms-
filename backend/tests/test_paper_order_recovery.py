import pytest

from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.protocol import OrderSide


def test_pending_and_partially_filled_orders_restore_after_restart(tmp_path):
    database = tmp_path / "paper-state.sqlite3"
    first_store = SQLitePaperOrderStore(database)
    first = PaperPortfolio(order_store=first_store)

    pending = first.submit("INFY", OrderSide.BUY, 10, limit_price=1500)
    partial = first.submit("RELIANCE", OrderSide.BUY, 8)
    first.fill_order(partial.order_id, 2500, quantity=3)

    restarted = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    orders = {order.order_id: order for order in restarted.list_orders()}

    assert orders[pending.order_id].status == "PENDING"
    assert orders[pending.order_id].filled_quantity == 0
    assert orders[partial.order_id].status == "PARTIALLY_FILLED"
    assert orders[partial.order_id].filled_quantity == 3
    assert orders[partial.order_id].remaining_quantity == 5
    assert restarted.get_position("RELIANCE").signed_quantity == 3
    assert restarted.get_position("INFY").signed_quantity == 0


def test_restored_partially_filled_order_can_continue_and_finish(tmp_path):
    database = tmp_path / "paper-state.sqlite3"
    first = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    order = first.submit("TCS", OrderSide.BUY, 4)
    first.fill_order(order.order_id, 3000, quantity=1)

    restarted = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    fill_position = restarted.fill_order(order.order_id, 3010, quantity=3)

    assert fill_position.signed_quantity == 4
    assert fill_position.average_price == 3007.5
    restored_order = next(o for o in restarted.list_orders() if o.order_id == order.order_id)
    assert restored_order.status == "FILLED"
    assert restored_order.remaining_quantity == 0


def test_order_store_rejects_invalid_order_store_combination(tmp_path):
    store = SQLitePaperOrderStore(tmp_path / "paper-state.sqlite3")
    with pytest.raises(ValueError, match="either a broker or an order store"):
        PaperPortfolio(broker=__import__(
            "backend.app.execution.paper_broker", fromlist=["PaperBroker"]
        ).PaperBroker(), order_store=store)
