from datetime import datetime, timedelta, timezone

import pytest

from backend.app.market_data.history_store import CandleHistoryStore
from backend.app.market_data.models import Candle


def candle(index: int, symbol: str = "RELIANCE") -> Candle:
    price = 100.0 + index
    return Candle(
        symbol=symbol,
        timestamp=datetime(2026, 12, 21, 3, 45, tzinfo=timezone.utc)
        + timedelta(minutes=5 * index),
        open=price,
        high=price + 1,
        low=price - 1,
        close=price + 0.5,
        volume=1000 + index,
    )


def test_store_is_bounded_per_symbol_and_keeps_latest_history():
    store = CandleHistoryStore(max_candles_per_symbol=3)
    for index in range(5):
        assert store.append(candle(index))
    assert [item.timestamp for item in store.get("RELIANCE")] == [
        candle(index).timestamp for index in (2, 3, 4)
    ]
    assert store.get("RELIANCE", limit=2) == (candle(3), candle(4))


def test_store_accepts_identical_duplicate_but_rejects_conflict_and_out_of_order():
    store = CandleHistoryStore()
    assert store.append(candle(0))
    assert store.append(candle(0)) is False
    conflicting = Candle(
        symbol="RELIANCE",
        timestamp=candle(0).timestamp,
        open=100,
        high=103,
        low=99,
        close=102,
        volume=1000,
    )
    with pytest.raises(ValueError, match="Conflicting"):
        store.append(conflicting)
    with pytest.raises(ValueError, match="Out-of-order"):
        store.append(candle(-1))
    assert store.get("RELIANCE") == (candle(0),)


def test_store_keeps_symbols_independent_and_preserves_real_time_gaps():
    store = CandleHistoryStore()
    store.append(candle(0, "RELIANCE"))
    store.append(candle(3, "RELIANCE"))
    store.append(candle(0, "TCS"))
    assert len(store.get("RELIANCE")) == 2
    assert len(store.get("TCS")) == 1
    assert store.get("RELIANCE")[1].timestamp - store.get("RELIANCE")[0].timestamp == timedelta(minutes=15)


def test_warmup_threshold_and_input_validation():
    store = CandleHistoryStore()
    assert not store.is_warm("RELIANCE", 2)
    store.extend([candle(0), candle(1)])
    assert store.is_warm("RELIANCE", 2)
    with pytest.raises(ValueError):
        store.is_warm("RELIANCE", True)
    with pytest.raises(ValueError):
        CandleHistoryStore(max_candles_per_symbol=True)


def test_extend_rolls_back_entire_batch_on_out_of_order_input():
    store = CandleHistoryStore()
    store.append(candle(0))
    with pytest.raises(ValueError, match="Out-of-order"):
        store.extend([candle(1), candle(0)])
    assert store.get("RELIANCE") == (candle(0),)


def test_incomplete_candles_are_rejected():
    store = CandleHistoryStore()
    incomplete = Candle(
        symbol="RELIANCE",
        timestamp=candle(0).timestamp,
        open=100,
        high=101,
        low=99,
        close=100,
        volume=100,
        complete=False,
    )
    with pytest.raises(ValueError, match="Incomplete"):
        store.append(incomplete)
