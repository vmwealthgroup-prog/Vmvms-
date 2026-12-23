from decimal import Decimal

import pytest

from backend.app.execution.live_order_safety import (
    BrokerOrderSnapshot,
    LiveLimitOrder,
    NormalizedOrderState,
    ReconciliationState,
    reconcile_order_intent,
)


def make_order(**overrides):
    values = {
        "client_order_id": "intent-001",
        "symbol": "RELIANCE",
        "exchange": "NSE",
        "side": "BUY",
        "quantity": 10,
        "limit_price": Decimal("250.00"),
        "lot_size": 1,
        "tick_size": Decimal("0.05"),
        "max_notional": Decimal("10000"),
    }
    values.update(overrides)
    return LiveLimitOrder(**values)


def test_live_limit_order_accepts_valid_whole_quantity_and_tick():
    order = make_order()
    assert order.limit_price == Decimal("250.00")
    assert order.quantity == 10


@pytest.mark.parametrize("overrides", [
    {"quantity": 0},
    {"quantity": 3, "lot_size": 2},
    {"limit_price": Decimal("250.03")},
    {"limit_price": Decimal("1001.00")},
    {"limit_price": Decimal("NaN")},
    {"exchange": "UNKNOWN"},
    {"side": "HOLD"},
])
def test_live_limit_order_rejects_invalid_order_details(overrides):
    with pytest.raises(ValueError):
        make_order(**overrides)


def snapshot(**overrides):
    values = {
        "client_order_id": "intent-001",
        "symbol": "RELIANCE",
        "side": "BUY",
        "quantity": 10,
        "state": NormalizedOrderState.OPEN,
    }
    values.update(overrides)
    return BrokerOrderSnapshot(**values)


def reconcile(orders):
    return reconcile_order_intent(
        client_order_id="intent-001",
        symbol="RELIANCE",
        side="BUY",
        quantity=10,
        broker_orders=orders,
    )


def test_reconciliation_matches_unique_broker_order():
    result = reconcile([snapshot()])
    assert result.state is ReconciliationState.MATCHED


def test_missing_broker_order_is_not_safe_to_retry():
    result = reconcile([])
    assert result.state is ReconciliationState.NOT_FOUND
    assert "do not retry" in result.message


def test_duplicate_broker_matches_are_ambiguous():
    result = reconcile([snapshot(), snapshot()])
    assert result.state is ReconciliationState.AMBIGUOUS


def test_mismatched_broker_order_blocks_execution():
    result = reconcile([snapshot(quantity=5)])
    assert result.state is ReconciliationState.MISMATCH


def test_rejected_broker_order_is_reported_explicitly():
    result = reconcile([snapshot(state=NormalizedOrderState.REJECTED)])
    assert result.state is ReconciliationState.REJECTED


def test_unknown_broker_state_requires_manual_reconciliation():
    result = reconcile([snapshot(state=NormalizedOrderState.UNKNOWN)])
    assert result.state is ReconciliationState.AMBIGUOUS
