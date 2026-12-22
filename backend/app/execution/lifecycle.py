from math import isfinite

from backend.app.execution.models import (
    TERMINAL_ORDER_STATUSES,
    ManagedOrder,
    OrderStatus,
    OrderUpdate,
)


class OrderLifecycleManager:
    """Idempotent, in-memory order-state reconciler.

    It consumes normalized broker/paper updates. It never submits or cancels
    orders itself and never connects to a broker.
    """

    def __init__(self) -> None:
        self._orders: dict[str, ManagedOrder] = {}
        self._processed_events: dict[str, OrderUpdate] = {}

    def register(self, order_id: str, symbol: str, quantity: int) -> ManagedOrder:
        if not isinstance(order_id, str) or not order_id.strip():
            raise ValueError("Order ID and symbol are required")
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("Order ID and symbol are required")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError("Order quantity must be a positive integer")
        if order_id in self._orders:
            existing = self._orders[order_id]
            if existing.symbol == symbol and existing.quantity == quantity:
                return existing
            raise ValueError("Order ID is already registered with different details")
        order = ManagedOrder(order_id=order_id, symbol=symbol, quantity=quantity)
        self._orders[order_id] = order
        return order

    def get(self, order_id: str) -> ManagedOrder | None:
        return self._orders.get(order_id)

    def list_orders(self) -> list[ManagedOrder]:
        return list(self._orders.values())

    def apply_update(self, update: OrderUpdate) -> ManagedOrder:
        if not isinstance(update, OrderUpdate):
            raise ValueError("A normalized OrderUpdate is required")
        if not isinstance(update.event_id, str) or not update.event_id.strip():
            raise ValueError("Broker event ID is required for idempotency")
        previous_event = self._processed_events.get(update.event_id)
        if previous_event is not None:
            if previous_event != update:
                raise ValueError("Conflicting payload for previously processed broker event")
            return self._require_order(update.order_id)

        current = self._require_order(update.order_id)
        if not isinstance(update.status, OrderStatus):
            raise ValueError("Unsupported order status")
        if (
            isinstance(update.filled_quantity, bool)
            or not isinstance(update.filled_quantity, int)
            or update.filled_quantity < 0
        ):
            raise ValueError("Filled quantity must be a non-negative integer")
        if current.status in TERMINAL_ORDER_STATUSES:
            raise ValueError("Terminal order cannot accept further updates")
        if update.filled_quantity < current.filled_quantity:
            raise ValueError("Cumulative filled quantity cannot decrease")
        if update.filled_quantity > current.quantity:
            raise ValueError("Filled quantity cannot exceed order quantity")
        if update.status == OrderStatus.FILLED and update.filled_quantity != current.quantity:
            raise ValueError("FILLED status requires the full order quantity")
        if update.status == OrderStatus.PARTIALLY_FILLED and not (0 < update.filled_quantity < current.quantity):
            raise ValueError("PARTIALLY_FILLED requires a partial cumulative fill")
        if update.status in {OrderStatus.PENDING, OrderStatus.CANCEL_PENDING} and update.filled_quantity != current.filled_quantity:
            raise ValueError("Non-fill status cannot change cumulative filled quantity")
        if update.status in {OrderStatus.CANCELLED, OrderStatus.REJECTED, OrderStatus.EXPIRED} and update.filled_quantity != current.filled_quantity:
            raise ValueError("Terminal non-fill status must preserve cumulative filled quantity")
        if update.filled_quantity > 0:
            price = update.average_fill_price
            if (
                isinstance(price, bool)
                or not isinstance(price, (int, float))
                or not isfinite(price)
                or price <= 0
            ):
                raise ValueError("A positive finite average fill price is required after any fill")
        elif update.average_fill_price is not None:
            raise ValueError("Average fill price must be absent when no quantity has filled")
        if current.status == OrderStatus.CANCEL_PENDING and update.status == OrderStatus.PENDING:
            raise ValueError("Cancel-pending order cannot return to pending")
        if update.status == OrderStatus.PENDING and current.status != OrderStatus.PENDING:
            raise ValueError("Order cannot move backwards to pending")

        updated = ManagedOrder(
            order_id=current.order_id,
            symbol=current.symbol,
            quantity=current.quantity,
            status=update.status,
            filled_quantity=update.filled_quantity,
            average_fill_price=update.average_fill_price,
            rejection_reason=update.reason if update.status == OrderStatus.REJECTED else None,
        )
        self._orders[update.order_id] = updated
        self._processed_events[update.event_id] = update
        return updated

    def _require_order(self, order_id: str) -> ManagedOrder:
        order = self._orders.get(order_id)
        if order is None:
            raise ValueError("Unknown order ID")
        return order
