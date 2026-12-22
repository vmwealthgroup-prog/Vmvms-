"""Validated Kotak Neo order request contract.

This module intentionally prepares SDK arguments but never sends an order.
Live submission remains locked pending the authenticated execution gateway,
risk manager, durable idempotency, audit trail and broker reconciliation.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from math import isfinite
from typing import Any

from backend.app.execution.protocol import OrderSide


_ALLOWED_SEGMENTS = {"nse_cm", "bse_cm", "nse_fo", "bse_fo", "mcx_fo", "nse_com"}
_ALLOWED_PRODUCTS = {"CNC", "NRML", "MIS", "MTF"}
_ALLOWED_ORDER_TYPES = {"L", "MKT", "SL", "SL-M"}
_ALLOWED_VALIDITY = {"DAY", "IOC"}


def _price_text(value: int | float | str | Decimal, field: str) -> str:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite non-negative price")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field} must be a finite non-negative price") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError(f"{field} must be a finite non-negative price")
    return format(parsed, "f")


@dataclass(frozen=True, slots=True)
class KotakOrderRequest:
    exchange_segment: str
    product: str
    order_type: str
    validity: str
    trading_symbol: str
    side: OrderSide
    quantity: int
    price: int | float | str | Decimal = "0"
    trigger_price: int | float | str | Decimal = "0"
    amo: bool = False
    disclosed_quantity: int = 0
    tag: str | None = None

    def __post_init__(self) -> None:
        if self.exchange_segment not in _ALLOWED_SEGMENTS:
            raise ValueError("Unsupported Kotak order exchange segment")
        if self.product not in _ALLOWED_PRODUCTS:
            raise ValueError("Unsupported Kotak product")
        if self.order_type not in _ALLOWED_ORDER_TYPES:
            raise ValueError("Unsupported Kotak order type")
        if self.validity not in _ALLOWED_VALIDITY:
            raise ValueError("Unsupported Kotak order validity")
        if self.exchange_segment == "mcx_fo" and self.validity != "DAY":
            raise ValueError("Kotak MCX orders support DAY validity only")
        if self.exchange_segment == "nse_com":
            if self.product not in {"MIS", "NRML"}:
                raise ValueError("Kotak NSE commodity orders require MIS or NRML")
            if self.order_type == "SL-M":
                raise ValueError("Kotak NSE commodity orders do not support SL-M")
        if not isinstance(self.trading_symbol, str) or not self.trading_symbol.strip():
            raise ValueError("Kotak trading symbol is required")
        if not isinstance(self.side, OrderSide):
            raise ValueError("Order side must be BUY or SELL")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity <= 0:
            raise ValueError("Order quantity must be a positive integer")
        if isinstance(self.disclosed_quantity, bool) or not isinstance(self.disclosed_quantity, int):
            raise ValueError("Disclosed quantity must be a non-negative integer")
        if self.disclosed_quantity < 0 or self.disclosed_quantity > self.quantity:
            raise ValueError("Disclosed quantity cannot exceed order quantity")
        if not isinstance(self.amo, bool):
            raise ValueError("AMO flag must be boolean")
        if self.tag is not None and (not isinstance(self.tag, str) or not self.tag.strip()):
            raise ValueError("Order tag must be non-blank when supplied")

        price = _price_text(self.price, "Order price")
        trigger = _price_text(self.trigger_price, "Trigger price")
        if self.order_type in {"L", "SL"} and Decimal(price) <= 0:
            raise ValueError("Limit and stop-limit orders require a positive price")
        if self.order_type in {"SL", "SL-M"} and Decimal(trigger) <= 0:
            raise ValueError("Stop orders require a positive trigger price")

    def to_sdk_kwargs(self) -> dict[str, str]:
        """Return the documented NeoAPI place_order arguments; do not submit them."""
        price = _price_text(self.price, "Order price")
        trigger = _price_text(self.trigger_price, "Trigger price")
        if self.order_type == "MKT":
            price = "0"
        return {
            "exchange_segment": self.exchange_segment,
            "product": self.product,
            "price": price,
            "order_type": self.order_type,
            "quantity": str(self.quantity),
            "validity": self.validity,
            "trading_symbol": self.trading_symbol.strip(),
            "transaction_type": "B" if self.side is OrderSide.BUY else "S",
            "amo": "YES" if self.amo else "NO",
            "disclosed_quantity": str(self.disclosed_quantity),
            "trigger_price": trigger,
            **({"tag": self.tag.strip()} if self.tag is not None else {}),
        }


class KotakOrderAdapter:
    """Fail-closed adapter boundary; no live SDK method is invoked in this release."""

    def __init__(self, client: Any | None = None, *, enabled: bool = False):
        self._client = client
        self._enabled = enabled

    @property
    def execution_available(self) -> bool:
        return False

    def prepare(self, request: KotakOrderRequest) -> dict[str, str]:
        if not isinstance(request, KotakOrderRequest):
            raise TypeError("A validated KotakOrderRequest is required")
        return request.to_sdk_kwargs()

    def submit(self, request: KotakOrderRequest) -> dict[str, Any]:
        self.prepare(request)
        raise RuntimeError(
            "Kotak live order submission is locked; request was validated but not sent"
        )

    def list_orders(self) -> list[dict[str, Any]]:
        raise RuntimeError(
            "Kotak live order-book access is not enabled in this adapter release"
        )
