from dataclasses import dataclass
from enum import StrEnum


class OrderStatus(StrEnum):
    PENDING = "PENDING"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCEL_PENDING = "CANCEL_PENDING"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


TERMINAL_ORDER_STATUSES = {
    OrderStatus.FILLED,
    OrderStatus.CANCELLED,
    OrderStatus.REJECTED,
    OrderStatus.EXPIRED,
}


@dataclass(frozen=True, slots=True)
class OrderUpdate:
    event_id: str
    order_id: str
    status: OrderStatus
    filled_quantity: int
    average_fill_price: float | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class ManagedOrder:
    order_id: str
    symbol: str
    quantity: int
    status: OrderStatus = OrderStatus.PENDING
    filled_quantity: int = 0
    average_fill_price: float | None = None
    rejection_reason: str | None = None

    @property
    def remaining_quantity(self) -> int:
        return self.quantity - self.filled_quantity
