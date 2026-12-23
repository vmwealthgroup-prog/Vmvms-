"""Pure validation and reconciliation primitives for a future Kotak adapter.

No SDK calls, credentials, network access, or order submission are implemented
here. The adapter must call these checks before any future broker integration.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Iterable


class NormalizedOrderState(StrEnum):
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    COMPLETE = "COMPLETE"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    UNKNOWN = "UNKNOWN"


class ReconciliationState(StrEnum):
    MATCHED = "MATCHED"
    REJECTED = "REJECTED"
    NOT_FOUND = "NOT_FOUND"
    AMBIGUOUS = "AMBIGUOUS"
    MISMATCH = "MISMATCH"


def _decimal(value: object, label: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite positive number")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"{label} must be a finite positive number") from exc
    if not result.is_finite() or result <= 0:
        raise ValueError(f"{label} must be a finite positive number")
    return result


@dataclass(frozen=True, slots=True)
class LiveLimitOrder:
    client_order_id: str
    symbol: str
    exchange: str
    side: str
    quantity: int
    limit_price: Decimal
    lot_size: int
    tick_size: Decimal
    max_notional: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.client_order_id, str) or not self.client_order_id.strip() or len(self.client_order_id) > 200:
            raise ValueError("A stable client_order_id is required")
        if not isinstance(self.symbol, str) or not self.symbol.strip() or len(self.symbol) > 64:
            raise ValueError("A valid trading symbol is required")
        if self.exchange not in {"NSE", "NFO", "BSE", "BFO", "MCX"}:
            raise ValueError("Unsupported exchange")
        if self.side not in {"BUY", "SELL"}:
            raise ValueError("Side must be BUY or SELL")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity < 1:
            raise ValueError("Quantity must be a positive integer")
        if isinstance(self.lot_size, bool) or not isinstance(self.lot_size, int) or self.lot_size < 1:
            raise ValueError("Lot size must be a positive integer")
        if self.quantity % self.lot_size:
            raise ValueError("Quantity must be a whole multiple of the instrument lot size")
        price = _decimal(self.limit_price, "limit_price")
        tick = _decimal(self.tick_size, "tick_size")
        ceiling = _decimal(self.max_notional, "max_notional")
        if price % tick != 0:
            raise ValueError("Limit price must align exactly to the instrument tick size")
        if price * self.quantity > ceiling:
            raise ValueError("Order notional exceeds the configured maximum")
        object.__setattr__(self, "limit_price", price)
        object.__setattr__(self, "tick_size", tick)
        object.__setattr__(self, "max_notional", ceiling)


@dataclass(frozen=True, slots=True)
class BrokerOrderSnapshot:
    client_order_id: str
    symbol: str
    side: str
    quantity: int
    state: NormalizedOrderState
    filled_quantity: int = 0
    average_fill_price: Decimal | None = None
    broker_order_id: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity < 1:
            raise ValueError("Broker order quantity must be a positive integer")
        if (
            isinstance(self.filled_quantity, bool)
            or not isinstance(self.filled_quantity, int)
            or self.filled_quantity < 0
            or self.filled_quantity > self.quantity
        ):
            raise ValueError("Broker filled quantity must be between zero and order quantity")
        if self.average_fill_price is not None:
            object.__setattr__(
                self, "average_fill_price",
                _decimal(self.average_fill_price, "average_fill_price"),
            )
        if self.filled_quantity > 0 and self.average_fill_price is None:
            raise ValueError("A positive filled quantity requires an average fill price")
        if self.filled_quantity == 0 and self.average_fill_price is not None:
            raise ValueError("An average fill price is not valid when filled quantity is zero")
        if self.state is NormalizedOrderState.PARTIALLY_FILLED and not (
            0 < self.filled_quantity < self.quantity
        ):
            raise ValueError("PARTIALLY_FILLED requires a positive fill below the total quantity")
        if self.state is NormalizedOrderState.COMPLETE and self.filled_quantity != self.quantity:
            raise ValueError("COMPLETE requires the full order quantity to be filled")
        if self.broker_order_id is not None and (
            not isinstance(self.broker_order_id, str) or not self.broker_order_id.strip()
        ):
            raise ValueError("Broker order ID must be a non-empty string when supplied")


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    state: ReconciliationState
    matched_order: BrokerOrderSnapshot | None
    message: str


def reconcile_order_intent(
    *,
    client_order_id: str,
    symbol: str,
    side: str,
    quantity: int,
    broker_orders: Iterable[BrokerOrderSnapshot],
) -> ReconciliationResult:
    """Match one durable local intent against a normalized broker snapshot.

    Missing or duplicate broker matches are never interpreted as permission
    to retry. Callers must keep the intent blocked pending further review.
    """
    matches = [
        order for order in broker_orders
        if order.client_order_id == client_order_id
    ]
    if not matches:
        return ReconciliationResult(
            ReconciliationState.NOT_FOUND, None,
            "Broker snapshot contains no matching order; do not retry automatically.",
        )
    if len(matches) != 1:
        return ReconciliationResult(
            ReconciliationState.AMBIGUOUS, None,
            "Multiple broker orders share this client order ID; manual reconciliation is required.",
        )
    order = matches[0]
    if (
        order.symbol != symbol
        or order.side != side
        or order.quantity != quantity
    ):
        return ReconciliationResult(
            ReconciliationState.MISMATCH, order,
            "Broker order details differ from the durable local intent; block further execution.",
        )
    if order.state is NormalizedOrderState.REJECTED:
        return ReconciliationResult(
            ReconciliationState.REJECTED, order,
            "Broker confirms rejection; retain the audit record and require a new approved intent.",
        )
    if order.state is NormalizedOrderState.UNKNOWN:
        return ReconciliationResult(
            ReconciliationState.AMBIGUOUS, order,
            "Broker order state is unknown; do not retry automatically.",
        )
    return ReconciliationResult(
        ReconciliationState.MATCHED, order,
        "Broker order uniquely matches the durable local intent.",
    )
