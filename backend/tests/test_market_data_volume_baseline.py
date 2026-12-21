from datetime import datetime, timedelta, timezone

import pytest

from backend.app.market_data.models import Candle
from backend.app.market_data.volume_baseline import calculate_relative_volume


def bar(day: int, *, minute: int = 0, volume: float = 1000.0) -> Candle:
    # 03:45 UTC is the NSE 09:15 IST session-open 5m bucket.
    stamp = datetime(2026, 12, 1, 3, 45, tzinfo=timezone.utc) + timedelta(days=day, minutes=minute)
    return Candle("RELIANCE-EQ", stamp, 100, 101, 99, 100.5, volume)


def test_rvol_uses_same_five_minute_slot_from_prior_sessions():
    history = [bar(day, volume=1000 + day * 10) for day in range(10)]
    history.append(bar(10, volume=2200))
    result = calculate_relative_volume(history)
    expected_baseline = sum(item.volume for item in history[:-1]) / 10
    assert result is not None
    assert result.rvol == pytest.approx(2200 / expected_baseline)
    assert result.baseline_average_volume == pytest.approx(expected_baseline)
    assert result.sessions_used == 10


def test_rvol_ignores_other_time_slots_and_requires_minimum_sessions():
    history = [bar(day, volume=1000) for day in range(9)]
    history.append(bar(9, minute=5, volume=50000))
    history.append(bar(10, volume=2000))
    assert calculate_relative_volume(history) is None


def test_rvol_uses_only_most_recent_configured_prior_sessions():
    history = [bar(day, volume=100) for day in range(15)]
    history.extend([bar(day, volume=1000) for day in range(15, 20)])
    history.append(bar(20, volume=2000))
    result = calculate_relative_volume(history, lookback_sessions=5, minimum_sessions=5)
    assert result is not None
    assert result.baseline_average_volume == 1000
    assert result.rvol == 2
    assert result.sessions_used == 5


def test_rvol_returns_unavailable_for_zero_baseline_or_insufficient_history():
    assert calculate_relative_volume([bar(0), bar(1, volume=1000)]) is None
    zero_history = [bar(day, volume=0) for day in range(10)]
    zero_history.append(bar(10, volume=1000))
    assert calculate_relative_volume(zero_history) is None


def test_rvol_rejects_mixed_symbols_and_invalid_lookback():
    with pytest.raises(ValueError, match="one symbol"):
        calculate_relative_volume([bar(0), Candle(
            "TCS-EQ", bar(1).timestamp, 100, 101, 99, 100, 1000
        )])
    with pytest.raises(ValueError):
        calculate_relative_volume([bar(0)], lookback_sessions=True)
    with pytest.raises(ValueError):
        calculate_relative_volume([bar(0)], lookback_sessions=5, minimum_sessions=6)
