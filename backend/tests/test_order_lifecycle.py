import pytest

from backend.app.execution.lifecycle import OrderLifecycleManager
from backend.app.execution.models import OrderStatus, OrderUpdate


def update(event, status, filled=0, price=None, reason=None):
    return OrderUpdate(event, "ord-1", status, filled, price, reason)


def test_order_lifecycle_partial_then_full_fill():
    manager = OrderLifecycleManager()
    manager.register("ord-1", "RELIANCE", 10)
    partial = manager.apply_update(update("evt-1", OrderStatus.PARTIALLY_FILLED, 4, 100.0))
    assert partial.remaining_quantity == 6
    filled = manager.apply_update(update("evt-2", OrderStatus.FILLED, 10, 100.5))
    assert filled.status == OrderStatus.FILLED
    assert filled.remaining_quantity == 0


def test_order_lifecycle_event_is_idempotent():
    manager = OrderLifecycleManager()
    manager.register("ord-1", "RELIANCE", 10)
    first = update("evt-1", OrderStatus.PARTIALLY_FILLED, 4, 100.0)
    assert manager.apply_update(first) == manager.apply_update(first)


def test_order_lifecycle_rejects_fill_regression_and_overfill():
    manager = OrderLifecycleManager()
    manager.register("ord-1", "RELIANCE", 10)
    manager.apply_update(update("evt-1", OrderStatus.PARTIALLY_FILLED, 4, 100.0))
    with pytest.raises(ValueError, match="cannot decrease"):
        manager.apply_update(update("evt-2", OrderStatus.PARTIALLY_FILLED, 3, 100.0))
    with pytest.raises(ValueError, match="cannot exceed"):
        manager.apply_update(update("evt-3", OrderStatus.FILLED, 11, 100.0))


def test_order_lifecycle_cancelled_after_partial_fill_preserves_filled_quantity():
    manager = OrderLifecycleManager()
    manager.register("ord-1", "RELIANCE", 10)
    manager.apply_update(update("evt-1", OrderStatus.PARTIALLY_FILLED, 4, 100.0))
    cancelled = manager.apply_update(update("evt-2", OrderStatus.CANCELLED, 4, 100.0))
    assert cancelled.status == OrderStatus.CANCELLED
    assert cancelled.remaining_quantity == 6


def test_order_lifecycle_rejects_invalid_terminal_or_fill_updates():
    manager = OrderLifecycleManager()
    manager.register("ord-1", "RELIANCE", 10)
    with pytest.raises(ValueError, match="full order quantity"):
        manager.apply_update(update("evt-1", OrderStatus.FILLED, 5, 100.0))
    with pytest.raises(ValueError, match="positive finite"):
        manager.apply_update(update("evt-2", OrderStatus.PARTIALLY_FILLED, 2, float("nan")))


def test_order_lifecycle_rejects_updates_after_terminal_state():
    manager = OrderLifecycleManager()
    manager.register("ord-1", "RELIANCE", 10)
    manager.apply_update(update("evt-1", OrderStatus.REJECTED, reason="broker rejected"))
    with pytest.raises(ValueError, match="Terminal"):
        manager.apply_update(update("evt-2", OrderStatus.PENDING))
