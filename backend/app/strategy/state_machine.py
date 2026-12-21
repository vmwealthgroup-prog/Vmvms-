"""In-memory, restart-restorable lifecycle for validated strategy signals.

This registry never submits orders. A signal is eligible for downstream risk
review only while ACTIVE and before its candle-based expiry.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from backend.app.strategy.signal_engine import StrategySignal, SignalSide


class SignalLifecycleStatus(StrEnum):
    ACTIVE = "ACTIVE"
    CONSUMED = "CONSUMED"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True, slots=True)
class SignalLifecycleRecord:
    signal_id: str
    signal: StrategySignal
    created_at: datetime
    expires_at: datetime
    status: SignalLifecycleStatus


class SignalLifecycle:
    """Deduplicate signals, expire stale setups and restore state from snapshots."""

    def __init__(self, *, ttl_bars: int = 2, bar_minutes: int = 5) -> None:
        if ttl_bars < 1 or bar_minutes != 5:
            raise ValueError("ttl_bars must be positive and lifecycle bars must be 5 minutes")
        self._ttl = timedelta(minutes=ttl_bars * bar_minutes)
        self._records: dict[str, SignalLifecycleRecord] = {}

    @staticmethod
    def _parse_timestamp(value: str | datetime) -> datetime:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("Lifecycle timestamps must be timezone-aware")
        return parsed

    @staticmethod
    def _identity(signal: StrategySignal) -> str:
        return f"{signal.symbol}|{signal.side.value}|{signal.candle_timestamp}"

    def register(self, signal: StrategySignal) -> SignalLifecycleRecord:
        created = self._parse_timestamp(signal.candle_timestamp)
        if signal.side is SignalSide.BUY and signal.invalidation_price >= signal.trigger_price:
            raise ValueError("BUY signal invalidation must be below trigger")
        if signal.side is SignalSide.SELL and signal.invalidation_price <= signal.trigger_price:
            raise ValueError("SELL signal invalidation must be above trigger")
        signal_id = self._identity(signal)
        existing = self._records.get(signal_id)
        if existing is not None:
            return existing
        self.expire(created)
        if any(r.status is SignalLifecycleStatus.ACTIVE and r.signal.symbol == signal.symbol
               for r in self._records.values()):
            raise ValueError("An active signal already exists for this symbol")
        record = SignalLifecycleRecord(
            signal_id=signal_id, signal=signal, created_at=created,
            expires_at=created + self._ttl, status=SignalLifecycleStatus.ACTIVE,
        )
        self._records[signal_id] = record
        return record

    def expire(self, now: str | datetime) -> list[str]:
        current = self._parse_timestamp(now)
        expired = []
        for key, record in tuple(self._records.items()):
            if record.status is SignalLifecycleStatus.ACTIVE and current > record.expires_at:
                self._records[key] = SignalLifecycleRecord(
                    record.signal_id, record.signal, record.created_at,
                    record.expires_at, SignalLifecycleStatus.EXPIRED,
                )
                expired.append(key)
        return expired

    def consume(self, signal_id: str, *, now: str | datetime) -> SignalLifecycleRecord:
        self.expire(now)
        record = self._records.get(signal_id)
        if record is None or record.status is not SignalLifecycleStatus.ACTIVE:
            raise ValueError("Signal is missing, expired, or already consumed")
        updated = SignalLifecycleRecord(
            record.signal_id, record.signal, record.created_at,
            record.expires_at, SignalLifecycleStatus.CONSUMED,
        )
        self._records[signal_id] = updated
        return updated

    def get(self, signal_id: str) -> SignalLifecycleRecord | None:
        return self._records.get(signal_id)

    def snapshot(self) -> list[dict[str, Any]]:
        """Return JSON-compatible state suitable for durable storage by a caller."""
        return [{
            "signal_id": r.signal_id,
            "symbol": r.signal.symbol,
            "side": r.signal.side.value,
            "candle_timestamp": r.signal.candle_timestamp,
            "trigger_price": r.signal.trigger_price,
            "invalidation_price": r.signal.invalidation_price,
            "rvol": r.signal.rvol,
            "reason": r.signal.reason,
            "created_at": r.created_at.isoformat(),
            "expires_at": r.expires_at.isoformat(),
            "status": r.status.value,
        } for r in self._records.values()]

    @classmethod
    def restore(cls, payload: list[dict[str, Any]], *, ttl_bars: int = 2) -> "SignalLifecycle":
        registry = cls(ttl_bars=ttl_bars)
        for item in payload:
            signal = StrategySignal(
                symbol=str(item["symbol"]), side=SignalSide(item["side"]),
                candle_timestamp=str(item["candle_timestamp"]),
                trigger_price=float(item["trigger_price"]),
                invalidation_price=float(item["invalidation_price"]),
                rvol=float(item["rvol"]), reason=str(item["reason"]),
            )
            created = cls._parse_timestamp(item["created_at"])
            expires = cls._parse_timestamp(item["expires_at"])
            status = SignalLifecycleStatus(item["status"])
            signal_id = registry._identity(signal)
            if signal_id != item["signal_id"] or expires <= created:
                raise ValueError("Invalid lifecycle snapshot identity or expiry")
            if signal_id in registry._records:
                raise ValueError("Duplicate signal in lifecycle snapshot")
            registry._records[signal_id] = SignalLifecycleRecord(
                signal_id, signal, created, expires, status,
            )
        return registry
