from datetime import datetime, timedelta, timezone

import pytest

from backend.app.market_data.quality import (
    MarketQualitySnapshot,
    MarketQualityStore,
    validate_quality_snapshot,
)


NOW = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)


def snapshot(**changes):
    values = {
        "symbol": "RELIANCE-EQ",
        "observed_at": NOW,
        "source": "kotak_quote",
        "daily_move_pct": 3.2,
        "rvol": 2.4,
        "bid": 1499.0,
        "ask": 1500.0,
        "average_turnover": 8_000_000.0,
    }
    values.update(changes)
    return MarketQualitySnapshot(**values)


def test_quality_snapshot_derives_spread_from_real_bid_ask():
    item = snapshot()
    validate_quality_snapshot(item)
    assert item.spread_pct == pytest.approx((1 / 1499.5) * 100)


def test_quality_store_returns_only_fresh_snapshots():
    store = MarketQualityStore(max_age_seconds=30)
    store.update(snapshot())
    assert store.get("RELIANCE-EQ", now=NOW + timedelta(seconds=30)) is not None
    assert store.get("RELIANCE-EQ", now=NOW + timedelta(seconds=31)) is None
    assert store.get("RELIANCE-EQ", now=NOW - timedelta(seconds=1)) is None


@pytest.mark.parametrize("changes", [
    {"bid": 0},
    {"ask": 0},
    {"ask": 1498},
    {"rvol": -1},
    {"average_turnover": -1},
    {"daily_move_pct": -101},
    {"rvol": float("nan")},
    {"bid": float("inf")},
    {"source": ""},
    {"observed_at": datetime(2026, 12, 21, 5, 0)},
])
def test_invalid_quality_snapshots_are_rejected(changes):
    with pytest.raises(ValueError):
        validate_quality_snapshot(snapshot(**changes))


def test_quality_store_rejects_out_of_order_and_conflicting_updates():
    store = MarketQualityStore()
    store.update(snapshot())
    with pytest.raises(ValueError, match="out-of-order"):
        store.update(snapshot(observed_at=NOW - timedelta(seconds=1)))
    with pytest.raises(ValueError, match="conflicting"):
        store.update(snapshot(rvol=3.0))


def test_quality_store_is_symbol_scoped_and_clearable():
    store = MarketQualityStore()
    store.update(snapshot())
    store.update(snapshot(symbol="TCS"))
    assert store.symbols() == ("RELIANCE-EQ", "TCS")
    store.clear("TCS")
    assert store.symbols() == ("RELIANCE-EQ",)
    store.clear()
    assert store.symbols() == ()
