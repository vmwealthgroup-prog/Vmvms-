"""Durable, idempotent closed-trade outcomes for paper risk controls.

Only a fully closed trade lifecycle may be recorded here. Partial exits and
individual fills are not outcomes. P&L is net of explicitly supplied fees and
other execution costs; the caller must derive a complete, reconciled lifecycle.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import json
from math import isfinite
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.app.strategy.risk import RiskContext


@dataclass(frozen=True, slots=True)
class RiskLedgerSnapshot:
    trading_day: date
    timezone_name: str
    daily_realized_pnl: float
    consecutive_losses: int
    closed_trade_count: int
    latest_closed_at: datetime | None


def _finite_amount(value: object, name: str, *, non_negative: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    amount = float(value)
    if non_negative and amount < 0:
        raise ValueError(f"{name} must be non-negative")
    return amount


def _aware_utc(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


class SQLitePaperRiskLedger:
    """Append-only closed-trade ledger with daily P&L and loss-streak queries."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        trading_timezone: str = "Asia/Kolkata",
    ) -> None:
        self.database_path = str(database_path)
        try:
            self._zone = ZoneInfo(trading_timezone)
        except (ZoneInfoNotFoundError, TypeError) as exc:
            raise ValueError("A valid IANA trading timezone is required") from exc
        self.trading_timezone = trading_timezone
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True
            )
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_closed_trade_outcomes (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    trade_id TEXT NOT NULL UNIQUE,
                    closed_at_utc TEXT NOT NULL,
                    gross_pnl REAL NOT NULL,
                    fees REAL NOT NULL CHECK (fees >= 0),
                    other_costs REAL NOT NULL CHECK (other_costs >= 0),
                    net_pnl REAL NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_paper_closed_trade_time
                ON paper_closed_trade_outcomes(closed_at_utc, sequence)
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @staticmethod
    def _validate_trade_id(trade_id: str) -> str:
        if not isinstance(trade_id, str) or not trade_id.strip():
            raise ValueError("trade_id is required")
        normalized = trade_id.strip()
        if len(normalized) > 200:
            raise ValueError("trade_id is too long")
        return normalized

    def record_closed_trade(
        self,
        *,
        trade_id: str,
        closed_at: datetime,
        gross_pnl: float,
        fees: float = 0.0,
        other_costs: float = 0.0,
    ) -> bool:
        """Append one fully closed trade. Return False for an identical replay."""
        identity = self._validate_trade_id(trade_id)
        closed_utc = _aware_utc(closed_at, "closed_at")
        gross = _finite_amount(gross_pnl, "gross_pnl")
        fee_amount = _finite_amount(fees, "fees", non_negative=True)
        cost_amount = _finite_amount(other_costs, "other_costs", non_negative=True)
        net = gross - fee_amount - cost_amount
        timestamp = closed_utc.isoformat(timespec="microseconds")
        payload = {
            "trade_id": identity,
            "closed_at_utc": timestamp,
            "gross_pnl": gross,
            "fees": fee_amount,
            "other_costs": cost_amount,
            "net_pnl": net,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT payload FROM paper_closed_trade_outcomes WHERE trade_id = ?",
                (identity,),
            ).fetchone()
            if existing is not None:
                if existing[0] != encoded:
                    raise ValueError("Trade ID already exists with different outcome data")
                return False
            connection.execute(
                """
                INSERT INTO paper_closed_trade_outcomes
                (trade_id, closed_at_utc, gross_pnl, fees, other_costs, net_pnl, payload)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (identity, timestamp, gross, fee_amount, cost_amount, net, encoded),
            )
        return True

    def snapshot(self, *, as_of: datetime | None = None) -> RiskLedgerSnapshot:
        """Return current trading-day net P&L and the latest loss streak."""
        instant = _aware_utc(as_of if as_of is not None else datetime.now(timezone.utc), "as_of")
        local_day = instant.astimezone(self._zone).date()
        local_start = datetime.combine(local_day, time.min, tzinfo=self._zone)
        local_end = datetime.combine(local_day + timedelta(days=1), time.min, tzinfo=self._zone)
        start_utc = local_start.astimezone(timezone.utc).isoformat(timespec="microseconds")
        end_utc = local_end.astimezone(timezone.utc).isoformat(timespec="microseconds")

        with self._connect() as connection:
            integrity = connection.execute("PRAGMA quick_check").fetchone()
            if integrity is None or integrity[0] != "ok":
                raise RuntimeError("Paper risk ledger integrity check failed")
            daily = connection.execute(
                """
                SELECT COALESCE(SUM(net_pnl), 0.0), COUNT(*)
                FROM paper_closed_trade_outcomes
                WHERE closed_at_utc >= ? AND closed_at_utc < ?
                """,
                (start_utc, end_utc),
            ).fetchone()
            recent = connection.execute(
                """
                SELECT closed_at_utc, net_pnl
                FROM paper_closed_trade_outcomes
                ORDER BY closed_at_utc DESC, sequence DESC
                """
            ).fetchall()

        loss_streak = 0
        for _closed_at, net_pnl in recent:
            if float(net_pnl) < 0:
                loss_streak += 1
            else:
                break

        latest = None
        if recent:
            latest = datetime.fromisoformat(recent[0][0]).astimezone(timezone.utc)
        return RiskLedgerSnapshot(
            trading_day=local_day,
            timezone_name=self.trading_timezone,
            daily_realized_pnl=float(daily[0]),
            consecutive_losses=loss_streak,
            closed_trade_count=int(daily[1]),
            latest_closed_at=latest,
        )

    def build_risk_context(
        self,
        *,
        start_of_day_equity: float,
        unrealized_pnl: float,
        open_positions: int,
        kill_switch_active: bool,
        already_holding_symbol: bool,
        as_of: datetime | None = None,
    ) -> RiskContext:
        """Build risk inputs using persisted realized P&L and loss-streak state."""
        state = self.snapshot(as_of=as_of)
        return RiskContext(
            start_of_day_equity=start_of_day_equity,
            realized_pnl=state.daily_realized_pnl,
            unrealized_pnl=unrealized_pnl,
            consecutive_losses=state.consecutive_losses,
            open_positions=open_positions,
            kill_switch_active=kill_switch_active,
            already_holding_symbol=already_holding_symbol,
        )
