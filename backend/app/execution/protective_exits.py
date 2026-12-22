"""Paper-only candle-triggered protective exits for fill-backed positions.

Protection plans share the durable paper-order SQLite database when one is
configured, so restart recovery never silently drops an active stop or target.
"""
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, replace
from math import isfinite
from pathlib import Path

from backend.app.execution.models import OrderStatus
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.protocol import OrderSide
from backend.app.market_data.models import Candle


@dataclass(frozen=True, slots=True)
class ProtectiveExit:
    entry_order_id: str
    symbol: str
    entry_side: OrderSide
    stop_price: float
    target_price: float
    exit_order_id: str | None = None
    completed: bool = False
    completed_at: datetime | None = None


class PaperProtectiveExitManager:
    """Conservative stop/target simulation backed by PaperPortfolio fills.

    If a completed candle touches both stop and target, the stop is selected.
    Stop gaps are filled at the worse of the stop and candle open. Targets are
    filled at the target price. These are simulation rules, not live guarantees.
    """

    def __init__(self, portfolio: PaperPortfolio) -> None:
        if not isinstance(portfolio, PaperPortfolio):
            raise ValueError("A PaperPortfolio is required")
        self.portfolio = portfolio
        self._protections: dict[str, ProtectiveExit] = {}
        durable_journal = portfolio.order_store or portfolio.journal
        self._database_path = (
            durable_journal.database_path
            if durable_journal is not None
            and hasattr(durable_journal, "database_path") else None
        )
        if self._database_path is not None:
            self._initialize_store()
            self._protections = {
                plan.entry_order_id: plan for plan in self._load_plans()
            }

    def _connect(self):
        if self._database_path is None:
            raise RuntimeError("Durable protection storage is not configured")
        connection = sqlite3.connect(self._database_path, timeout=10)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize_store(self) -> None:
        Path(self._database_path).expanduser().resolve().parent.mkdir(
            parents=True, exist_ok=True
        )
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_protective_exits (
                    entry_order_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    entry_side TEXT NOT NULL,
                    stop_price REAL NOT NULL,
                    target_price REAL NOT NULL,
                    exit_order_id TEXT,
                    completed INTEGER NOT NULL DEFAULT 0,
                    payload TEXT NOT NULL,
                    completed_at_utc TEXT
                )
                """
            )
            columns = {
                row[1] for row in connection.execute(
                    "PRAGMA table_info(paper_protective_exits)"
                ).fetchall()
            }
            if "completed_at_utc" not in columns:
                connection.execute(
                    "ALTER TABLE paper_protective_exits ADD COLUMN completed_at_utc TEXT"
                )

    @staticmethod
    def _encode(plan: ProtectiveExit) -> str:
        return json.dumps({
            "entry_order_id": plan.entry_order_id,
            "symbol": plan.symbol,
            "entry_side": plan.entry_side.value,
            "stop_price": plan.stop_price,
            "target_price": plan.target_price,
            "exit_order_id": plan.exit_order_id,
            "completed": plan.completed,
            "completed_at": plan.completed_at.astimezone(timezone.utc).isoformat() if plan.completed_at else None,
        }, sort_keys=True, separators=(",", ":"))

    @staticmethod
    def _decode(payload: str) -> ProtectiveExit:
        item = json.loads(payload)
        return ProtectiveExit(
            entry_order_id=item["entry_order_id"], symbol=item["symbol"],
            entry_side=OrderSide(item["entry_side"]),
            stop_price=float(item["stop_price"]),
            target_price=float(item["target_price"]),
            exit_order_id=item["exit_order_id"],
            completed=bool(item["completed"]),
            completed_at=(datetime.fromisoformat(item["completed_at"]) if item.get("completed_at") else None),
        )

    def _load_plans(self) -> list[ProtectiveExit]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM paper_protective_exits ORDER BY rowid"
            ).fetchall()
        return [self._decode(row[0]) for row in rows]

    def _save_plan(self, plan: ProtectiveExit) -> None:
        if self._database_path is None:
            return
        encoded = self._encode(plan)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT symbol, entry_side, stop_price, target_price
                FROM paper_protective_exits WHERE entry_order_id = ?
                """, (plan.entry_order_id,)
            ).fetchone()
            if existing is None:
                connection.execute(
                    """
                    INSERT INTO paper_protective_exits
                    (entry_order_id, symbol, entry_side, stop_price,
                     target_price, exit_order_id, completed, payload, completed_at_utc)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (plan.entry_order_id, plan.symbol, plan.entry_side.value,
                     plan.stop_price, plan.target_price, plan.exit_order_id,
                     int(plan.completed), encoded,
                     plan.completed_at.astimezone(timezone.utc).isoformat() if plan.completed_at else None),
                )
            else:
                immutable = (
                    existing[0], existing[1], float(existing[2]), float(existing[3])
                )
                requested = (
                    plan.symbol, plan.entry_side.value,
                    plan.stop_price, plan.target_price
                )
                if immutable != requested:
                    raise ValueError(
                        "Persisted entry protection cannot be changed"
                    )
                connection.execute(
                    """
                    UPDATE paper_protective_exits
                    SET exit_order_id = ?, completed = ?, payload = ?, completed_at_utc = ?
                    WHERE entry_order_id = ?
                    """,
                    (plan.exit_order_id, int(plan.completed), encoded,
                     plan.completed_at.astimezone(timezone.utc).isoformat() if plan.completed_at else None,
                     plan.entry_order_id),
                )

    def list_plans(self) -> list[ProtectiveExit]:
        """Return durable protective lifecycle records for recovery."""
        return list(self._protections.values())

    def get_plan(self, entry_order_id: str) -> ProtectiveExit | None:
        return self._protections.get(entry_order_id)

    def register(
        self, entry_order_id: str, stop_price: float, target_price: float,
    ) -> ProtectiveExit:
        order = next(
            (item for item in self.portfolio.list_orders()
             if item.order_id == entry_order_id), None
        )
        if order is None:
            raise ValueError("Unknown paper entry order")
        if order.side not in {OrderSide.BUY, OrderSide.SELL}:
            raise ValueError("Unsupported entry side")
        if (
            isinstance(stop_price, bool) or not isinstance(stop_price, (int, float))
            or not isfinite(stop_price) or stop_price <= 0
            or isinstance(target_price, bool) or not isinstance(target_price, (int, float))
            or not isfinite(target_price) or target_price <= 0
        ):
            raise ValueError("Stop and target must be finite positive prices")
        if order.side is OrderSide.BUY and not stop_price < target_price:
            raise ValueError("Long protection requires stop below target")
        if order.side is OrderSide.SELL and not target_price < stop_price:
            raise ValueError("Short protection requires target below stop")
        existing = self._protections.get(entry_order_id)
        if existing is not None:
            if (existing.stop_price, existing.target_price) != (
                float(stop_price), float(target_price)
            ):
                raise ValueError(
                    "Entry protection is already registered with different levels"
                )
            return existing
        if any(
            not item.completed and item.symbol == order.symbol
            for item in self._protections.values()
        ):
            raise ValueError(
                "An active protective plan already exists for this symbol"
            )
        plan = ProtectiveExit(
            entry_order_id=entry_order_id, symbol=order.symbol,
            entry_side=order.side, stop_price=float(stop_price),
            target_price=float(target_price),
        )
        self._save_plan(plan)
        self._protections[entry_order_id] = plan
        return plan

    def process_completed_candle(self, candle: Candle) -> list[dict[str, object]]:
        if not isinstance(candle, Candle) or not candle.complete:
            raise ValueError("A completed candle is required")
        events: list[dict[str, object]] = []
        for entry_id, plan in list(self._protections.items()):
            if plan.completed or plan.symbol != candle.symbol or plan.exit_order_id:
                continue
            entry = next(
                (item for item in self.portfolio.list_orders()
                 if item.order_id == entry_id), None
            )
            if entry is None:
                continue
            if entry.status in {
                OrderStatus.CANCELLED, OrderStatus.REJECTED, OrderStatus.EXPIRED
            } and entry.filled_quantity == 0:
                updated_plan = replace(plan, completed=True)
                self._save_plan(updated_plan)
                self._protections[entry_id] = updated_plan
                continue
            position = self.portfolio.get_position(plan.symbol)
            if position.signed_quantity == 0:
                continue
            if position.quantity > entry.filled_quantity:
                raise RuntimeError(
                    "Open position exceeds the fills covered by this protection"
                )
            if plan.entry_side is OrderSide.BUY and position.signed_quantity < 0:
                raise RuntimeError(
                    "Position direction no longer matches protected entry"
                )
            if plan.entry_side is OrderSide.SELL and position.signed_quantity > 0:
                raise RuntimeError(
                    "Position direction no longer matches protected entry"
                )

            is_long = position.signed_quantity > 0
            stop_hit = candle.low <= plan.stop_price if is_long else candle.high >= plan.stop_price
            target_hit = candle.high >= plan.target_price if is_long else candle.low <= plan.target_price
            if not stop_hit and not target_hit:
                continue

            # Stop wins ambiguous OHLC bars. A stop gap is priced adversely.
            if stop_hit:
                exit_price = (
                    min(candle.open, plan.stop_price) if is_long
                    else max(candle.open, plan.stop_price)
                )
                reason = "STOP_LOSS"
            else:
                exit_price = plan.target_price
                reason = "TARGET"
            exit_side = OrderSide.SELL if is_long else OrderSide.BUY
            quantity = position.quantity
            if entry.status in {OrderStatus.PENDING, OrderStatus.PARTIALLY_FILLED}:
                self.portfolio.cancel_order(entry_id)
            exit_order = self.portfolio.submit_exit(
                plan.symbol, exit_side, quantity, limit_price=exit_price
            )
            self.portfolio.fill_order(
                exit_order.order_id, exit_price, quantity=quantity
            )
            final_position = self.portfolio.get_position(plan.symbol)
            updated_plan = ProtectiveExit(
                entry_order_id=entry_id, symbol=plan.symbol,
                entry_side=plan.entry_side, stop_price=plan.stop_price,
                target_price=plan.target_price, exit_order_id=exit_order.order_id,
                completed=final_position.signed_quantity == 0,
                completed_at=(candle.timestamp + timedelta(minutes=5)).astimezone(timezone.utc)
                if final_position.signed_quantity == 0 else None,
            )
            self._save_plan(updated_plan)
            self._protections[entry_id] = updated_plan
            events.append({
                "event": "PROTECTIVE_EXIT_FILLED", "reason": reason,
                "symbol": plan.symbol, "entry_order_id": entry_id,
                "exit_order_id": exit_order.order_id, "quantity": quantity,
                "fill_price": exit_price,
                "remaining_position": final_position.signed_quantity,
                "execution_mode": "PAPER",
            })
        return events
