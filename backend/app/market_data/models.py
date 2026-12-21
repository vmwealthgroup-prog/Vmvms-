"""Validated immutable market-data candle models."""
from dataclasses import dataclass
from datetime import datetime
from math import isfinite


@dataclass(frozen=True, slots=True)
class Candle:
    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    timeframe: str = "5m"
    complete: bool = True


def validate_candle(candle: Candle) -> None:
    if not isinstance(candle, Candle):
        raise ValueError("Each candle must be a Candle instance")
    if not isinstance(candle.symbol, str) or not candle.symbol.strip():
        raise ValueError("Candle symbol is required")
    if not isinstance(candle.timestamp, datetime):
        raise ValueError("Candle timestamp must be a datetime")
    if candle.timestamp.tzinfo is None or candle.timestamp.utcoffset() is None:
        raise ValueError("Candle timestamp must be timezone-aware")
    values = (candle.open, candle.high, candle.low, candle.close, candle.volume)
    if any(
        isinstance(value, bool) or not isinstance(value, (int, float))
        or not isfinite(value)
        for value in values
    ):
        raise ValueError("Candle values and volume must be finite numbers")
    if any(value < 0 for value in values):
        raise ValueError("Candle values and volume cannot be negative")
    if min(candle.open, candle.high, candle.low, candle.close) <= 0:
        raise ValueError("Candle prices must be greater than zero")
    if candle.low > min(candle.open, candle.close):
        raise ValueError("Candle low is above open or close")
    if candle.high < max(candle.open, candle.close):
        raise ValueError("Candle high is below open or close")
    if candle.low > candle.high:
        raise ValueError("Candle low cannot exceed high")
    if not isinstance(candle.timeframe, str) or candle.timeframe != "5m":
        raise ValueError("VM-VMS signal candles must use the 5m timeframe")
    if not isinstance(candle.complete, bool):
        raise ValueError("Candle complete flag must be boolean")
    if not candle.complete:
        raise ValueError("Incomplete candles cannot be used for signal decisions")


def validate_candle_batch(candles: list[Candle]) -> None:
    if not candles:
        raise ValueError("At least one candle is required")
    seen: set[tuple[str, datetime]] = set()
    previous: dict[str, datetime] = {}
    for candle in candles:
        validate_candle(candle)
        key = (candle.symbol, candle.timestamp)
        if key in seen:
            raise ValueError(f"Duplicate candle timestamp for {candle.symbol}")
        seen.add(key)
        prior = previous.get(candle.symbol)
        if prior is not None and candle.timestamp <= prior:
            raise ValueError(f"Candles are not chronological for {candle.symbol}")
        previous[candle.symbol] = candle.timestamp
