import asyncio

from backend.app.market_data.sfeed import NormalizedTick
from backend.app.market_data.tick_stream import TickStreamHub


def tick(price: float) -> NormalizedTick:
    from datetime import datetime, timezone
    return NormalizedTick(
        symbol="RELIANCE", exchange_segment="nse_cm", instrument_token="2885",
        timestamp=datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc),
        price=price, cumulative_volume=1000,
    )


def test_tick_stream_broadcasts_latest_tick_without_queue_backlog():
    hub = TickStreamHub()
    first = hub.subscribe()
    second = hub.subscribe()
    hub.publish(tick(100.0))
    hub.publish(tick(101.0))
    assert first.qsize() == 1
    assert second.qsize() == 1
    assert first.get_nowait()["ltp"] == 101.0
    assert second.get_nowait()["ltp"] == 101.0
    hub.unsubscribe(first)
    hub.publish(tick(102.0))
    assert first.empty()
    assert second.get_nowait()["ltp"] == 102.0


def test_tick_stream_rejects_unvalidated_objects():
    hub = TickStreamHub()
    try:
        hub.publish({"symbol": "RELIANCE", "ltp": 100})
    except ValueError as exc:
        assert "normalized Kotak ticks" in str(exc)
    else:
        raise AssertionError("Unvalidated tick payload should be rejected")
