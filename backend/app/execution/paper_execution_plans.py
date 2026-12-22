"""Durable paper-entry plans persisted before any simulated order is submitted.

The plan captures the signal identity and immutable protective levels before
order creation, so a restart cannot lose the intended stop/target relationship.
This module has no live-broker capability.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from pathlib import Path
import sqlite3

from backend.app.execution.protocol import OrderSide


class PaperPlanState(StrEnum):
    RESERVED = "RESERVED"
    SUBMITTED = "SUBMITTED"
    PROTECTED = "PROTECTED"
    COMPLETED = "COMPLETED"


@dataclass(frozen=True, slots=True)
class PaperEntryPlan:
    signal_id: str
    idempotency_key: str
    symbol: str
    side: OrderSide
    quantity: int
    entry_reference: float
    stop_price: float
    target_price: float
    order_id: str | None
    state: PaperPlanState


class SQLitePaperEntryPlanStore:
    """Store immutable signal/order/protection metadata in SQLite.

    A signal can reserve only one plan. Replaying the same signal and exact
    details returns the existing plan; changing any detail is rejected.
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
                CREATE TABLE IF NOT EXISTS paper_entry_plans (
                    signal_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    entry_reference REAL NOT NULL,
                    stop_price REAL NOT NULL,
                    target_price REAL NOT NULL,
                    order_id TEXT UNIQUE,
                    state TEXT NOT NULL CHECK (
                        state IN ('RESERVED', 'SUBMITTED', 'PROTECTED', 'COMPLETED')
                    )
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @staticmethod
    def _validate(
        signal_id: str, idempotency_key: str, symbol: str, side: OrderSide,
        quantity: int, entry_reference: float, stop_price: float,
        target_price: float,
    ) -> None:
        for value, name in (
            (signal_id, "signal_id"), (idempotency_key, "idempotency_key"),
            (symbol, "symbol"),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required")
        if len(signal_id) > 200 or len(idempotency_key) > 200:
            raise ValueError("Signal identity is too long")
        if not isinstance(side, OrderSide):
            raise ValueError("Unsupported paper plan side")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValueError("Plan quantity must be a positive integer")
        for value, name in (
            (entry_reference, "entry_reference"), (stop_price, "stop_price"),
            (target_price, "target_price"),
        ):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not isfinite(value) or value <= 0):
                raise ValueError(f"{name} must be finite and positive")
        if side is OrderSide.BUY and not stop_price < entry_reference < target_price:
            raise ValueError("Long plan requires stop < entry < target")
        if side is OrderSide.SELL and not target_price < entry_reference < stop_price:
            raise ValueError("Short plan requires target < entry < stop")

    @staticmethod
    def _from_row(row: tuple[object, ...]) -> PaperEntryPlan:
        return PaperEntryPlan(
            signal_id=str(row[0]), idempotency_key=str(row[1]),
            symbol=str(row[2]), side=OrderSide(str(row[3])),
            quantity=int(row[4]), entry_reference=float(row[5]),
            stop_price=float(row[6]), target_price=float(row[7]),
            order_id=None if row[8] is None else str(row[8]),
            state=PaperPlanState(str(row[9])),
        )

    def reserve(
        self, *, signal_id: str, idempotency_key: str, symbol: str,
        side: OrderSide, quantity: int, entry_reference: float,
        stop_price: float, target_price: float,
    ) -> tuple[PaperEntryPlan, bool]:
        self._validate(
            signal_id, idempotency_key, symbol, side, quantity,
            entry_reference, stop_price, target_price,
        )
        requested = (
            signal_id, idempotency_key, symbol.strip().upper(), side.value,
            quantity, float(entry_reference), float(stop_price), float(target_price),
        )
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT signal_id, idempotency_key, symbol, side, quantity,
                       entry_reference, stop_price, target_price, order_id, state
                FROM paper_entry_plans WHERE signal_id = ? OR idempotency_key = ?
                """,
                (signal_id, idempotency_key),
            ).fetchone()
            if row is not None:
                existing = self._from_row(row)
                immutable = (
                    existing.signal_id, existing.idempotency_key, existing.symbol,
                    existing.side.value, existing.quantity, existing.entry_reference,
                    existing.stop_price, existing.target_price,
                )
                if immutable != requested:
                    raise ValueError("Signal already has a different immutable paper plan")
                return existing, False
            connection.execute(
                """
                INSERT INTO paper_entry_plans
                (signal_id, idempotency_key, symbol, side, quantity,
                 entry_reference, stop_price, target_price, order_id, state)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (*requested, PaperPlanState.RESERVED.value),
            )
            return PaperEntryPlan(
                signal_id=signal_id, idempotency_key=idempotency_key,
                symbol=symbol.strip().upper(), side=side, quantity=quantity,
                entry_reference=float(entry_reference), stop_price=float(stop_price),
                target_price=float(target_price), order_id=None,
                state=PaperPlanState.RESERVED,
            ), True

    def attach_order(self, signal_id: str, order_id: str) -> PaperEntryPlan:
        if not isinstance(order_id, str) or not order_id.strip():
            raise ValueError("Paper order ID is required")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT signal_id, idempotency_key, symbol, side, quantity,
                       entry_reference, stop_price, target_price, order_id, state
                FROM paper_entry_plans WHERE signal_id = ?
                """, (signal_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Unknown paper signal plan")
            plan = self._from_row(row)
            if plan.order_id == order_id:
                return plan
            if plan.order_id is not None:
                raise ValueError("Paper plan is already linked to a different order")
            if plan.state is not PaperPlanState.RESERVED:
                raise ValueError("Only a reserved paper plan can be linked to an order")
            connection.execute(
                """
                UPDATE paper_entry_plans SET order_id = ?, state = ?
                WHERE signal_id = ? AND order_id IS NULL AND state = ?
                """,
                (
                    order_id, PaperPlanState.SUBMITTED.value,
                    signal_id, PaperPlanState.RESERVED.value,
                ),
            )
        return self.get(signal_id)  # type: ignore[return-value]

    def set_state(self, signal_id: str, state: PaperPlanState) -> PaperEntryPlan:
        if not isinstance(state, PaperPlanState):
            raise ValueError("A valid paper plan state is required")
        allowed = {
            PaperPlanState.RESERVED: {PaperPlanState.SUBMITTED},
            PaperPlanState.SUBMITTED: {PaperPlanState.PROTECTED, PaperPlanState.COMPLETED},
            PaperPlanState.PROTECTED: {PaperPlanState.COMPLETED},
            PaperPlanState.COMPLETED: set(),
        }
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT signal_id, idempotency_key, symbol, side, quantity,
                       entry_reference, stop_price, target_price, order_id, state
                FROM paper_entry_plans WHERE signal_id = ?
                """, (signal_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Unknown paper signal plan")
            plan = self._from_row(row)
            if plan.state != state and state not in allowed[plan.state]:
                raise ValueError(
                    f"Invalid paper plan transition: {plan.state.value} -> {state.value}"
                )
            if state in {PaperPlanState.SUBMITTED, PaperPlanState.PROTECTED} and not plan.order_id:
                raise ValueError("A paper order must be linked before protection state")
            connection.execute(
                "UPDATE paper_entry_plans SET state = ? WHERE signal_id = ?",
                (state.value, signal_id),
            )
        return self.get(signal_id)  # type: ignore[return-value]

    def get(self, signal_id: str) -> PaperEntryPlan | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT signal_id, idempotency_key, symbol, side, quantity,
                       entry_reference, stop_price, target_price, order_id, state
                FROM paper_entry_plans WHERE signal_id = ?
                """, (signal_id,)
            ).fetchone()
        return None if row is None else self._from_row(row)

    def list_plans(self) -> list[PaperEntryPlan]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT signal_id, idempotency_key, symbol, side, quantity,
                       entry_reference, stop_price, target_price, order_id, state
                FROM paper_entry_plans ORDER BY rowid
                """
            ).fetchall()
        return [self._from_row(row) for row in rows]
