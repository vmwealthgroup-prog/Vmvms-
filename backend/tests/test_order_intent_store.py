import pytest

from backend.app.execution.intent_store import (
    IntentState,
    SQLiteOrderIntentStore,
)


def test_order_intent_claim_is_durable_and_idempotent(tmp_path):
    database = tmp_path / "orders.sqlite3"
    first_store = SQLiteOrderIntentStore(database)
    first = first_store.claim(
        "client-click-001",
        {"symbol": "RELIANCE", "side": "BUY", "quantity": 10, "mode": "PAPER"},
    )
    assert first.created is True
    assert first.intent.state is IntentState.RESERVED

    restarted_store = SQLiteOrderIntentStore(database)
    repeated = restarted_store.claim(
        "client-click-001",
        {"quantity": 10, "mode": "PAPER", "side": "BUY", "symbol": "RELIANCE"},
    )
    assert repeated.created is False
    assert repeated.intent.internal_order_id == first.intent.internal_order_id


def test_idempotency_key_cannot_be_reused_for_different_order(tmp_path):
    store = SQLiteOrderIntentStore(tmp_path / "orders.sqlite3")
    store.claim("same-key", {"symbol": "RELIANCE", "side": "BUY", "quantity": 10})
    with pytest.raises(ValueError, match="different order request"):
        store.claim("same-key", {"symbol": "RELIANCE", "side": "SELL", "quantity": 10})


def test_unknown_intent_remains_blocking_until_reconciled(tmp_path):
    store = SQLiteOrderIntentStore(tmp_path / "orders.sqlite3")
    first = store.claim("uncertain", {"symbol": "INFY", "side": "BUY", "quantity": 2})
    unknown = store.set_state("uncertain", IntentState.UNKNOWN)
    repeated = store.claim("uncertain", {"symbol": "INFY", "side": "BUY", "quantity": 2})
    assert repeated.created is False
    assert repeated.intent.internal_order_id == first.intent.internal_order_id
    assert repeated.intent.state is IntentState.UNKNOWN
    assert unknown.state is IntentState.UNKNOWN


def test_unknown_intent_can_be_resolved_without_new_order_id(tmp_path):
    store = SQLiteOrderIntentStore(tmp_path / "orders.sqlite3")
    first = store.claim("uncertain", {"symbol": "NIFTY", "side": "BUY", "quantity": 1})
    store.set_state("uncertain", IntentState.UNKNOWN)
    resolved = store.set_state("uncertain", IntentState.SUBMITTED)
    assert resolved.internal_order_id == first.intent.internal_order_id
    assert resolved.state is IntentState.SUBMITTED


def test_terminal_intent_cannot_be_reopened(tmp_path):
    store = SQLiteOrderIntentStore(tmp_path / "orders.sqlite3")
    store.claim("rejected", {"symbol": "TCS", "side": "SELL", "quantity": 1})
    store.set_state("rejected", IntentState.REJECTED)
    with pytest.raises(ValueError, match="Invalid order intent transition"):
        store.set_state("rejected", IntentState.SUBMITTED)


@pytest.mark.parametrize("request", [
    {},
    {"symbol": "INFY", "price": float("nan")},
])
def test_invalid_request_payload_is_rejected(tmp_path, request):
    store = SQLiteOrderIntentStore(tmp_path / "orders.sqlite3")
    with pytest.raises(ValueError):
        store.claim("bad-request", request)
