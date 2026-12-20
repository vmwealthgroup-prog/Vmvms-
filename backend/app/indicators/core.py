from dataclasses import dataclass
from collections.abc import Sequence
from backend.app.market_data.models import Candle


def ema(values: Sequence[float], period: int) -> float:
    if period < 1:
        raise ValueError("EMA period must be positive")
    if len(values) < period:
        raise ValueError(f"EMA requires at least {period} values")
    alpha = 2 / (period + 1)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = alpha * value + (1 - alpha) * result
    return result


def atr(candles: Sequence[Candle], period: int = 14) -> float:
    if period < 1 or len(candles) < period + 1:
        raise ValueError(f"ATR requires at least {period + 1} candles")
    true_ranges = []
    for previous, current in zip(candles[:-1], candles[1:]):
        true_ranges.append(max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close),
        ))
    if len(true_ranges) < period:
        raise ValueError("Insufficient true ranges for ATR")
    value = sum(true_ranges[:period]) / period
    for tr in true_ranges[period:]:
        value = ((period - 1) * value + tr) / period
    return value


def session_vwap(candles: Sequence[Candle]) -> float:
    if not candles:
        raise ValueError("VWAP requires candles")
    session_date = candles[-1].timestamp.date()
    session = [c for c in candles if c.timestamp.date() == session_date]
    volume = sum(c.volume for c in session)
    if volume <= 0:
        raise ValueError("VWAP requires positive session volume")
    weighted = sum(((c.high + c.low + c.close) / 3) * c.volume for c in session)
    return weighted / volume


def time_of_day_rvol(current_volume: float, historical_same_time_volumes: Sequence[float]) -> float:
    if current_volume < 0 or not historical_same_time_volumes:
        raise ValueError("RVOL requires non-negative volume and historical samples")
    if any(value < 0 for value in historical_same_time_volumes):
        raise ValueError("Historical volumes cannot be negative")
    average = sum(historical_same_time_volumes) / len(historical_same_time_volumes)
    if average <= 0:
        raise ValueError("Historical average volume must be positive")
    return current_volume / average


@dataclass(frozen=True, slots=True)
class IndicatorSnapshot:
    close: float
    ema9: float
    ema20: float
    ema200: float | None
    atr14: float
    vwap: float


def calculate_snapshot(candles: Sequence[Candle]) -> IndicatorSnapshot:
    if len(candles) < 201:
        raise ValueError("At least 201 completed candles are required for EMA200 and ATR14")
    closes = [c.close for c in candles]
    return IndicatorSnapshot(
        close=closes[-1],
        ema9=ema(closes, 9),
        ema20=ema(closes, 20),
        ema200=ema(closes, 200),
        atr14=atr(candles, 14),
        vwap=session_vwap(candles),
    )
