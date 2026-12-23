"""Sandbox-only Kotak adapter contract with durable cancel reconciliation.

The transport is injected by tests or an isolated sandbox harness. No Kotak SDK,
credentials, production endpoint, or production network access is implemented.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import sqlite3
from typing import Protocol

from backend.app.execution.intent_store import IntentState, SQLiteOrderIntentStore
from backend.app.execution.live_order_safety import (
    BrokerOrderSnapshot,
    LiveLimitOrder,
    NormalizedOrderState,
    ReconciliationState,
    reconcile_order_intent,
)


class SandboxOrderTransport(Protocol):
    def place_order(self, payload: dict[str, object]) -> BrokerOrderSnapshot: ...
    def list_orders(self) -> list[BrokerOrderSnapshot]: ...
    def cancel_order(self, client_order_id: str) -> object: ...


@dataclass(frozen=True, slots=True)
class SandboxSubmissionResult:
    state: str
    internal_order_id: str
    broker_order: BrokerOrderSnapshot | None
    message: str


@dataclass(frozen=True, slots=True)
class SandboxCancelResult:
    state: str
    broker_order: BrokerOrderSnapshot | None
    message: str


@dataclass(frozen=True, slots=True)
class SandboxOrderEvent:
    event_id: int
    client_order_id: str
    broker_order_id: str | None
    state: NormalizedOrderState
    quantity: int
    filled_quantity: int
    average_fill_price: str | None
    observed_at: str


class SandboxKotakAdapter:
    """Injected sandbox transport with durable submit and cancel idempotency."""

    def __init__(
        self, *, intent_store: SQLiteOrderIntentStore,
        transport: SandboxOrderTransport, sandbox_mode: bool = False,
    ) -> None:
        if sandbox_mode is not True:
            raise RuntimeError("Sandbox mode must be explicitly enabled")
        for method in ("place_order", "list_orders", "cancel_order"):
            if not callable(getattr(transport, method, None)):
                raise ValueError(f"Sandbox transport must support {method}")
        self._intent_store = intent_store
        self._transport = transport
        self._database_path = intent_store.database_path
        with self._connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS sandbox_order_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_order_id TEXT NOT NULL,
                    snapshot_fingerprint TEXT NOT NULL,
                    broker_order_id TEXT,
                    state TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    filled_quantity INTEGER NOT NULL,
                    average_fill_price TEXT,
                    observed_at TEXT NOT NULL,
                    UNIQUE(client_order_id, snapshot_fingerprint)
                )
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_sandbox_order_events_client
                ON sandbox_order_events(client_order_id, event_id)
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS sandbox_cancel_intents (
                    client_order_id TEXT PRIMARY KEY,
                    state TEXT NOT NULL CHECK (
                        state IN ('REQUESTED', 'UNKNOWN', 'CANCELLED')
                    ),
                    detail TEXT NOT NULL DEFAULT ''
                )
            """)

    def _connect(self):
        connection = sqlite3.connect(self._database_path, timeout=10)
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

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
        claim = self._intent_store.claim(order.client_order_id, self._payload(order))
        if not claim.created:
            return SandboxSubmissionResult(
                "BLOCKED_DUPLICATE", claim.intent.internal_order_id, None,
                "This idempotency key already exists; no second placement was sent. Reconcile first.",
            )
        try:
            broker_order = self._transport.place_order(self._payload(order))
        except Exception as exc:
            self._intent_store.set_state(order.client_order_id, IntentState.UNKNOWN)
            return SandboxSubmissionResult(
                "UNKNOWN", claim.intent.internal_order_id, None,
                f"Sandbox transport outcome is uncertain; reconcile before retrying ({type(exc).__name__}).",
            )
        if not isinstance(broker_order, BrokerOrderSnapshot):
            self._intent_store.set_state(order.client_order_id, IntentState.UNKNOWN)
            return SandboxSubmissionResult(
                "UNKNOWN", claim.intent.internal_order_id, None,
                "Sandbox response was not normalized; intent remains blocked.",
            )
        result = reconcile_order_intent(
            client_order_id=order.client_order_id, symbol=order.symbol,
            side=order.side, quantity=order.quantity, broker_orders=[broker_order],
        )
        if result.state is ReconciliationState.REJECTED:
            self._intent_store.set_state(order.client_order_id, IntentState.REJECTED)
            return SandboxSubmissionResult("REJECTED", claim.intent.internal_order_id, broker_order, result.message)
        if result.state is not ReconciliationState.MATCHED:
            self._intent_store.set_state(order.client_order_id, IntentState.UNKNOWN)
            return SandboxSubmissionResult("UNKNOWN", claim.intent.internal_order_id, broker_order, result.message)
        self._intent_store.set_state(order.client_order_id, IntentState.SUBMITTED)
        return SandboxSubmissionResult(
            "SUBMITTED", claim.intent.internal_order_id, broker_order,
            "Sandbox order accepted and matched to the durable local intent.",
        )

    def _record_snapshot(self, snapshot: BrokerOrderSnapshot) -> None:
        """Append one normalized broker observation; identical replays are deduplicated."""
        fingerprint_payload = {
            "broker_order_id": snapshot.broker_order_id,
            "state": snapshot.state.value,
            "quantity": snapshot.quantity,
            "filled_quantity": snapshot.filled_quantity,
            "average_fill_price": (
                str(snapshot.average_fill_price)
                if snapshot.average_fill_price is not None else None
            ),
        }
        fingerprint = hashlib.sha256(
            json.dumps(fingerprint_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        observed_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO sandbox_order_events (
                    client_order_id, snapshot_fingerprint, broker_order_id,
                    state, quantity, filled_quantity, average_fill_price, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.client_order_id, fingerprint, snapshot.broker_order_id,
                    snapshot.state.value, snapshot.quantity, snapshot.filled_quantity,
                    fingerprint_payload["average_fill_price"], observed_at,
                ),
            )

    def list_order_events(self, client_order_id: str) -> list[SandboxOrderEvent]:
        if not isinstance(client_order_id, str) or not client_order_id.strip():
            raise ValueError("A client_order_id is required")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT event_id, client_order_id, broker_order_id, state,
                       quantity, filled_quantity, average_fill_price, observed_at
                FROM sandbox_order_events
                WHERE client_order_id = ? ORDER BY event_id
                """,
                (client_order_id,),
            ).fetchall()
        return [
            SandboxOrderEvent(
                event_id=row[0], client_order_id=row[1], broker_order_id=row[2],
                state=NormalizedOrderState(row[3]), quantity=row[4],
                filled_quantity=row[5], average_fill_price=row[6], observed_at=row[7],
            )
            for row in rows
        ]

    def reconcile(self, order: LiveLimitOrder):
        if self._intent_store.get(order.client_order_id) is None:
            raise ValueError("No durable order intent exists for this client_order_id")
        broker_orders = self._transport.list_orders()
        for snapshot in broker_orders:
            if isinstance(snapshot, BrokerOrderSnapshot) and snapshot.client_order_id == order.client_order_id:
                self._record_snapshot(snapshot)
        return reconcile_order_intent(
            client_order_id=order.client_order_id, symbol=order.symbol,
            side=order.side, quantity=order.quantity,
            broker_orders=broker_orders,
        )

    def cancel(self, order: LiveLimitOrder) -> SandboxCancelResult:
        """Request one sandbox cancellation and confirm it from a fresh order list.

        The durable cancel reservation is created before calling transport.
        Timeouts or non-cancelled snapshots remain UNKNOWN and cannot be retried
        automatically. This method is not exposed by the production application.
        """
        if not isinstance(order, LiveLimitOrder):
            raise ValueError("A validated LiveLimitOrder is required")
        intent = self._intent_store.get(order.client_order_id)
        if intent is None or intent.state is not IntentState.SUBMITTED:
            raise RuntimeError("Only a submitted, durably recorded sandbox order can be cancelled")

        before = self.reconcile(order)
        if before.state is not ReconciliationState.MATCHED or before.matched_order is None:
            return SandboxCancelResult("BLOCKED_RECONCILIATION", before.matched_order, before.message)
        if before.matched_order.state is not NormalizedOrderState.OPEN:
            return SandboxCancelResult(
                "ALREADY_FINAL", before.matched_order,
                "Broker order is not OPEN; no cancellation request was sent.",
            )

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT state FROM sandbox_cancel_intents WHERE client_order_id = ?",
                (order.client_order_id,),
            ).fetchone()
            if existing:
                return SandboxCancelResult(
                    "BLOCKED_DUPLICATE_CANCEL", before.matched_order,
                    f"Cancellation already recorded as {existing[0]}; do not send it again.",
                )
            connection.execute(
                "INSERT INTO sandbox_cancel_intents(client_order_id, state, detail) VALUES (?, 'REQUESTED', '')",
                (order.client_order_id,),
            )

        try:
            self._transport.cancel_order(order.client_order_id)
        except Exception as exc:
            with self._connect() as connection:
                connection.execute(
                    "UPDATE sandbox_cancel_intents SET state='UNKNOWN', detail=? WHERE client_order_id=?",
                    (type(exc).__name__, order.client_order_id),
                )
            return SandboxCancelResult(
                "UNKNOWN", None,
                f"Cancellation outcome is uncertain; reconcile manually before any further action ({type(exc).__name__}).",
            )

        after = self.reconcile(order)
        if (
            after.state is ReconciliationState.MATCHED
            and after.matched_order is not None
            and after.matched_order.state is NormalizedOrderState.CANCELLED
        ):
            with self._connect() as connection:
                connection.execute(
                    "UPDATE sandbox_cancel_intents SET state='CANCELLED', detail='Broker confirmed cancellation' WHERE client_order_id=?",
                    (order.client_order_id,),
                )
            return SandboxCancelResult("CANCELLED", after.matched_order, "Broker snapshot confirms cancellation.")
        with self._connect() as connection:
            connection.execute(
                "UPDATE sandbox_cancel_intents SET state='UNKNOWN', detail=? WHERE client_order_id=?",
                (after.state.value, order.client_order_id),
            )
        return SandboxCancelResult(
            "UNKNOWN", after.matched_order,
            "Broker has not confirmed cancellation; do not send another cancel request automatically.",
        )


def production_kotak_adapter_available() -> bool:
    """Hard-coded false until a separately reviewed production adapter exists."""
    return False
