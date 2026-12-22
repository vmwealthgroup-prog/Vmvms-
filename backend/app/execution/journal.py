"""Durable SQLite append-only journal for confirmed execution fills.

The journal is intentionally limited to immutable fills. It does not persist
broker sessions, credentials, pending orders, cash, margin or live execution.
"""
import json
import sqlite3
from math import isfinite
from pathlib import Path

from backend.app.execution.positions import ExecutionFill, ExecutionMode
from backend.app.execution.protocol import OrderSide


class SQLiteFillJournal:
    """Persist confirmed fills with a unique fill ID and deterministic replay."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS execution_fills (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    fill_id TEXT NOT NULL UNIQUE,
                    order_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    price REAL NOT NULL,
                    execution_mode TEXT NOT NULL,
                    multiplier REAL NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @staticmethod
    def _validate_fill(fill: ExecutionFill) -> None:
        if not isinstance(fill, ExecutionFill):
            raise ValueError("A valid execution fill is required")
        if not isinstance(fill.fill_id, str) or not fill.fill_id.strip() or not isinstance(fill.order_id, str) or not fill.order_id.strip() or not isinstance(fill.symbol, str) or not fill.symbol.strip():
            raise ValueError("Fill ID, order ID and symbol are required")
        if not isinstance(fill.side, OrderSide) or not isinstance(fill.execution_mode, ExecutionMode):
            raise ValueError("Unsupported fill side or execution mode")
        if isinstance(fill.quantity, bool) or not isinstance(fill.quantity, int) or fill.quantity <= 0:
            raise ValueError("Fill quantity must be a positive integer")
        if isinstance(fill.price, bool) or not isinstance(fill.price, (int, float)) or not isfinite(fill.price) or fill.price <= 0:
            raise ValueError("Fill price must be finite and positive")
        if isinstance(fill.multiplier, bool) or not isinstance(fill.multiplier, (int, float)) or not isfinite(fill.multiplier) or fill.multiplier <= 0:
            raise ValueError("Fill multiplier must be finite and positive")

    @staticmethod
    def _payload(fill: ExecutionFill) -> dict[str, object]:
        return {
            "fill_id": fill.fill_id,
            "order_id": fill.order_id,
            "symbol": fill.symbol,
            "side": fill.side.value,
            "quantity": fill.quantity,
            "price": fill.price,
            "execution_mode": fill.execution_mode.value,
            "multiplier": fill.multiplier,
        }

    def append(self, fill: ExecutionFill) -> bool:
        """Append once. Return False for an identical duplicate; reject ID reuse."""
        self._validate_fill(fill)
        payload = self._payload(fill)
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT payload FROM execution_fills WHERE fill_id = ?",
                (fill.fill_id,),
            ).fetchone()
            if existing is not None:
                if existing[0] != encoded:
                    raise ValueError("Fill ID already exists with different journal data")
                return False
            connection.execute(
                """
                INSERT INTO execution_fills
                (fill_id, order_id, symbol, side, quantity, price,
                 execution_mode, multiplier, payload)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fill.fill_id, fill.order_id, fill.symbol, fill.side.value,
                    fill.quantity, fill.price, fill.execution_mode.value,
                    fill.multiplier, encoded,
                ),
            )
        return True

    def load_fills(self) -> list[ExecutionFill]:
        """Return all confirmed fills in original commit order for replay."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM execution_fills ORDER BY sequence ASC"
            ).fetchall()
        fills: list[ExecutionFill] = []
        for (encoded,) in rows:
            item = json.loads(encoded)
            fills.append(
                ExecutionFill(
                    fill_id=item["fill_id"],
                    order_id=item["order_id"],
                    symbol=item["symbol"],
                    side=OrderSide(item["side"]),
                    quantity=item["quantity"],
                    price=item["price"],
                    execution_mode=ExecutionMode(item["execution_mode"]),
                    multiplier=item["multiplier"],
                )
            )
        return fills

    def count(self) -> int:
        with self._connect() as connection:
            return int(connection.execute("SELECT COUNT(*) FROM execution_fills").fetchone()[0])


class SQLitePaperOrderStore(SQLiteFillJournal):
    """Persist paper order state and confirmed fills in one SQLite transaction."""

    def __init__(self, database_path: str | Path) -> None:
        super().__init__(database_path)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_orders (
                    order_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    limit_price REAL,
                    status TEXT NOT NULL,
                    filled_quantity INTEGER NOT NULL,
                    average_fill_price REAL
                )
                """
            )

    @staticmethod
    def _order_values(order: object) -> tuple[object, ...]:
        return (
            order.order_id, order.symbol, order.side.value, order.quantity,
            order.limit_price, order.status.value, order.filled_quantity,
            order.average_fill_price,
        )

    def save_order(self, order: object) -> None:
        """Insert a new order exactly once; never overwrite an existing identity."""
        values = self._order_values(order)
        with self._connect() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO paper_orders
                    (order_id, symbol, side, quantity, limit_price, status,
                     filled_quantity, average_fill_price)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values,
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(
                    "Paper order ID already exists; existing durable order was not modified"
                ) from exc

    def record_fill(self, order: object, fill: ExecutionFill) -> None:
        """Atomically persist a fill only if its order version is still current."""
        self._validate_fill(fill)
        if fill.execution_mode is not ExecutionMode.PAPER:
            raise ValueError("Paper order store refuses non-paper fills")
        payload = self._payload(fill)
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        with self._connect() as connection:
            # Serialize writers before reading the order version. This prevents
            # two stale broker instances from both filling the same remaining qty.
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT payload FROM execution_fills WHERE fill_id = ?",
                (fill.fill_id,),
            ).fetchone()
            if existing is not None:
                if existing[0] != encoded:
                    raise ValueError("Fill ID already exists with different journal data")
                raise ValueError("Fill event already recorded")

            current = connection.execute(
                """
                SELECT symbol, side, quantity, filled_quantity, status
                FROM paper_orders WHERE order_id = ?
                """,
                (order.order_id,),
            ).fetchone()
            if current is None:
                raise ValueError("Cannot record a fill for an order missing from durable storage")
            previous_filled = order.filled_quantity - fill.quantity
            expected_prior_status = (
                "PENDING" if previous_filled == 0 else "PARTIALLY_FILLED"
            )
            if (
                current[0] != order.symbol
                or current[1] != order.side.value
                or current[2] != order.quantity
                or current[3] != previous_filled
                or current[4] != expected_prior_status
                or fill.order_id != order.order_id
                or fill.symbol != order.symbol
                or fill.side is not order.side
                or fill.quantity <= 0
                or order.filled_quantity > order.quantity
            ):
                raise ValueError("Stale or inconsistent paper order update; reload before filling")

            connection.execute(
                """
                INSERT INTO execution_fills
                (fill_id, order_id, symbol, side, quantity, price,
                 execution_mode, multiplier, payload)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fill.fill_id, fill.order_id, fill.symbol, fill.side.value,
                    fill.quantity, fill.price, fill.execution_mode.value,
                    fill.multiplier, encoded,
                ),
            )
            updated = connection.execute(
                """
                UPDATE paper_orders
                SET status = ?, filled_quantity = ?, average_fill_price = ?
                WHERE order_id = ? AND filled_quantity = ? AND status = ?
                """,
                (
                    order.status.value, order.filled_quantity,
                    order.average_fill_price, order.order_id, previous_filled,
                    expected_prior_status,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("Paper order changed during fill; reload before retrying")

    def update_order_status(self, order: object, expected_status: object) -> None:
        """Persist a non-fill lifecycle transition using compare-and-set."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                """
                SELECT symbol, side, quantity, filled_quantity, status,
                       average_fill_price
                FROM paper_orders WHERE order_id = ?
                """,
                (order.order_id,),
            ).fetchone()
            if current is None:
                raise ValueError("Cannot update an order missing from durable storage")
            if (
                current[0] != order.symbol
                or current[1] != order.side.value
                or current[2] != order.quantity
                or current[3] != order.filled_quantity
                or current[4] != expected_status.value
                or current[5] != order.average_fill_price
            ):
                raise ValueError("Stale paper order lifecycle update; reload before retrying")
            updated = connection.execute(
                """
                UPDATE paper_orders SET status = ?
                WHERE order_id = ? AND status = ? AND filled_quantity = ?
                """,
                (
                    order.status.value, order.order_id,
                    expected_status.value, order.filled_quantity,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("Paper order changed during lifecycle update")

    def load_orders(self) -> list[object]:
        from backend.app.execution.models import OrderStatus
        from backend.app.execution.paper_broker import PaperOrder

        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT order_id, symbol, side, quantity, limit_price, status,
                       filled_quantity, average_fill_price
                FROM paper_orders ORDER BY rowid ASC
                """
            ).fetchall()
        return [
            PaperOrder(
                order_id=row[0], symbol=row[1], side=OrderSide(row[2]),
                quantity=row[3], limit_price=row[4], status=OrderStatus(row[5]),
                filled_quantity=row[6], average_fill_price=row[7],
            )
            for row in rows
        ]
