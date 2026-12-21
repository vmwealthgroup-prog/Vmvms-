"""Validated, freshness-aware market-quality snapshots.

Snapshots must be supplied by a real market-data source. This module does not
infer daily move, relative volume, bid/ask, or turnover from LTP candles.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
from threading import RLock


@dataclass(frozen=True, slots=True)
class MarketQualitySnapshot:
    symbol: str
    observed_at: datetime
    source: str
    daily_move_pct: float
    rvol: float
    bid: float
    ask: float
    average_turnover: float

    @property
    def spread_pct(self) -> float:
        midpoint = (self.bid + self.ask) / 2
        return ((self.ask - self.bid) / midpoint) * 100


def validate_quality_snapshot(snapshot: MarketQualitySnapshot) -> None:
    if not isinstance(snapshot, MarketQualitySnapshot):
        raise ValueError("quality snapshot must be a MarketQualitySnapshot")
    if not isinstance(snapshot.symbol, str) or not snapshot.symbol.strip():
        raise ValueError("quality snapshot symbol is required")
    if not isinstance(snapshot.source, str) or not snapshot.source.strip():
        raise ValueError("quality snapshot source is required")
    if not isinstance(snapshot.observed_at, datetime):
        raise ValueError("quality snapshot timestamp must be a datetime")
    if snapshot.observed_at.tzinfo is None or snapshot.observed_at.utcoffset() is None:
        raise ValueError("quality snapshot timestamp must be timezone-aware")
    for name, value in (
        ("daily_move_pct", snapshot.daily_move_pct),
        ("rvol", snapshot.rvol),
        ("bid", snapshot.bid),
        ("ask", snapshot.ask),
        ("average_turnover", snapshot.average_turnover),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
            raise ValueError(f"{name} must be a finite number")
    if snapshot.daily_move_pct < -100:
        raise ValueError("daily_move_pct cannot be below -100")
    if snapshot.rvol < 0 or snapshot.average_turnover < 0:
        raise ValueError("rvol and average_turnover must be non-negative")
    if snapshot.bid <= 0 or snapshot.ask <= 0 or snapshot.ask < snapshot.bid:
        raise ValueError("bid and ask must be positive and ask must be >= bid")
    if not isfinite(snapshot.spread_pct) or snapshot.spread_pct < 0:
        raise ValueError("computed bid/ask spread is invalid")


class MarketQualityStore:
    """Thread-safe latest-snapshot store with explicit freshness checks."""

    def __init__(self, max_age_seconds: float = 30.0) -> None:
        if (
            isinstance(max_age_seconds, bool)
            or not isinstance(max_age_seconds, (int, float))
            or not isfinite(max_age_seconds)
            or max_age_seconds <= 0
        ):
            raise ValueError("max_age_seconds must be finite and positive")
        self.max_age_seconds = float(max_age_seconds)
        self._snapshots: dict[str, MarketQualitySnapshot] = {}
        self._lock = RLock()

    def update(self, snapshot: MarketQualitySnapshot) -> None:
        validate_quality_snapshot(snapshot)
        with self._lock:
            previous = self._snapshots.get(snapshot.symbol)
            if previous is not None:
                if snapshot.observed_at < previous.observed_at:
                    raise ValueError("out-of-order quality snapshot")
                if snapshot.observed_at == previous.observed_at and snapshot != previous:
                    raise ValueError("conflicting quality snapshot timestamp")
            self._snapshots[snapshot.symbol] = snapshot

    def get(
        self,
        symbol: str,
        *,
        now: datetime | None = None,
    ) -> MarketQualitySnapshot | None:
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required")
        reference = now or datetime.now(timezone.utc)
        if reference.tzinfo is None or reference.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._lock:
            snapshot = self._snapshots.get(symbol)
        if snapshot is None:
            return None
        age = (reference - snapshot.observed_at).total_seconds()
        if age < 0 or age > self.max_age_seconds:
            return None
        return snapshot

    def symbols(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._snapshots))

    def clear(self, symbol: str | None = None) -> None:
        with self._lock:
            if symbol is None:
                self._snapshots.clear()
            else:
                self._snapshots.pop(symbol, None)
