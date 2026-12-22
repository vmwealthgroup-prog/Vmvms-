"""Durable, idempotent paper-trade outcome ledger for risk-state recovery.

Only fully closed trade outcomes belong here. Order fills and partial exits must
first be reconciled into one completed trade; this store never infers a trade
from raw fills and is not wired to order submission.
"""
from dataclasses import dataclass
from datetime import date, datetime, timezone
import sqlite3
from math import isfinite
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class DailyRiskSnapshot:
    trading_date: str
    realized_pnl: float
    closed_trades_today: int
    consecutive_losses: int
    last_closed_at: str | None


class SQLitePaperRiskLedger:
    """Persist completed paper-trade outcomes with duplicate protection."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True
            )
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_trade_outcomes (
                    trade_id TEXT PRIMARY KEY,
                    closed_at TEXT NOT NULL,
                    trading_date TEXT NOT NULL,
                    realized_pnl REAL NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_paper_trade_outcomes_closed "
                "ON paper_trade_outcomes(closed_at DESC)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.database_path, timeout=10)

    @staticmethod
    def _validate(trade_id: object, closed_at: object, realized_pnl: object):
        if not isinstance(trade_id, str) or not trade_id.strip():
            raise ValueError("trade_id is required")
        if not isinstance(closed_at, datetime) or closed_at.tzinfo is None:
            raise ValueError("closed_at must be a timezone-aware datetime")
        if isinstance(realized_pnl, bool) or not isinstance(realized_pnl, (int, float)) or not isfinite(realized_pnl):
            raise ValueError("realized_pnl must be finite")
        timestamp = closed_at.astimezone(timezone.utc)
        return timestamp, float(realized_pnl)

    def record_closed_trade(
        self, trade_id: str, *, closed_at: datetime, realized_pnl: float
    ) -> bool:
        """Record one fully closed trade. Exact retries are idempotent."""
        timestamp, pnl = self._validate(trade_id, closed_at, realized_pnl)
        normalized_id = trade_id.strip()
        encoded_time = timestamp.isoformat(timespec="microseconds")
        trading_date = timestamp.astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
        payload = f"{normalized_id}|{encoded_time}|{pnl!r}"
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT payload FROM paper_trade_outcomes WHERE trade_id = ?",
                (normalized_id,),
            ).fetchone()
            if existing is not None:
                if existing[0] != payload:
                    raise ValueError("Trade ID already exists with different outcome data")
                return False
            connection.execute(
                """
                INSERT INTO paper_trade_outcomes
                (trade_id, closed_at, trading_date, realized_pnl, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (normalized_id, encoded_time, trading_date, pnl, payload),
            )
        return True

    def snapshot(self, *, trading_date: date | None = None) -> DailyRiskSnapshot:
        """Return India exchange-day realized P&L and the all-session loss streak."""
        exchange_tz = ZoneInfo("Asia/Kolkata")
        day = trading_date or datetime.now(exchange_tz).date()
        if not isinstance(day, date) or isinstance(day, datetime):
            raise ValueError("trading_date must be a date")
        with self._connect() as connection:
            daily = connection.execute(
                """
                SELECT COALESCE(SUM(realized_pnl), 0.0), COUNT(*)
                FROM paper_trade_outcomes WHERE trading_date = ?
                """,
                (day.isoformat(),),
            ).fetchone()
            rows = connection.execute(
                "SELECT realized_pnl, closed_at FROM paper_trade_outcomes "
                "ORDER BY closed_at DESC, trade_id DESC"
            ).fetchall()
        streak = 0
        for pnl, _ in rows:
            if float(pnl) < 0:
                streak += 1
            else:
                break
        last_closed_at = rows[0][1] if rows else None
        return DailyRiskSnapshot(
            trading_date=day.isoformat(),
            realized_pnl=float(daily[0]),
            closed_trades_today=int(daily[1]),
            consecutive_losses=streak,
            last_closed_at=last_closed_at,
        )
