from datetime import datetime
from zoneinfo import ZoneInfo
from backend.app.market_data.sfeed import FiveMinuteCandleAggregator, NormalizedTick

IST = ZoneInfo("Asia/Kolkata")
def tick(at, price, volume, symbol="RELIANCE-EQ"):
    return NormalizedTick(symbol, "nse_cm", "2885", datetime.fromisoformat(at).replace(tzinfo=IST), price, volume)

def test_emits_only_after_next_bucket_and_uses_cumulative_volume_delta():
    agg = FiveMinuteCandleAggregator()
    assert agg.push(tick("2026-12-21T09:15:02", 100, 1000)) == []
    assert agg.push(tick("2026-12-21T09:17:00", 102, 1010)) == []
    emitted = agg.push(tick("2026-12-21T09:20:01", 103, 1025))
    assert len(emitted) == 1
    candle = emitted[0]
    assert candle.timestamp.isoformat() == "2026-12-21T09:15:00+05:30"
    assert (candle.open, candle.high, candle.low, candle.close) == (100, 102, 100, 102)
    assert candle.volume == 10 and candle.complete

def test_duplicate_and_out_of_order_ticks_are_ignored():
    agg = FiveMinuteCandleAggregator()
    agg.push(tick("2026-12-21T09:15:02", 100, 100))
    assert agg.push(tick("2026-12-21T09:15:02", 101, 110)) == []
    assert agg.push(tick("2026-12-21T09:14:59", 99, 120)) == []
    emitted = agg.push(tick("2026-12-21T09:20:00", 102, 120))
    assert emitted[0].close == 100 and emitted[0].volume == 0

def test_no_synthetic_candles_for_missing_intervals():
    agg = FiveMinuteCandleAggregator()
    agg.push(tick("2026-12-21T09:15:01", 100, 100))
    emitted = agg.push(tick("2026-12-21T09:30:01", 110, 150))
    assert len(emitted) == 1
    assert emitted[0].timestamp.isoformat() == "2026-12-21T09:15:00+05:30"

def test_rejects_out_of_session_ticks():
    agg = FiveMinuteCandleAggregator()
    try:
        agg.push(tick("2026-12-21T09:10:00", 100, 100))
    except ValueError as exc:
        assert "outside" in str(exc)
    else:
        raise AssertionError("Pre-open tick must be rejected")

def test_volume_reset_does_not_create_negative_volume():
    agg = FiveMinuteCandleAggregator()
    agg.push(tick("2026-12-21T09:15:01", 100, 1000))
    agg.push(tick("2026-12-21T09:16:01", 101, 5))
    emitted = agg.push(tick("2026-12-21T09:20:01", 102, 10))
    assert emitted[0].volume == 0
