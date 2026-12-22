import pytest

from backend.app.execution.intent_store import IntentState, SQLiteOrderIntentStore
from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.protocol import OrderSide


def make_broker(database):
    return PaperBroker(
        order_store=SQLitePaperOrderStore(database),
        intent_store=SQLiteOrderIntentStore(database),
    )


def test_paper_broker_does_not_duplicate_repeated_confirmed_click(tmp_path):
    database = tmp_path / "paper.sqlite3"
    broker = make_broker(database)
    first = broker.submit_idempotent(
        "click-1", "RELIANCE", OrderSide.BUY, 10, 2500.0
    )
    repeated = broker.submit_idempotent(
        "click-1", "RELIANCE", OrderSide.BUY, 10, 2500.0
    )
    assert repeated == first
    assert len(broker.list_orders()) == 1


def test_paper_broker_recovers_same_order_after_restart(tmp_path):
    database = tmp_path / "paper.sqlite3"
    first_broker = make_broker(database)
    first = first_broker.submit_idempotent(
        "click-restart", "INFY", OrderSide.SELL, 5
    )

    restarted_broker = make_broker(database)
    repeated = restarted_broker.submit_idempotent(
        "click-restart", "INFY", OrderSide.SELL, 5
    )
    assert repeated.order_id == first.order_id
    assert len(restarted_broker.list_orders()) == 1


def test_paper_broker_rejects_same_key_with_changed_order(tmp_path):
    broker = make_broker(tmp_path / "paper.sqlite3")
    broker.submit_idempotent("click-change", "TCS", OrderSide.BUY, 2)
    with pytest.raises(ValueError, match="different order request"):
        broker.submit_idempotent("click-change", "TCS", OrderSide.SELL, 2)


def test_paper_broker_fails_closed_on_unresolved_reservation(tmp_path):
    database = tmp_path / "paper.sqlite3"
    intents = SQLiteOrderIntentStore(database)
    intents.claim(
        "crash-window",
        {
            "mode": "PAPER", "symbol": "SBIN", "side": "BUY",
            "quantity": 1, "limit_price": None,
        },
    )
    broker = make_broker(database)
    with pytest.raises(ValueError, match="unresolved"):
        broker.submit_idempotent("crash-window", "SBIN", OrderSide.BUY, 1)
    assert intents.get("crash-window").state is IntentState.UNKNOWN
    assert broker.list_orders() == []


def test_paper_broker_kill_switch_blocks_before_reserving_intent(tmp_path):
    database = tmp_path / "paper.sqlite3"
    broker = make_broker(database)
    broker.pause_entries()
    with pytest.raises(ValueError, match="kill switch"):
        broker.submit_idempotent("paused", "HDFCBANK", OrderSide.BUY, 1)
    assert SQLiteOrderIntentStore(database).get("paused") is None
