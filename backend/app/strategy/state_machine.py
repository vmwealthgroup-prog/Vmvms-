"""In-memory, restart-restorable lifecycle for validated strategy signals.

This registry never submits orders. A signal is eligible for downstream risk
review only while ACTIVE and before its candle-based expiry.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from math import isfinite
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
        if isinstance(ttl_bars, bool) or not isinstance(ttl_bars, int) or ttl_bars < 1:
            raise ValueError("ttl_bars must be a positive integer")
        if isinstance(bar_minutes, bool) or not isinstance(bar_minutes, int) or bar_minutes != 5:
            raise ValueError("lifecycle bars must be 5 minutes")
        self._ttl_bars = ttl_bars
        self._ttl = timedelta(minutes=ttl_bars * bar_minutes)
        self._records: dict[str, SignalLifecycleRecord] = {}

    @property
    def ttl_bars(self) -> int:
        return self._ttl_bars

    @staticmethod
    def _parse_timestamp(value: str | datetime) -> datetime:
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        elif isinstance(value, datetime):
            parsed = value
        else:
            raise ValueError("Lifecycle timestamp must be a string or datetime")
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("Lifecycle timestamps must be timezone-aware")
        return parsed

    @staticmethod
    def _validate_signal(signal: StrategySignal) -> None:
        if not isinstance(signal, StrategySignal):
            raise ValueError("signal must be a StrategySignal")
        if not isinstance(signal.symbol, str) or not signal.symbol.strip():
            raise ValueError("Signal symbol is required")
        if not isinstance(signal.side, SignalSide):
            raise ValueError("Signal side is invalid")
        SignalLifecycle._parse_timestamp(signal.candle_timestamp)
        for value, name in ((signal.trigger_price, "trigger_price"),
                            (signal.invalidation_price, "invalidation_price"),
                            (signal.rvol, "rvol")):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if not isinstance(signal.reason, str) or not signal.reason.strip():
            raise ValueError("Signal reason is required")
        if signal.side is SignalSide.BUY and signal.invalidation_price >= signal.trigger_price:
            raise ValueError("BUY signal invalidation must be below trigger")
        if signal.side is SignalSide.SELL and signal.invalidation_price <= signal.trigger_price:
            raise ValueError("SELL signal invalidation must be above trigger")

    @staticmethod
    def _identity(signal: StrategySignal) -> str:
        return f"{signal.symbol}|{signal.side.value}|{signal.candle_timestamp}"

    def register(self, signal: StrategySignal) -> SignalLifecycleRecord:
        self._validate_signal(signal)
        created = self._parse_timestamp(signal.candle_timestamp)
        signal_id = self._identity(signal)
        existing = self._records.get(signal_id)
        if existing is not None:
            if existing.signal != signal:
                raise ValueError("Conflicting signal payload for existing identity")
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
        if not isinstance(signal_id, str) or not signal_id:
            raise ValueError("signal_id is required")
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
        if not isinstance(payload, list):
            raise ValueError("Lifecycle snapshot must be a list")
        for item in payload:
            if not isinstance(item, Mapping):
                raise ValueError("Lifecycle snapshot entries must be mappings")
            required = {"signal_id", "symbol", "side", "candle_timestamp",
                        "trigger_price", "invalidation_price", "rvol", "reason",
                        "created_at", "expires_at", "status"}
            if set(item) != required:
                raise ValueError("Lifecycle snapshot fields are invalid")
            if not all(isinstance(item[k], str) for k in
                       ("signal_id", "symbol", "side", "candle_timestamp",
                        "reason", "created_at", "expires_at", "status")):
                raise ValueError("Lifecycle snapshot text fields must be strings")
            signal = StrategySignal(
                symbol=item["symbol"], side=SignalSide(item["side"]),
                candle_timestamp=item["candle_timestamp"],
                trigger_price=item["trigger_price"],
                invalidation_price=item["invalidation_price"],
                rvol=item["rvol"], reason=item["reason"],
            )
            cls._validate_signal(signal)
            created = cls._parse_timestamp(item["created_at"])
            expires = cls._parse_timestamp(item["expires_at"])
            status = SignalLifecycleStatus(item["status"])
            signal_id = registry._identity(signal)
            if signal_id != item["signal_id"] or expires != created + registry._ttl:
                raise ValueError("Invalid lifecycle snapshot identity or expiry")
            if signal_id in registry._records:
                raise ValueError("Duplicate signal in lifecycle snapshot")
            if status is SignalLifecycleStatus.ACTIVE and any(
                r.status is SignalLifecycleStatus.ACTIVE and r.signal.symbol == signal.symbol
                for r in registry._records.values()
            ):
                raise ValueError("Snapshot contains conflicting active signals")
            registry._records[signal_id] = SignalLifecycleRecord(
                signal_id, signal, created, expires, status,
            )
        return registry
