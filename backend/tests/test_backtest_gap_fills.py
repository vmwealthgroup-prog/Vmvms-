from datetime import datetime, timedelta, timezone

import pytest

from backend.app.market_data.models import Candle
from backend.app.strategy.backtest import simulate_trade
from backend.app.strategy.risk import TradeDirection


def candles(entry_open, next_open, *, high, low):
    start = datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc)
    return [
        Candle("ABC", start, 100, 101, 99, 100, 1000),
        Candle("ABC", start + timedelta(minutes=5), entry_open,
               entry_open + 1, entry_open - 1, entry_open, 1000),
        Candle("ABC", start + timedelta(minutes=10), next_open,
               high, low, next_open, 1000),
    ]


@pytest.mark.parametrize(
    "direction,entry,opening,high,low,stop,target,expected,reason",
    [
        (TradeDirection.LONG, 100, 95, 97, 94, 98, 104, 95, "STOP_GAP"),
        (TradeDirection.LONG, 100, 105, 106, 103, 98, 104, 105, "TARGET_GAP"),
        (TradeDirection.SHORT, 100, 105, 106, 103, 102, 96, 105, "STOP_GAP"),
        (TradeDirection.SHORT, 100, 95, 97, 94, 102, 96, 95, "TARGET_GAP"),
    ],
)
def test_gap_through_stop_or_target_fills_at_bar_open(
    direction, entry, opening, high, low, stop, target, expected, reason
):
    trade = simulate_trade(
        candles(entry, opening, high=high, low=low),
        direction=direction,
        stop_price=stop,
        target_price=target,
        quantity=1,
    )
    assert trade.exit_price == expected
    assert trade.exit_reason == reason
