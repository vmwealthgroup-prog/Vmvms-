"""Durable idempotency reservations for paper order intents.

This store is deliberately broker-agnostic and has no network or order-placement
capability. Integrate it before any execution adapter is allowed to submit.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
import json
from pathlib import Path
import sqlite3
from uuid import uuid4


class IntentState(StrEnum):
    RESERVED = "RESERVED"
    SUBMITTED = "SUBMITTED"
    UNKNOWN = "UNKNOWN"
    REJECTED = "REJECTED"


@dataclass(frozen=True, slots=True)
class OrderIntent:
    idempotency_key: str
    request_fingerprint: str
    internal_order_id: str
    state: IntentState


@dataclass(frozen=True, slots=True)
class IntentClaim:
    intent: OrderIntent
    created: bool


class SQLiteOrderIntentStore:
    """Atomically reserve one immutable order intent per idempotency key.

    Repeated identical requests return the original reservation. Reusing a key
    with different order details is rejected. UNKNOWN reservations remain
    blocking until an explicit reconciliation decision changes their state.
    """

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True
            )
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS order_intents (
                    idempotency_key TEXT PRIMARY KEY,
                    request_fingerprint TEXT NOT NULL,
                    internal_order_id TEXT NOT NULL UNIQUE,
                    state TEXT NOT NULL CHECK (
                        state IN ('RESERVED', 'SUBMITTED', 'UNKNOWN', 'REJECTED')
                    )
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @staticmethod
    def _fingerprint(request: dict[str, object]) -> str:
        if not isinstance(request, dict) or not request:
            raise ValueError("A non-empty order request is required")
        try:
            encoded = json.dumps(
                request, sort_keys=True, separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("Order request must contain finite JSON values") from exc
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def claim(
        self, idempotency_key: str, request: dict[str, object]
    ) -> IntentClaim:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValueError("A non-empty idempotency key is required")
        if len(idempotency_key) > 200:
            raise ValueError("Idempotency key is too long")
        fingerprint = self._fingerprint(request)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT idempotency_key, request_fingerprint,
                       internal_order_id, state
                FROM order_intents WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
            if row is not None:
                if row[1] != fingerprint:
                    raise ValueError(
                        "Idempotency key was already used for a different order request"
                    )
                return IntentClaim(
                    OrderIntent(row[0], row[1], row[2], IntentState(row[3])),
                    created=False,
                )

            intent = OrderIntent(
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint,
                internal_order_id=str(uuid4()),
                state=IntentState.RESERVED,
            )
            connection.execute(
                """
                INSERT INTO order_intents
                (idempotency_key, request_fingerprint, internal_order_id, state)
                VALUES (?, ?, ?, ?)
                """,
                (
                    intent.idempotency_key, intent.request_fingerprint,
                    intent.internal_order_id, intent.state.value,
                ),
            )
            return IntentClaim(intent, created=True)

    def set_state(
        self, idempotency_key: str, state: IntentState
    ) -> OrderIntent:
        if not isinstance(state, IntentState):
            raise ValueError("A valid intent state is required")
        allowed = {
            IntentState.RESERVED: {IntentState.SUBMITTED, IntentState.UNKNOWN, IntentState.REJECTED},
            IntentState.UNKNOWN: {IntentState.SUBMITTED, IntentState.REJECTED},
            IntentState.SUBMITTED: set(),
            IntentState.REJECTED: set(),
        }
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT idempotency_key, request_fingerprint,
                       internal_order_id, state
                FROM order_intents WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
            if row is None:
                raise ValueError("Unknown order intent")
            current = IntentState(row[3])
            if current == state:
                return OrderIntent(row[0], row[1], row[2], current)
            if state not in allowed[current]:
                raise ValueError(
                    f"Invalid order intent transition: {current.value} -> {state.value}"
                )
            connection.execute(
                "UPDATE order_intents SET state = ? WHERE idempotency_key = ? AND state = ?",
                (state.value, idempotency_key, current.value),
            )
            return OrderIntent(row[0], row[1], row[2], state)

    def get(self, idempotency_key: str) -> OrderIntent | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT idempotency_key, request_fingerprint,
                       internal_order_id, state
                FROM order_intents WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
        if row is None:
            return None
        return OrderIntent(row[0], row[1], row[2], IntentState(row[3]))
