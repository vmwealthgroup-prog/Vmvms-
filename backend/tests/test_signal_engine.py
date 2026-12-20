from datetime import datetime, timedelta, timezone

import pytest

from backend.app.market_data.models import Candle
from backend.app.strategy.signal_engine import evaluate_momentum_pullback


def make_candles(count=205):
    start = datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc)
    result = []
    for i in range(count):
        # Smooth upward drift provides indicator warm-up without a fabricated signal.
        close = 100 + i * 0.15
        result.append(Candle(
            symbol="RELIANCE",
            timestamp=start + timedelta(minutes=5 * i),
            open=close - 0.05,
            high=close + 0.15,
            low=close - 0.15,
            close=close,
            volume=100,
        ))
    return result


def test_signal_engine_rejects_low_rvol():
    assert evaluate_momentum_pullback(make_candles(), rvol=1.2) is None


def test_signal_engine_requires_201_completed_candles():
    with pytest.raises(ValueError, match="201"):
        evaluate_momentum_pullback(make_candles(200), rvol=3)


def test_signal_engine_rejects_mixed_symbols():
    candles = make_candles()
    last = candles[-1]
    candles[-1] = Candle(
        "NIFTY", last.timestamp, last.open, last.high, last.low,
        last.close, last.volume,
    )
    with pytest.raises(ValueError, match="one symbol"):
        evaluate_momentum_pullback(candles, rvol=3)


def test_signal_engine_rejects_incomplete_candle():
    candles = make_candles()
    last = candles[-1]
    candles[-1] = Candle(
        last.symbol, last.timestamp, last.open, last.high, last.low,
        last.close, last.volume, complete=False,
    )
    with pytest.raises(ValueError, match="Incomplete"):
        evaluate_momentum_pullback(candles, rvol=3)
