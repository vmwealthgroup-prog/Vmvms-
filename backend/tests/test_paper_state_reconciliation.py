import json
from dataclasses import replace
import sqlite3

import pytest

from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.models import OrderStatus
from backend.app.execution.positions import ExecutionFill, ExecutionMode
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.protocol import OrderSide
from backend.app.execution.reconciliation import reconcile_paper_state


def test_reconciliation_accepts_consistent_pending_partial_and_filled_orders(tmp_path):
    store = SQLitePaperOrderStore(tmp_path / "paper.sqlite3")
    portfolio = PaperPortfolio(order_store=store)
    pending = portfolio.submit("INFY", OrderSide.BUY, 5)
    partial = portfolio.submit("TCS", OrderSide.SELL, 4)
    portfolio.fill_order(partial.order_id, 100.0, quantity=2)
    report = reconcile_paper_state(store.load_orders(), store.load_fills())

    assert report.healthy
    assert report.checked_orders == 2
    assert report.checked_fills == 1
    assert pending.status == "PENDING"


def test_portfolio_fails_closed_when_journal_fill_is_missing(tmp_path):
    database = tmp_path / "paper.sqlite3"
    store = SQLitePaperOrderStore(database)
    portfolio = PaperPortfolio(order_store=store)
    order = portfolio.submit("INFY", OrderSide.BUY, 5)
    portfolio.fill_order(order.order_id, 100.0, quantity=2)

    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM execution_fills")

    with pytest.raises(RuntimeError, match="reconciliation failed"):
        PaperPortfolio(order_store=SQLitePaperOrderStore(database))


def test_portfolio_fails_closed_when_order_status_disagrees_with_fills(tmp_path):
    database = tmp_path / "paper.sqlite3"
    store = SQLitePaperOrderStore(database)
    portfolio = PaperPortfolio(order_store=store)
    order = portfolio.submit("INFY", OrderSide.BUY, 5)
    portfolio.fill_order(order.order_id, 100.0, quantity=2)

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE paper_orders SET status = 'FILLED' WHERE order_id = ?",
            (order.order_id,),
        )

    with pytest.raises(RuntimeError, match="order_status_mismatch"):
        PaperPortfolio(order_store=SQLitePaperOrderStore(database))


def test_reconciliation_detects_fill_identity_mismatch(tmp_path):
    database = tmp_path / "paper.sqlite3"
    store = SQLitePaperOrderStore(database)
    portfolio = PaperPortfolio(order_store=store)
    order = portfolio.submit("INFY", OrderSide.BUY, 5)
    portfolio.fill_order(order.order_id, 100.0, quantity=2)

    with sqlite3.connect(database) as connection:
        row = connection.execute(
            "SELECT fill_id, payload FROM execution_fills WHERE order_id = ?",
            (order.order_id,),
        ).fetchone()
        payload = json.loads(row[1])
        payload["symbol"] = "WRONG"
        connection.execute(
            "UPDATE execution_fills SET payload = ? WHERE fill_id = ?",
            (json.dumps(payload, sort_keys=True, separators=(",", ":")), row[0]),
        )

    report = reconcile_paper_state(
        store.load_orders(), store.load_fills()
    )
    assert not report.healthy
    assert "fill_identity_mismatch" in {issue.code for issue in report.issues}



def test_reconciliation_rejects_non_finite_fill_values(tmp_path):
    store = SQLitePaperOrderStore(tmp_path / "paper.sqlite3")
    portfolio = PaperPortfolio(order_store=store)
    order = portfolio.submit("INFY", OrderSide.BUY, 5)
    portfolio.fill_order(order.order_id, 100.0, quantity=2)
    fill = store.load_fills()[0]

    report = reconcile_paper_state(
        store.load_orders(),
        [replace(fill, price=float("nan"))],
    )

    assert not report.healthy
    assert "invalid_fill" in {issue.code for issue in report.issues}


def test_reconciliation_rejects_non_finite_average_fill_price(tmp_path):
    store = SQLitePaperOrderStore(tmp_path / "paper.sqlite3")
    portfolio = PaperPortfolio(order_store=store)
    order = portfolio.submit("INFY", OrderSide.BUY, 5)
    portfolio.fill_order(order.order_id, 100.0, quantity=2)
    persisted_order = store.load_orders()[0]
    corrupted_order = replace(persisted_order, average_fill_price=float("inf"))

    report = reconcile_paper_state([corrupted_order], store.load_fills())

    assert not report.healthy
    assert "average_price_mismatch" in {issue.code for issue in report.issues}


def test_reconciliation_rejects_boolean_order_quantity(tmp_path):
    store = SQLitePaperOrderStore(tmp_path / "paper.sqlite3")
    portfolio = PaperPortfolio(order_store=store)
    portfolio.submit("INFY", OrderSide.BUY, 5)
    persisted_order = store.load_orders()[0]

    report = reconcile_paper_state(
        [replace(persisted_order, quantity=True)],
        [],
    )

    assert not report.healthy
    assert "invalid_order" in {issue.code for issue in report.issues}


def test_reconciliation_rejects_unknown_order_status(tmp_path):
    store = SQLitePaperOrderStore(tmp_path / "paper.sqlite3")
    portfolio = PaperPortfolio(order_store=store)
    portfolio.submit("INFY", OrderSide.BUY, 5)
    persisted_order = store.load_orders()[0]

    report = reconcile_paper_state(
        [replace(persisted_order, status="UNKNOWN")],
        [],
    )

    assert not report.healthy
    assert "invalid_order" in {issue.code for issue in report.issues}



def test_reconciliation_accepts_cancelled_order_with_partial_fills(tmp_path):
    store = SQLitePaperOrderStore(tmp_path / "paper.sqlite3")
    portfolio = PaperPortfolio(order_store=store)
    order = portfolio.submit("INFY", OrderSide.BUY, 5)
    portfolio.fill_order(order.order_id, 100.0, quantity=2)
    persisted_order = store.load_orders()[0]

    report = reconcile_paper_state(
        [replace(persisted_order, status=OrderStatus.CANCELLED)],
        store.load_fills(),
    )

    assert report.healthy


def test_reconciliation_rejects_terminal_order_marked_cancelled_when_fully_filled(tmp_path):
    store = SQLitePaperOrderStore(tmp_path / "paper.sqlite3")
    portfolio = PaperPortfolio(order_store=store)
    order = portfolio.submit("INFY", OrderSide.BUY, 5)
    portfolio.fill_order(order.order_id, 100.0, quantity=5)
    persisted_order = store.load_orders()[0]

    report = reconcile_paper_state(
        [replace(persisted_order, status=OrderStatus.CANCELLED)],
        store.load_fills(),
    )

    assert not report.healthy
    assert "order_status_mismatch" in {issue.code for issue in report.issues}



def test_order_store_rejects_stale_second_fill_update(tmp_path):
    store = SQLitePaperOrderStore(tmp_path / "paper.sqlite3")
    portfolio = PaperPortfolio(order_store=store)
    order = portfolio.submit("INFY", OrderSide.BUY, 5)
    updated_order = replace(
        order,
        status=OrderStatus.PARTIALLY_FILLED,
        filled_quantity=2,
        average_fill_price=100.0,
    )

    first_fill = ExecutionFill(
        fill_id="fill-1",
        order_id=order.order_id,
        symbol=order.symbol,
        side=order.side,
        quantity=2,
        price=100.0,
        execution_mode=ExecutionMode.PAPER,
    )
    stale_fill = replace(first_fill, fill_id="fill-2")

    store.record_fill(updated_order, first_fill)
    with pytest.raises(ValueError, match="Stale or inconsistent"):
        store.record_fill(updated_order, stale_fill)

    assert len(store.load_fills()) == 1
    assert store.load_orders()[0].filled_quantity == 2
