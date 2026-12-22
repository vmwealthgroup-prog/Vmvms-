"""Deterministic next-completed-5m-candle paper market-fill simulator.

This module is paper-only. It never calls a venue or live order adapter.
"""
from __future__ import annotations

from datetime import datetime
import sqlite3
from math import isfinite
from pathlib import Path

from backend.app.execution.models import OrderStatus
from backend.app.execution.paper_signal_execution import PaperSignalExecutionService
from backend.app.market_data.models import Candle, validate_candle


class PaperNextCandleFillSimulator:
    """Fill eligible paper entries at the next completed candle open.

    The signal candle timestamp is persisted before the fill can be considered.
    A BUY receives adverse upward slippage; a SELL receives adverse downward
    slippage. Each order is filled at most once by this simulator. The broker
    itself continues to support explicit partial fills for other paper workflows.
    """

    def __init__(
        self, *, execution: PaperSignalExecutionService,
        database_path: str | Path, slippage_bps: float = 5.0,
    ) -> None:
        if not isinstance(execution, PaperSignalExecutionService):
            raise ValueError("A paper signal execution service is required")
        if (
            isinstance(slippage_bps, bool)
            or not isinstance(slippage_bps, (int, float))
            or not isfinite(slippage_bps)
            or slippage_bps < 0
            or slippage_bps > 500
        ):
            raise ValueError("Slippage must be between 0 and 500 basis points")
        self.execution = execution
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True
            )
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_fill_eligibility (
                    order_id TEXT PRIMARY KEY,
                    signal_id TEXT NOT NULL UNIQUE,
                    signal_candle_timestamp TEXT NOT NULL,
                    fill_candle_timestamp TEXT,
                    fill_price REAL
                )
                """
            )
        self.slippage_bps = float(slippage_bps)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def register_signal(
        self, *, signal_id: str, signal_candle_timestamp: datetime,
    ) -> None:
        """Persist the signal candle boundary for an already-submitted plan."""
        if (
            not isinstance(signal_candle_timestamp, datetime)
            or signal_candle_timestamp.tzinfo is None
            or signal_candle_timestamp.utcoffset() is None
        ):
            raise ValueError("Signal candle timestamp must be timezone-aware")
        plan = self.execution.plans.get(signal_id)
        if plan is None or plan.order_id is None:
            raise ValueError("Signal must have a submitted paper order")
        order = self.execution.portfolio.broker.get_order(plan.order_id)
        if order is None:
            raise ValueError("Submitted paper order is missing")
        if order.filled_quantity:
            raise ValueError("Cannot register a signal after its order has filled")
        encoded_time = signal_candle_timestamp.isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT signal_id, signal_candle_timestamp
                FROM paper_fill_eligibility WHERE order_id = ?
                """, (plan.order_id,)
            ).fetchone()
            if existing is not None:
                if existing != (signal_id, encoded_time):
                    raise ValueError("Order already has different fill eligibility metadata")
                return
            connection.execute(
                """
                INSERT INTO paper_fill_eligibility
                (order_id, signal_id, signal_candle_timestamp)
                VALUES (?, ?, ?)
                """, (plan.order_id, signal_id, encoded_time)
            )

    def process_completed_candle(self, candle: Candle) -> list[dict[str, object]]:
        """Fill orders only on a later completed 5m candle, never the signal bar."""
        validate_candle(candle)
        outcomes: list[dict[str, object]] = []
        with self._connect() as connection:
            eligible = connection.execute(
                """
                SELECT order_id, signal_id, signal_candle_timestamp
                FROM paper_fill_eligibility
                WHERE fill_candle_timestamp IS NULL
                ORDER BY rowid
                """
            ).fetchall()

        for order_id, signal_id, signal_time in eligible:
            plan = self.execution.plans.get(signal_id)
            order = self.execution.portfolio.broker.get_order(order_id)
            if plan is None or order is None:
                self.execution.portfolio.broker.pause_entries()
                raise RuntimeError("Fill eligibility references a missing plan or order")
            if candle.symbol.strip().upper() != plan.symbol:
                continue
            signal_timestamp = datetime.fromisoformat(signal_time)
            if candle.timestamp <= signal_timestamp:
                continue
            if order.status in {
                OrderStatus.FILLED, OrderStatus.CANCELLED,
                OrderStatus.REJECTED, OrderStatus.EXPIRED,
            } or order.remaining_quantity <= 0:
                # Do not invent a fill timestamp after a crash. The fill journal
                # does not yet bind its event to a candle, so require reconciliation.
                self.execution.portfolio.broker.pause_entries()
                raise RuntimeError(
                    "Paper order is terminal but its simulator fill record is missing; "
                    "entries paused for reconciliation"
                )

            direction = 1 if order.side.value == "BUY" else -1
            slippage = self.slippage_bps / 10000.0
            fill_price = candle.open * (1.0 + direction * slippage)
            fill_quantity = order.remaining_quantity
            self.execution.fill_entry(
                signal_id=signal_id, fill_price=fill_price,
                quantity=fill_quantity,
            )
            updated = self.execution.portfolio.broker.get_order(order_id)
            if updated is None or updated.filled_quantity < order.filled_quantity + fill_quantity:
                self.execution.portfolio.broker.pause_entries()
                raise RuntimeError("Paper fill was not durably confirmed")
            with self._connect() as connection:
                connection.execute(
                    """
                    UPDATE paper_fill_eligibility
                    SET fill_candle_timestamp = ?, fill_price = ?
                    WHERE order_id = ? AND fill_candle_timestamp IS NULL
                    """,
                    (candle.timestamp.isoformat(), fill_price, order_id),
                )
            outcomes.append({
                "event": "PAPER_ENTRY_FILLED",
                "signal_id": signal_id,
                "order_id": order_id,
                "symbol": plan.symbol,
                "side": order.side.value,
                "quantity": fill_quantity,
                "signal_candle_timestamp": signal_time,
                "fill_candle_timestamp": candle.timestamp.isoformat(),
                "reference_open": candle.open,
                "slippage_bps": self.slippage_bps,
                "fill_price": fill_price,
                "execution_mode": "PAPER",
            })
        return outcomes
