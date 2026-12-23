from decimal import Decimal

import pytest

from backend.app.execution.intent_store import IntentState, SQLiteOrderIntentStore
from backend.app.execution.live_order_safety import (
    BrokerOrderSnapshot,
    LiveLimitOrder,
    NormalizedOrderState,
    ReconciliationState,
)
from backend.app.execution.kotak_sandbox_adapter import (
    SandboxKotakAdapter,
    production_kotak_adapter_available,
)


def make_order():
    return LiveLimitOrder(
        client_order_id="sandbox-intent-001",
        symbol="RELIANCE",
        exchange="NSE",
        side="BUY",
        quantity=10,
        limit_price=Decimal("250.00"),
        lot_size=1,
        tick_size=Decimal("0.05"),
        max_notional=Decimal("10000"),
    )


class FakeSandboxTransport:
    def __init__(self, response=None, error=None, orders=None):
        self.response = response or BrokerOrderSnapshot(
            client_order_id="sandbox-intent-001",
            symbol="RELIANCE",
            side="BUY",
            quantity=10,
            state=NormalizedOrderState.OPEN,
        )
        self.error = error
        self.orders = [self.response] if self.response else (orders or [])
        self.placements = 0

    def place_order(self, payload):
        self.placements += 1
        if self.error:
            raise self.error
        return self.response

    def list_orders(self):
        return self.orders


def build(tmp_path, transport, sandbox_mode=True):
    store = SQLiteOrderIntentStore(tmp_path / "intents.sqlite")
    adapter = SandboxKotakAdapter(
        intent_store=store, transport=transport, sandbox_mode=sandbox_mode
    )
    return adapter, store


def test_adapter_requires_explicit_sandbox_mode(tmp_path):
    with pytest.raises(RuntimeError, match="Sandbox mode"):
        build(tmp_path, FakeSandboxTransport(), sandbox_mode=False)


def test_sandbox_submission_reserves_and_submits_once(tmp_path):
    transport = FakeSandboxTransport()
    adapter, store = build(tmp_path, transport)
    first = adapter.submit(make_order())
    second = adapter.submit(make_order())
    assert first.state == "SUBMITTED"
    assert second.state == "BLOCKED_DUPLICATE"
    assert transport.placements == 1
    assert store.get("sandbox-intent-001").state is IntentState.SUBMITTED


def test_transport_timeout_marks_intent_unknown_and_blocks_retry(tmp_path):
    transport = FakeSandboxTransport(error=TimeoutError("timeout"))
    adapter, store = build(tmp_path, transport)
    result = adapter.submit(make_order())
    repeated = adapter.submit(make_order())
    assert result.state == "UNKNOWN"
    assert repeated.state == "BLOCKED_DUPLICATE"
    assert transport.placements == 1
    assert store.get("sandbox-intent-001").state is IntentState.UNKNOWN


def test_mismatched_broker_response_is_unknown(tmp_path):
    response = BrokerOrderSnapshot(
        client_order_id="sandbox-intent-001",
        symbol="OTHER",
        side="BUY",
        quantity=10,
        state=NormalizedOrderState.OPEN,
    )
    adapter, store = build(tmp_path, FakeSandboxTransport(response=response))
    result = adapter.submit(make_order())
    assert result.state == "UNKNOWN"
    assert store.get("sandbox-intent-001").state is IntentState.UNKNOWN


def test_rejected_broker_response_is_recorded(tmp_path):
    response = BrokerOrderSnapshot(
        client_order_id="sandbox-intent-001",
        symbol="RELIANCE",
        side="BUY",
        quantity=10,
        state=NormalizedOrderState.REJECTED,
    )
    adapter, store = build(tmp_path, FakeSandboxTransport(response=response))
    result = adapter.submit(make_order())
    assert result.state == "REJECTED"
    assert store.get("sandbox-intent-001").state is IntentState.REJECTED


def test_reconciliation_missing_order_is_not_retry_permission(tmp_path):
    transport = FakeSandboxTransport()
    adapter, store = build(tmp_path, transport)
    adapter.submit(make_order())
    transport.orders = []
    result = adapter.reconcile(make_order())
    assert result.state is ReconciliationState.NOT_FOUND


def test_production_adapter_remains_unavailable():
    assert production_kotak_adapter_available() is False
