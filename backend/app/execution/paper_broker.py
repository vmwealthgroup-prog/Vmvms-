from dataclasses import dataclass, replace
from math import isfinite
from uuid import uuid4

from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.models import OrderStatus
from backend.app.execution.positions import ExecutionFill, ExecutionMode
from backend.app.execution.protocol import OrderSide


@dataclass(frozen=True, slots=True)
class PaperOrder:
    order_id: str
    symbol: str
    side: OrderSide
    quantity: int
    limit_price: float | None
    status: OrderStatus = OrderStatus.PENDING
    filled_quantity: int = 0
    average_fill_price: float | None = None

    @property
    def remaining_quantity(self) -> int:
        return self.quantity - self.filled_quantity


class PaperBroker:
    """In-memory paper broker with optional durable order/fill storage.

    It has no network or live-broker capability. Orders are only filled when
    fill_order is explicitly called with a simulated execution price.
    """

    def __init__(
        self,
        trading_mode: str = "PAPER",
        order_store: SQLitePaperOrderStore | None = None,
    ) -> None:
        if trading_mode.upper() != "PAPER":
            raise ValueError("PaperBroker refuses non-PAPER execution mode")
        self.order_store = order_store
        self._orders: dict[str, PaperOrder] = {}
        self._entries_paused = False
        if self.order_store is not None:
            self._orders = {
                order.order_id: order for order in self.order_store.load_orders()
            }

    @property
    def entries_paused(self) -> bool:
        return self._entries_paused

    def pause_entries(self) -> None:
        self._entries_paused = True

    def resume_entries(self) -> None:
        self._entries_paused = False

    def submit(
        self, symbol: str, side: OrderSide, quantity: int,
        limit_price: float | None = None,
    ) -> PaperOrder:
        if self._entries_paused:
            raise ValueError("Paper entries are paused by the kill switch")
        if not symbol.strip():
            raise ValueError("Symbol is required")
        if not isinstance(side, OrderSide):
            raise ValueError("Unsupported order side")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError("Quantity must be a positive integer")
        if limit_price is not None and (
            not isfinite(limit_price) or limit_price <= 0
        ):
            raise ValueError("Limit price must be finite and positive")
        order = PaperOrder(str(uuid4()), symbol, side, quantity, limit_price)
        if self.order_store is not None:
            self.order_store.save_order(order)
        self._orders[order.order_id] = order
        return order

    def submit_exit(
        self, symbol: str, side: OrderSide, quantity: int,
        limit_price: float | None = None,
    ) -> PaperOrder:
        """Submit a reduce-only-intended paper exit even while entries are paused.

        The PaperPortfolio validates that this order reduces an existing
        position. This method remains paper-only and has no venue connection.
        """
        if not symbol.strip() or not isinstance(side, OrderSide):
            raise ValueError("Valid symbol and order side are required")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError("Quantity must be a positive integer")
        if limit_price is not None and (
            not isfinite(limit_price) or limit_price <= 0
        ):
            raise ValueError("Limit price must be finite and positive")
        order = PaperOrder(str(uuid4()), symbol, side, quantity, limit_price)
        if self.order_store is not None:
            self.order_store.save_order(order)
        self._orders[order.order_id] = order
        return order

    def fill_order(
        self, order_id: str, fill_price: float, quantity: int | None = None,
    ) -> ExecutionFill:
        """Record one explicit simulated fill and return its immutable event."""
        order = self._orders.get(order_id)
        if order is None:
            raise ValueError("Unknown paper order ID")
        if order.status in {
            OrderStatus.FILLED, OrderStatus.CANCELLED,
            OrderStatus.REJECTED, OrderStatus.EXPIRED,
        }:
            raise ValueError("Terminal paper order cannot be filled")
        if not isfinite(fill_price) or fill_price <= 0:
            raise ValueError("Fill price must be finite and positive")
        fill_quantity = order.remaining_quantity if quantity is None else quantity
        if (
            isinstance(fill_quantity, bool)
            or not isinstance(fill_quantity, int)
            or fill_quantity <= 0
        ):
            raise ValueError("Fill quantity must be a positive integer")
        if fill_quantity > order.remaining_quantity:
            raise ValueError("Fill quantity exceeds remaining order quantity")

        new_filled = order.filled_quantity + fill_quantity
        previous_value = (order.average_fill_price or 0.0) * order.filled_quantity
        average_price = (previous_value + fill_price * fill_quantity) / new_filled
        status = (
            OrderStatus.FILLED
            if new_filled == order.quantity
            else OrderStatus.PARTIALLY_FILLED
        )
        updated_order = replace(
            order, status=status, filled_quantity=new_filled,
            average_fill_price=average_price,
        )
        fill = ExecutionFill(
            fill_id=str(uuid4()), order_id=order.order_id, symbol=order.symbol,
            side=order.side, quantity=fill_quantity, price=fill_price,
            execution_mode=ExecutionMode.PAPER,
        )
        # Persist both records atomically before mutating in-memory state.
        if self.order_store is not None:
            self.order_store.record_fill(updated_order, fill)
        self._orders[order_id] = updated_order
        return fill

    def cancel_order(self, order_id: str) -> PaperOrder:
        """Cancel the unfilled remainder of a pending or partially filled order."""
        order = self._orders.get(order_id)
        if order is None:
            raise ValueError("Unknown paper order ID")
        if order.status not in {OrderStatus.PENDING, OrderStatus.PARTIALLY_FILLED}:
            raise ValueError("Only pending or partially filled orders can be cancelled")
        cancelled = replace(order, status=OrderStatus.CANCELLED)
        if self.order_store is not None:
            self.order_store.update_order_status(cancelled, expected_status=order.status)
        self._orders[order_id] = cancelled
        return cancelled

    def get_order(self, order_id: str) -> PaperOrder | None:
        return self._orders.get(order_id)

    def list_orders(self) -> list[PaperOrder]:
        return list(self._orders.values())
