"""Explicitly gated Kotak Neo production order adapter.

This adapter is not composed into the application or master switch yet.
It accepts only prevalidated LIMIT orders, reserves a durable idempotency
intent before the network call, and treats uncertain outcomes as UNKNOWN.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.app.execution.intent_store import IntentState, SQLiteOrderIntentStore
from backend.app.execution.kotak_order_contract import KotakOrderRequest
from backend.app.execution.live_order_safety import LiveLimitOrder
from backend.app.execution.protocol import OrderSide


_SEGMENT_EXCHANGE = {
    "nse_cm": "NSE",
    "nse_fo": "NFO",
    "bse_cm": "BSE",
    "bse_fo": "BFO",
    "mcx_fo": "MCX",
    "nse_com": "MCX",
}


@dataclass(frozen=True, slots=True)
class KotakProductionSubmission:
    state: str
    client_order_id: str
    internal_order_id: str | None
    broker_order_id: str | None
    message: str


class KotakProductionAdapter:
    """Thin official-SDK adapter; disabled unless explicitly constructed enabled.

    The application must still provide operator authentication, the master
    switch, fresh risk approval, protective-exit orchestration and reconciliation
    before composing this adapter into a live execution path.
    """

    def __init__(
        self,
        *,
        client: Any,
        intent_store: SQLiteOrderIntentStore,
        enabled: bool = False,
    ) -> None:
        if client is None:
            raise ValueError("An authenticated Kotak Neo client is required")
        if not callable(getattr(client, "place_order", None)):
            raise ValueError("Kotak client does not expose place_order")
        if not callable(getattr(client, "order_report", None)):
            raise ValueError("Kotak client does not expose order_report")
        self._client = client
        self._intent_store = intent_store
        self._enabled = enabled is True

    @property
    def execution_available(self) -> bool:
        return self._enabled

    @staticmethod
    def _validate_pair(
        request: KotakOrderRequest, risk_order: LiveLimitOrder
    ) -> None:
        if not isinstance(request, KotakOrderRequest):
            raise TypeError("A validated KotakOrderRequest is required")
        if not isinstance(risk_order, LiveLimitOrder):
            raise TypeError("A validated LiveLimitOrder risk record is required")
        if request.order_type != "L":
            raise ValueError("Production adapter currently accepts LIMIT orders only")
        expected_exchange = _SEGMENT_EXCHANGE.get(request.exchange_segment)
        if expected_exchange != risk_order.exchange:
            raise ValueError("Kotak segment does not match the validated risk exchange")
        if (
            request.trading_symbol.strip().upper() != risk_order.symbol.strip().upper()
            or request.side is not (OrderSide.BUY if risk_order.side == "BUY" else OrderSide.SELL)
            or request.quantity != risk_order.quantity
            or str(request.price) != str(risk_order.limit_price)
        ):
            raise ValueError("Broker request differs from the validated risk order")
        if request.tag and request.tag.strip() != risk_order.client_order_id:
            raise ValueError("Kotak order tag must match the durable client order ID")

    @staticmethod
    def _response_status(response: dict[str, Any]) -> str:
        data = response.get("data")
        nested_status = data.get("stat") or data.get("status") if isinstance(data, dict) else None
        return str(
            response.get("stat") or response.get("status") or nested_status or ""
        ).strip().lower()

    @staticmethod
    def _response_data(response: Any) -> dict[str, Any] | None:
        if not isinstance(response, dict):
            return None
        data = response.get("data")
        if isinstance(data, dict):
            nested = data.get("data")
            if isinstance(nested, dict):
                return nested
            if isinstance(nested, list) and nested and isinstance(nested[0], dict):
                return nested[0]
            return data
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return data[0]
        return response

    def submit(
        self, *, request: KotakOrderRequest, risk_order: LiveLimitOrder
    ) -> KotakProductionSubmission:
        self._validate_pair(request, risk_order)
        if not self._enabled:
            raise RuntimeError("Kotak production execution is disabled")
        payload = request.to_sdk_kwargs()
        payload["tag"] = risk_order.client_order_id
        reservation = self._intent_store.claim(
            risk_order.client_order_id,
            {
                "broker": "KOTAK_NEO",
                "payload": payload,
                "exchange": risk_order.exchange,
                "symbol": risk_order.symbol,
                "side": risk_order.side,
                "quantity": risk_order.quantity,
                "limit_price": str(risk_order.limit_price),
                "max_notional": str(risk_order.max_notional),
            },
        )
        if not reservation.created:
            return KotakProductionSubmission(
                state="BLOCKED_DUPLICATE",
                client_order_id=risk_order.client_order_id,
                internal_order_id=reservation.intent.internal_order_id,
                broker_order_id=None,
                message="This order intent already exists. Reconcile it; do not submit again.",
            )

        try:
            response = self._client.place_order(**payload)
        except Exception as exc:
            self._intent_store.set_state(
                risk_order.client_order_id, IntentState.UNKNOWN
            )
            return KotakProductionSubmission(
                state="UNKNOWN",
                client_order_id=risk_order.client_order_id,
                internal_order_id=reservation.intent.internal_order_id,
                broker_order_id=None,
                message=f"Kotak response is uncertain ({type(exc).__name__}); reconcile before retrying.",
            )

        if not isinstance(response, dict):
            self._intent_store.set_state(
                risk_order.client_order_id, IntentState.UNKNOWN
            )
            return KotakProductionSubmission(
                "UNKNOWN", risk_order.client_order_id,
                reservation.intent.internal_order_id, None,
                "Kotak returned an unrecognized response; reconcile before retrying.",
            )

        response_data = self._response_data(response) or {}
        status = self._response_status(response)
        if status in {"not_ok", "error", "rejected", "failure", "failed"}:
            self._intent_store.set_state(
                risk_order.client_order_id, IntentState.REJECTED
            )
            return KotakProductionSubmission(
                "REJECTED", risk_order.client_order_id,
                reservation.intent.internal_order_id, None,
                "Kotak explicitly rejected the order.",
            )

        broker_order_id = (
            response_data.get("nOrdNo")
            or response_data.get("order_id")
            or response_data.get("orderId")
        )
        if status not in {"ok", "success"} or not broker_order_id:
            self._intent_store.set_state(
                risk_order.client_order_id, IntentState.UNKNOWN
            )
            return KotakProductionSubmission(
                "UNKNOWN", risk_order.client_order_id,
                reservation.intent.internal_order_id, None,
                "Kotak response lacks a confirmed order ID/status; reconcile before retrying.",
            )

        self._intent_store.set_state(
            risk_order.client_order_id, IntentState.SUBMITTED
        )
        return KotakProductionSubmission(
            "SUBMITTED", risk_order.client_order_id,
            reservation.intent.internal_order_id, str(broker_order_id),
            "Kotak acknowledged the order; broker reconciliation is still required.",
        )

    def order_report(self, order_id: str | None = None) -> list[dict[str, Any]]:
        """Read the Kotak order book; never treats a missing order as retry permission."""
        if not self._enabled:
            raise RuntimeError("Kotak production order reporting is disabled")
        response = (
            self._client.order_report(order_id=order_id)
            if order_id else self._client.order_report()
        )
        if not isinstance(response, dict):
            raise RuntimeError("Kotak order report returned an unrecognized response")
        status = str(response.get("stat") or response.get("status") or "").lower()
        data = response.get("data")
        if isinstance(data, dict):
            status = str(data.get("stat") or status).lower()
            data = data.get("data")
        if status not in {"ok", "success"} or not isinstance(data, list):
            raise RuntimeError("Kotak order report was not confirmed successful")
        return [row for row in data if isinstance(row, dict)]
