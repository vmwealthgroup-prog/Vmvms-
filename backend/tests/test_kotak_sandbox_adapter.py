from decimal import Decimal

import pytest

from backend.app.execution.intent_store import IntentState, SQLiteOrderIntentStore
from backend.app.execution.live_order_safety import (
    BrokerOrderSnapshot, LiveLimitOrder, NormalizedOrderState, ReconciliationState,
)
from backend.app.execution.kotak_sandbox_adapter import (
    SandboxKotakAdapter, production_kotak_adapter_available,
)


def make_order():
    return LiveLimitOrder(
        client_order_id="sandbox-intent-001", symbol="RELIANCE", exchange="NSE",
        side="BUY", quantity=10, limit_price=Decimal("250.00"), lot_size=1,
        tick_size=Decimal("0.05"), max_notional=Decimal("10000"),
    )


class FakeSandboxTransport:
    def __init__(self, response=None, error=None, orders=None, cancel_error=None):
        self.response = response or self.snapshot()
        self.error = error
        self.orders = [self.response] if self.response else (orders or [])
        self.cancel_error = cancel_error
        self.placements = 0
        self.cancellations = 0

    @staticmethod
    def snapshot(state=NormalizedOrderState.OPEN):
        return BrokerOrderSnapshot(
            client_order_id="sandbox-intent-001", symbol="RELIANCE",
            side="BUY", quantity=10, state=state,
        )

    def place_order(self, payload):
        self.placements += 1
        if self.error:
            raise self.error
        return self.response

    def list_orders(self):
        return self.orders

    def cancel_order(self, client_order_id):
        self.cancellations += 1
        if self.cancel_error:
            raise self.cancel_error
        self.orders = [self.snapshot(NormalizedOrderState.CANCELLED)]


def build(tmp_path, transport, sandbox_mode=True):
    store = SQLiteOrderIntentStore(tmp_path / "intents.sqlite")
    adapter = SandboxKotakAdapter(intent_store=store, transport=transport, sandbox_mode=sandbox_mode)
    return adapter, store


def test_adapter_requires_explicit_sandbox_mode(tmp_path):
    with pytest.raises(RuntimeError, match="Sandbox mode"):
        build(tmp_path, FakeSandboxTransport(), sandbox_mode=False)


def test_sandbox_submission_reserves_and_submits_once(tmp_path):
    transport = FakeSandboxTransport()
    adapter, store = build(tmp_path, transport)
    first, second = adapter.submit(make_order()), adapter.submit(make_order())
    assert first.state == "SUBMITTED"
    assert second.state == "BLOCKED_DUPLICATE"
    assert transport.placements == 1
    assert store.get("sandbox-intent-001").state is IntentState.SUBMITTED


def test_transport_timeout_marks_intent_unknown_and_blocks_retry(tmp_path):
    transport = FakeSandboxTransport(error=TimeoutError("timeout"))
    adapter, store = build(tmp_path, transport)
    result, repeated = adapter.submit(make_order()), adapter.submit(make_order())
    assert result.state == "UNKNOWN"
    assert repeated.state == "BLOCKED_DUPLICATE"
    assert transport.placements == 1
    assert store.get("sandbox-intent-001").state is IntentState.UNKNOWN


def test_mismatched_broker_response_is_unknown(tmp_path):
    response = FakeSandboxTransport.snapshot()
    response = BrokerOrderSnapshot(response.client_order_id, "OTHER", response.side, response.quantity, response.state)
    adapter, store = build(tmp_path, FakeSandboxTransport(response=response))
    assert adapter.submit(make_order()).state == "UNKNOWN"
    assert store.get("sandbox-intent-001").state is IntentState.UNKNOWN


def test_rejected_broker_response_is_recorded(tmp_path):
    response = FakeSandboxTransport.snapshot(NormalizedOrderState.REJECTED)
    adapter, store = build(tmp_path, FakeSandboxTransport(response=response))
    assert adapter.submit(make_order()).state == "REJECTED"
    assert store.get("sandbox-intent-001").state is IntentState.REJECTED


def test_reconciliation_missing_order_is_not_retry_permission(tmp_path):
    transport = FakeSandboxTransport()
    adapter, _ = build(tmp_path, transport)
    adapter.submit(make_order())
    transport.orders = []
    assert adapter.reconcile(make_order()).state is ReconciliationState.NOT_FOUND


def test_cancel_requires_submitted_order_and_confirms_broker_state(tmp_path):
    transport = FakeSandboxTransport()
    adapter, _ = build(tmp_path, transport)
    adapter.submit(make_order())
    result = adapter.cancel(make_order())
    assert result.state == "CANCELLED"
    assert result.broker_order.state is NormalizedOrderState.CANCELLED
    assert transport.cancellations == 1


def test_duplicate_cancel_is_blocked_after_first_confirmation(tmp_path):
    transport = FakeSandboxTransport()
    adapter, _ = build(tmp_path, transport)
    adapter.submit(make_order())
    assert adapter.cancel(make_order()).state == "CANCELLED"
    assert adapter.cancel(make_order()).state == "ALREADY_FINAL"
    assert transport.cancellations == 1


def test_cancel_timeout_is_durable_and_never_retried(tmp_path):
    transport = FakeSandboxTransport(cancel_error=TimeoutError("timeout"))
    adapter, _ = build(tmp_path, transport)
    adapter.submit(make_order())
    first, second = adapter.cancel(make_order()), adapter.cancel(make_order())
    assert first.state == "UNKNOWN"
    assert second.state == "BLOCKED_DUPLICATE_CANCEL"
    assert transport.cancellations == 1


def test_cancel_not_confirmed_by_broker_is_unknown_and_blocked(tmp_path):
    transport = FakeSandboxTransport()
    adapter, _ = build(tmp_path, transport)
    adapter.submit(make_order())
    transport.cancel_order = lambda client_order_id: None
    result = adapter.cancel(make_order())
    assert result.state == "UNKNOWN"
    assert adapter.cancel(make_order()).state == "BLOCKED_DUPLICATE_CANCEL"


def test_production_adapter_remains_unavailable():
    assert production_kotak_adapter_available() is False



def test_partial_fill_reconciliation_is_durable_and_restart_safe(tmp_path):
    partial = BrokerOrderSnapshot(
        client_order_id="sandbox-intent-001", symbol="RELIANCE",
        side="BUY", quantity=10, state=NormalizedOrderState.PARTIALLY_FILLED,
        filled_quantity=4, average_fill_price=Decimal("250.15"),
        broker_order_id="broker-123",
    )
    transport = FakeSandboxTransport()
    adapter, store = build(tmp_path, transport)
    adapter.submit(make_order())
    transport.orders = [partial]

    first = adapter.reconcile(make_order())
    assert first.state is ReconciliationState.MATCHED
    assert first.matched_order.filled_quantity == 4

    # A new adapter instance reads the same durable event history.
    restarted = SandboxKotakAdapter(
        intent_store=store, transport=transport, sandbox_mode=True
    )
    events = restarted.list_order_events("sandbox-intent-001")
    assert len(events) == 1
    assert events[0].state is NormalizedOrderState.PARTIALLY_FILLED
    assert events[0].filled_quantity == 4
    assert events[0].average_fill_price == "250.15"
    assert events[0].broker_order_id == "broker-123"


def test_replayed_identical_broker_snapshot_is_deduplicated(tmp_path):
    partial = BrokerOrderSnapshot(
        client_order_id="sandbox-intent-001", symbol="RELIANCE",
        side="BUY", quantity=10, state=NormalizedOrderState.PARTIALLY_FILLED,
        filled_quantity=4, average_fill_price=Decimal("250.15"),
    )
    transport = FakeSandboxTransport()
    adapter, _ = build(tmp_path, transport)
    adapter.submit(make_order())
    transport.orders = [partial]

    adapter.reconcile(make_order())
    adapter.reconcile(make_order())
    assert len(adapter.list_order_events("sandbox-intent-001")) == 1


def test_fill_progression_is_preserved_as_distinct_events(tmp_path):
    transport = FakeSandboxTransport()
    adapter, _ = build(tmp_path, transport)
    adapter.submit(make_order())
    transport.orders = [BrokerOrderSnapshot(
        client_order_id="sandbox-intent-001", symbol="RELIANCE",
        side="BUY", quantity=10, state=NormalizedOrderState.PARTIALLY_FILLED,
        filled_quantity=3, average_fill_price=Decimal("250.10"),
    )]
    adapter.reconcile(make_order())
    transport.orders = [BrokerOrderSnapshot(
        client_order_id="sandbox-intent-001", symbol="RELIANCE",
        side="BUY", quantity=10, state=NormalizedOrderState.PARTIALLY_FILLED,
        filled_quantity=6, average_fill_price=Decimal("250.20"),
    )]
    adapter.reconcile(make_order())

    events = adapter.list_order_events("sandbox-intent-001")
    assert [event.filled_quantity for event in events] == [3, 6]
    assert all(event.state is NormalizedOrderState.PARTIALLY_FILLED for event in events)
