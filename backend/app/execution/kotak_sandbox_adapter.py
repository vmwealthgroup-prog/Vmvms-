"""Sandbox-only Kotak adapter contract.

The transport is injected by tests or an explicitly isolated sandbox harness.
This module does not import the Kotak SDK, read credentials, or connect to a
production endpoint. Never wire this adapter to the live application route.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from backend.app.execution.intent_store import (
    IntentState,
    SQLiteOrderIntentStore,
)
from backend.app.execution.live_order_safety import (
    BrokerOrderSnapshot,
    LiveLimitOrder,
    NormalizedOrderState,
    ReconciliationState,
    reconcile_order_intent,
)


class SandboxOrderTransport(Protocol):
    """Narrow fake/sandbox boundary; production transport is intentionally absent."""

    def place_order(self, payload: dict[str, object]) -> BrokerOrderSnapshot:
        ...

    def list_orders(self) -> list[BrokerOrderSnapshot]:
        ...


@dataclass(frozen=True, slots=True)
class SandboxSubmissionResult:
    state: str
    internal_order_id: str
    broker_order: BrokerOrderSnapshot | None
    message: str


class SandboxKotakAdapter:
    """Submit only through an injected non-production transport.

    Idempotency reservation is durable and happens before the transport call.
    A repeated key never causes a second placement. Any exception or uncertain
    response leaves a blocking UNKNOWN intent for explicit reconciliation.
    """

    def __init__(
        self,
        *,
        intent_store: SQLiteOrderIntentStore,
        transport: SandboxOrderTransport,
        sandbox_mode: bool = False,
    ) -> None:
        if sandbox_mode is not True:
            raise RuntimeError("Sandbox mode must be explicitly enabled")
        if not callable(getattr(transport, "place_order", None)):
            raise ValueError("An injected sandbox transport is required")
        if not callable(getattr(transport, "list_orders", None)):
            raise ValueError("Sandbox transport must support order reconciliation")
        self._intent_store = intent_store
        self._transport = transport

    @staticmethod
    def _payload(order: LiveLimitOrder) -> dict[str, object]:
        return {
            "client_order_id": order.client_order_id,
            "symbol": order.symbol,
            "exchange": order.exchange,
            "side": order.side,
            "quantity": order.quantity,
            "limit_price": str(order.limit_price),
            "product": "MIS",
            "order_type": "LIMIT",
        }

    def submit(self, order: LiveLimitOrder) -> SandboxSubmissionResult:
        if not isinstance(order, LiveLimitOrder):
            raise ValueError("A validated LiveLimitOrder is required")
        payload = self._payload(order)
        claim = self._intent_store.claim(order.client_order_id, payload)
        if not claim.created:
            return SandboxSubmissionResult(
                state="BLOCKED_DUPLICATE",
                internal_order_id=claim.intent.internal_order_id,
                broker_order=None,
                message=(
                    "This idempotency key already exists; no second placement was sent. "
                    "Reconcile the existing intent before any further action."
                ),
            )

        try:
            broker_order = self._transport.place_order(payload)
        except Exception as exc:
            self._intent_store.set_state(order.client_order_id, IntentState.UNKNOWN)
            return SandboxSubmissionResult(
                state="UNKNOWN",
                internal_order_id=claim.intent.internal_order_id,
                broker_order=None,
                message=f"Sandbox transport outcome is uncertain; reconcile before retrying ({type(exc).__name__}).",
            )

        if not isinstance(broker_order, BrokerOrderSnapshot):
            self._intent_store.set_state(order.client_order_id, IntentState.UNKNOWN)
            return SandboxSubmissionResult(
                state="UNKNOWN",
                internal_order_id=claim.intent.internal_order_id,
                broker_order=None,
                message="Sandbox response was not normalized; intent is blocked pending reconciliation.",
            )

        reconciliation = reconcile_order_intent(
            client_order_id=order.client_order_id,
            symbol=order.symbol,
            side=order.side,
            quantity=order.quantity,
            broker_orders=[broker_order],
        )
        if reconciliation.state is ReconciliationState.REJECTED:
            self._intent_store.set_state(order.client_order_id, IntentState.REJECTED)
            return SandboxSubmissionResult(
                state="REJECTED",
                internal_order_id=claim.intent.internal_order_id,
                broker_order=broker_order,
                message=reconciliation.message,
            )
        if reconciliation.state is not ReconciliationState.MATCHED:
            self._intent_store.set_state(order.client_order_id, IntentState.UNKNOWN)
            return SandboxSubmissionResult(
                state="UNKNOWN",
                internal_order_id=claim.intent.internal_order_id,
                broker_order=broker_order,
                message=reconciliation.message,
            )

        self._intent_store.set_state(order.client_order_id, IntentState.SUBMITTED)
        return SandboxSubmissionResult(
            state="SUBMITTED",
            internal_order_id=claim.intent.internal_order_id,
            broker_order=broker_order,
            message="Sandbox order accepted and matched to the durable local intent.",
        )

    def reconcile(self, order: LiveLimitOrder):
        intent = self._intent_store.get(order.client_order_id)
        if intent is None:
            raise ValueError("No durable order intent exists for this client_order_id")
        broker_orders = self._transport.list_orders()
        return reconcile_order_intent(
            client_order_id=order.client_order_id,
            symbol=order.symbol,
            side=order.side,
            quantity=order.quantity,
            broker_orders=broker_orders,
        )


def production_kotak_adapter_available() -> bool:
    """Hard-coded false until a separately reviewed production adapter exists."""
    return False
