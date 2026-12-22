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



def test_pending_order_can_be_cancelled_and_restored(tmp_path):
    database = tmp_path / "paper-state.sqlite3"
    first = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    order = first.submit("INFY", OrderSide.BUY, 10)

    cancelled = first.cancel_order(order.order_id)
    assert cancelled.status == "CANCELLED"
    assert cancelled.remaining_quantity == 10

    restarted = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    restored = restarted.list_orders()[0]
    assert restored.status == "CANCELLED"
    with pytest.raises(ValueError, match="Terminal paper order"):
        restarted.fill_order(order.order_id, 1500)


def test_partially_filled_order_cancellation_preserves_fills(tmp_path):
    database = tmp_path / "paper-state.sqlite3"
    first = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    order = first.submit("RELIANCE", OrderSide.BUY, 8)
    first.fill_order(order.order_id, 2500, quantity=3)

    cancelled = first.cancel_order(order.order_id)
    assert cancelled.status == "CANCELLED"
    assert cancelled.filled_quantity == 3
    assert cancelled.remaining_quantity == 5

    restarted = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    restored = restarted.list_orders()[0]
    assert restored.status == "CANCELLED"
    assert restored.filled_quantity == 3
    assert restarted.get_position("RELIANCE").signed_quantity == 3
    with pytest.raises(ValueError, match="Terminal paper order"):
        restarted.fill_order(order.order_id, 2510, quantity=1)


def test_fully_filled_order_cannot_be_cancelled(tmp_path):
    portfolio = PaperPortfolio(order_store=SQLitePaperOrderStore(tmp_path / "paper.sqlite3"))
    order = portfolio.submit("TCS", OrderSide.BUY, 2)
    portfolio.fill_order(order.order_id, 3000)

    with pytest.raises(ValueError, match="Only pending or partially filled"):
        portfolio.cancel_order(order.order_id)


def test_durable_order_store_rejects_duplicate_order_id_without_overwrite(tmp_path):
    from dataclasses import replace
    from backend.app.execution.paper_broker import PaperBroker

    store = SQLitePaperOrderStore(tmp_path / "paper.sqlite3")
    broker = PaperBroker(order_store=store)
    original = broker.submit("INFY", OrderSide.BUY, 10, limit_price=1500)
    conflicting = replace(
        original, symbol="RELIANCE", quantity=99, limit_price=2500
    )

    with pytest.raises(ValueError, match="already exists"):
        store.save_order(conflicting)

    restored = SQLitePaperOrderStore(tmp_path / "paper.sqlite3").load_orders()
    assert restored == [original]


def test_stale_broker_cannot_fill_after_another_instance_cancels(tmp_path):
    database = tmp_path / "paper-race.sqlite3"
    first = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    order = first.submit("INFY", OrderSide.BUY, 5)
    stale_instance = PaperPortfolio(order_store=SQLitePaperOrderStore(database))

    first.cancel_order(order.order_id)

    with pytest.raises(ValueError, match="Stale or inconsistent"):
        stale_instance.fill_order(order.order_id, 1500)

    recovered = PaperPortfolio(order_store=SQLitePaperOrderStore(database))
    restored = recovered.list_orders()[0]
    assert restored.status == "CANCELLED"
    assert restored.filled_quantity == 0
    assert recovered.get_position("INFY").signed_quantity == 0
