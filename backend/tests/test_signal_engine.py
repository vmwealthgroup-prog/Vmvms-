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


def test_signal_engine_rejects_bullish_setup_below_ema200(monkeypatch):
    from types import SimpleNamespace
    import backend.app.strategy.signal_engine as engine

    candles = make_candles()
    impulse, pullback, prior, latest = candles[-4:]
    candles[-4] = Candle(
        impulse.symbol, impulse.timestamp, 129.0, 130.0, 128.0, 129.5, 200
    )
    candles[-3] = Candle(
        pullback.symbol, pullback.timestamp, 129.0, 130.0, 127.0, 128.0, 100
    )
    candles[-2] = Candle(
        prior.symbol, prior.timestamp, 128.0, 129.0, 127.5, 128.5, 110
    )
    candles[-1] = Candle(
        latest.symbol, latest.timestamp, 128.5, 132.0, 128.0, 131.0, 150
    )
    monkeypatch.setattr(engine, "calculate_snapshot", lambda _: SimpleNamespace(
        close=131.0, vwap=120.0, ema9=129.0, ema20=125.0,
        ema200=140.0, atr14=2.0,
    ))
    assert evaluate_momentum_pullback(candles, rvol=3.0) is None


def test_signal_engine_accepts_bullish_setup_above_ema200(monkeypatch):
    from types import SimpleNamespace
    import backend.app.strategy.signal_engine as engine

    candles = make_candles()
    impulse, pullback, prior, latest = candles[-4:]
    candles[-4] = Candle(
        impulse.symbol, impulse.timestamp, 129.0, 130.0, 128.0, 129.5, 200
    )
    candles[-3] = Candle(
        pullback.symbol, pullback.timestamp, 129.0, 130.0, 127.0, 128.0, 100
    )
    candles[-2] = Candle(
        prior.symbol, prior.timestamp, 128.0, 129.0, 127.5, 128.5, 110
    )
    candles[-1] = Candle(
        latest.symbol, latest.timestamp, 128.5, 132.0, 128.0, 131.0, 150
    )
    monkeypatch.setattr(engine, "calculate_snapshot", lambda _: SimpleNamespace(
        close=131.0, vwap=120.0, ema9=129.0, ema20=125.0,
        ema200=128.0, atr14=2.0,
    ))
    signal = evaluate_momentum_pullback(candles, rvol=3.0)
    assert signal is not None
    assert signal.side.value == "BUY"


def _bearish_setup_candles():
    candles = make_candles()
    impulse, pullback, prior, latest = candles[-4:]
    candles[-4] = Candle(
        impulse.symbol, impulse.timestamp, 71.0, 73.0, 70.0, 71.5, 200
    )
    candles[-3] = Candle(
        pullback.symbol, pullback.timestamp, 72.0, 74.0, 70.5, 71.0, 100
    )
    candles[-2] = Candle(
        prior.symbol, prior.timestamp, 70.5, 71.0, 69.5, 70.0, 110
    )
    candles[-1] = Candle(
        latest.symbol, latest.timestamp, 70.0, 70.5, 68.0, 69.0, 150
    )
    return candles


def test_signal_engine_rejects_bearish_setup_above_ema200(monkeypatch):
    from types import SimpleNamespace
    import backend.app.strategy.signal_engine as engine

    monkeypatch.setattr(engine, "calculate_snapshot", lambda _: SimpleNamespace(
        close=69.0, vwap=80.0, ema9=70.0, ema20=75.0,
        ema200=65.0, atr14=2.0,
    ))
    assert evaluate_momentum_pullback(_bearish_setup_candles(), rvol=3.0) is None


def test_signal_engine_accepts_bearish_setup_below_ema200(monkeypatch):
    from types import SimpleNamespace
    import backend.app.strategy.signal_engine as engine

    monkeypatch.setattr(engine, "calculate_snapshot", lambda _: SimpleNamespace(
        close=69.0, vwap=80.0, ema9=70.0, ema20=75.0,
        ema200=72.0, atr14=2.0,
    ))
    signal = evaluate_momentum_pullback(_bearish_setup_candles(), rvol=3.0)
    assert signal is not None
    assert signal.side.value == "SELL"
