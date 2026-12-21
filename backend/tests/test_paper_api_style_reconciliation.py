import sqlite3

import pytest

from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.protocol import OrderSide


def test_api_style_broker_and_journal_constructor_reconciles_before_replay(tmp_path):
    database = tmp_path / "paper-api-style.sqlite3"
    store = SQLitePaperOrderStore(database)
    broker = PaperBroker(order_store=store)
    order = broker.submit("INFY", OrderSide.BUY, 5)
    broker.fill_order(order.order_id, 100, quantity=2)

    restarted_broker = PaperBroker(order_store=SQLitePaperOrderStore(database))
    recovered = PaperPortfolio(
        broker=restarted_broker,
        journal=SQLitePaperOrderStore(database),
    )
    assert recovered.reconciliation_report is not None
    assert recovered.reconciliation_report.healthy
    assert recovered.reconciliation_report.checked_orders == 1
    assert recovered.reconciliation_report.checked_fills == 1
    assert recovered.get_position("INFY").signed_quantity == 2


def test_api_style_constructor_pauses_broker_on_corrupt_journal(tmp_path):
    database = tmp_path / "paper-api-corrupt.sqlite3"
    store = SQLitePaperOrderStore(database)
    broker = PaperBroker(order_store=store)
    order = broker.submit("INFY", OrderSide.BUY, 5)
    broker.fill_order(order.order_id, 100, quantity=2)

    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM execution_fills")

    restored_broker = PaperBroker(order_store=SQLitePaperOrderStore(database))
    with pytest.raises(RuntimeError, match="fill_quantity_mismatch"):
        PaperPortfolio(
            broker=restored_broker,
            journal=SQLitePaperOrderStore(database),
        )
    assert restored_broker.entries_paused is True
    with pytest.raises(ValueError, match="paused"):
        restored_broker.submit("TCS", OrderSide.BUY, 1)
