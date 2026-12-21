"""Bounded in-memory store for validated completed market-data candles.

The store preserves real gaps (it never synthesizes bars), rejects conflicting
or out-of-order updates, and exposes immutable snapshots for scanner warm-up.
It is intentionally process-local; durable historical storage is a later layer.
"""
from __future__ import annotations

from threading import RLock

from backend.app.market_data.models import Candle, validate_candle


DEFAULT_MAX_CANDLES_PER_SYMBOL = 2_000
MAX_CANDLES_PER_SYMBOL = 20_000


class CandleHistoryStore:
    """Keep the latest N validated completed candles independently per symbol."""

    def __init__(self, max_candles_per_symbol: int = DEFAULT_MAX_CANDLES_PER_SYMBOL) -> None:
        if (
            isinstance(max_candles_per_symbol, bool)
            or not isinstance(max_candles_per_symbol, int)
            or not 1 <= max_candles_per_symbol <= MAX_CANDLES_PER_SYMBOL
        ):
            raise ValueError(
                f"max_candles_per_symbol must be an integer from 1 to {MAX_CANDLES_PER_SYMBOL}"
            )
        self.max_candles_per_symbol = max_candles_per_symbol
        self._candles: dict[str, list[Candle]] = {}
        self._lock = RLock()

    def append(self, candle: Candle) -> bool:
        """Append a new completed candle; identical duplicate is idempotent.

        Returns False for an identical duplicate. Conflicting duplicates and
        out-of-order updates raise ValueError rather than corrupting history.
        """
        validate_candle(candle)
        with self._lock:
            history = self._candles.setdefault(candle.symbol, [])
            if history:
                latest = history[-1]
                if candle.timestamp == latest.timestamp:
                    if candle == latest:
                        return False
                    raise ValueError("Conflicting candle for an existing latest timestamp")
                if candle.timestamp < latest.timestamp:
                    raise ValueError("Out-of-order candle cannot be appended")
            history.append(candle)
            overflow = len(history) - self.max_candles_per_symbol
            if overflow > 0:
                del history[:overflow]
        return True

    def extend(self, candles: list[Candle] | tuple[Candle, ...]) -> int:
        """Append a chronological batch atomically, rolling back on validation failure."""
        if not isinstance(candles, (list, tuple)):
            raise ValueError("candles must be a list or tuple")
        for candle in candles:
            validate_candle(candle)
        with self._lock:
            before = {symbol: list(items) for symbol, items in self._candles.items()}
            appended = 0
            try:
                for candle in candles:
                    if self.append(candle):
                        appended += 1
            except (TypeError, ValueError):
                self._candles = before
                raise
        return appended

    def get(self, symbol: str, *, limit: int | None = None) -> tuple[Candle, ...]:
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required")
        if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or limit < 1
        ):
            raise ValueError("limit must be a positive integer")
        with self._lock:
            history = self._candles.get(symbol, [])
            selected = history if limit is None else history[-limit:]
            return tuple(selected)

    def is_warm(self, symbol: str, minimum_candles: int = 201) -> bool:
        if (
            isinstance(minimum_candles, bool)
            or not isinstance(minimum_candles, int)
            or minimum_candles < 1
        ):
            raise ValueError("minimum_candles must be a positive integer")
        with self._lock:
            return len(self._candles.get(symbol, [])) >= minimum_candles

    def symbols(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._candles))

    def clear(self, symbol: str | None = None) -> None:
        with self._lock:
            if symbol is None:
                self._candles.clear()
            else:
                self._candles.pop(symbol, None)
