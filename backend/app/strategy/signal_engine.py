"""Deterministic 5-minute momentum/pullback signal validation.

This module only evaluates completed candles. It does not place orders.
"""
from dataclasses import dataclass
from enum import StrEnum
from collections.abc import Sequence

from backend.app.indicators.core import calculate_snapshot
from backend.app.market_data.models import Candle, validate_candle_batch


class SignalSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


@dataclass(frozen=True, slots=True)
class StrategySignal:
    symbol: str
    side: SignalSide
    candle_timestamp: str
    trigger_price: float
    invalidation_price: float
    rvol: float
    reason: str


def evaluate_momentum_pullback(
    candles: Sequence[Candle],
    *,
    rvol: float,
    minimum_rvol: float = 2.0,
) -> StrategySignal | None:
    """Return a signal only when the latest completed 5m candle confirms a first pullback.

    Required inputs are chronological, completed candles for one symbol. The
    caller must calculate time-of-day RVOL from historical same-time samples.
    """
    if not candles:
        raise ValueError("Signal evaluation requires candles")
    validate_candle_batch(list(candles))
    if len({c.symbol for c in candles}) != 1:
        raise ValueError("Signal evaluation accepts one symbol at a time")
    if rvol < 0 or minimum_rvol <= 0:
        raise ValueError("RVOL values must be non-negative and minimum_rvol positive")
    if len(candles) < 201:
        raise ValueError("At least 201 completed candles are required")

    snapshot = calculate_snapshot(candles)
    latest = candles[-1]
    prior = candles[-2]
    impulse = candles[-4]
    pullback = candles[-3]

    if rvol < minimum_rvol:
        return None

    # Pullback volume must contract against the impulse candle. The latest
    # confirmation must expand relative to the pullback candle.
    contracting_pullback = pullback.volume < impulse.volume
    expanding_confirmation = latest.volume > pullback.volume
    if not (contracting_pullback and expanding_confirmation):
        return None

    long_aligned = (
        snapshot.close > snapshot.vwap
        and snapshot.ema9 > snapshot.ema20
        and latest.close > latest.open
        and latest.close > prior.high
        and pullback.low <= max(snapshot.ema9, snapshot.vwap)
    )
    if long_aligned:
        return StrategySignal(
            symbol=latest.symbol,
            side=SignalSide.BUY,
            candle_timestamp=latest.timestamp.isoformat(),
            trigger_price=latest.high,
            invalidation_price=min(pullback.low, prior.low),
            rvol=rvol,
            reason="VWAP/EMA bullish alignment; contracting first pullback; completed bullish breakout confirmation",
        )

    short_aligned = (
        snapshot.close < snapshot.vwap
        and snapshot.ema9 < snapshot.ema20
        and latest.close < latest.open
        and latest.close < prior.low
        and pullback.high >= min(snapshot.ema9, snapshot.vwap)
    )
    if short_aligned:
        return StrategySignal(
            symbol=latest.symbol,
            side=SignalSide.SELL,
            candle_timestamp=latest.timestamp.isoformat(),
            trigger_price=latest.low,
            invalidation_price=max(pullback.high, prior.high),
            rvol=rvol,
            reason="VWAP/EMA bearish alignment; contracting first pullback; completed bearish breakdown confirmation",
        )
    return None
