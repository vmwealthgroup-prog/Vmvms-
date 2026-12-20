from dataclasses import dataclass
from enum import StrEnum
from uuid import uuid4


class OrderSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


@dataclass(frozen=True, slots=True)
class PaperOrder:
    order_id: str
    symbol: str
    side: OrderSide
    quantity: int
    limit_price: float | None
    status: str = "PENDING"


class PaperBroker:
    """In-memory paper broker. It has no network or live-broker capability."""

    def __init__(self, trading_mode: str = "PAPER") -> None:
        if trading_mode.upper() != "PAPER":
            raise ValueError("PaperBroker refuses non-PAPER execution mode")
        self._orders: dict[str, PaperOrder] = {}
        self._entries_paused = False

    @property
    def entries_paused(self) -> bool:
        return self._entries_paused

    def pause_entries(self) -> None:
        self._entries_paused = True

    def resume_entries(self) -> None:
        self._entries_paused = False

    def submit(self, symbol: str, side: OrderSide, quantity: int, limit_price: float | None = None) -> PaperOrder:
        if self._entries_paused:
            raise ValueError("Paper entries are paused by the kill switch")
        if not symbol.strip():
            raise ValueError("Symbol is required")
        if quantity <= 0:
            raise ValueError("Quantity must be positive")
        if limit_price is not None and limit_price <= 0:
            raise ValueError("Limit price must be positive")
        order = PaperOrder(str(uuid4()), symbol, side, quantity, limit_price)
        self._orders[order.order_id] = order
        return order

    def list_orders(self) -> list[PaperOrder]:
        return list(self._orders.values())
