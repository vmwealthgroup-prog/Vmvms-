from datetime import date

from backend.app.market_data.nse_bhavcopy import NSEEquityTurnover
from backend.app.market_data.nse_turnover_cache import NSETurnoverCache


def row(day, symbol="ABC"):
    return NSEEquityTurnover(symbol, "EQ", day, 100, 1000.0)


def test_cache_normalizes_key_and_returns_immutable_rows():
    cache = NSETurnoverCache()
    start, end = date(2026, 12, 1), date(2026, 12, 2)
    cache.put("abc", "eq", start, end, [row(start)])
    result = cache.get("ABC", "EQ", start, end)
    assert isinstance(result, tuple)
    assert result[0].traded_value == 1000.0


def test_cache_evicts_least_recently_used_entry_at_capacity():
    cache = NSETurnoverCache(max_entries=2)
    start = date(2026, 12, 1)
    end = date(2026, 12, 2)
    cache.put("A", "EQ", start, end, [row(start, "A")])
    cache.put("B", "EQ", start, end, [row(start, "B")])
    assert cache.get("A", "EQ", start, end) is not None
    cache.put("C", "EQ", start, end, [row(start, "C")])
    assert cache.get("B", "EQ", start, end) is None
    assert cache.get("A", "EQ", start, end) is not None
    assert len(cache) == 2


def test_cache_expires_entries(monkeypatch):
    import backend.app.market_data.nse_turnover_cache as module

    clock = [100.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    cache = NSETurnoverCache(ttl_seconds=5)
    start, end = date(2026, 12, 1), date(2026, 12, 2)
    cache.put("ABC", "EQ", start, end, [row(start)])
    clock[0] = 106.0
    assert cache.get("ABC", "EQ", start, end) is None
    assert len(cache) == 0


def test_cache_rejects_mismatched_symbol_and_out_of_range_rows():
    import pytest

    cache = NSETurnoverCache()
    start, end = date(2026, 12, 1), date(2026, 12, 2)
    with pytest.raises(ValueError, match="identity"):
        cache.put("ABC", "EQ", start, end, [
            NSEEquityTurnover("XYZ", "EQ", start, 100, 1000.0)
        ])
    with pytest.raises(ValueError, match="outside"):
        cache.put("ABC", "EQ", start, end, [row(date(2026, 12, 3))])
    assert len(cache) == 0


def test_cache_rejects_duplicate_dates_and_invalid_turnover():
    import pytest

    cache = NSETurnoverCache()
    start, end = date(2026, 12, 1), date(2026, 12, 2)
    with pytest.raises(ValueError, match="duplicate"):
        cache.put("ABC", "EQ", start, end, [row(start), row(start)])
    with pytest.raises(ValueError, match="positive"):
        cache.put("ABC", "EQ", start, end, [
            NSEEquityTurnover("ABC", "EQ", start, 10, 0.0)
        ])
    assert len(cache) == 0


def test_cache_rejects_invalid_date_range_and_nonfinite_ttl():
    import pytest

    with pytest.raises(ValueError, match="finite positive"):
        NSETurnoverCache(ttl_seconds=float("inf"))
    cache = NSETurnoverCache()
    with pytest.raises(ValueError, match="on or after"):
        cache.get("ABC", "EQ", date(2026, 12, 2), date(2026, 12, 1))
