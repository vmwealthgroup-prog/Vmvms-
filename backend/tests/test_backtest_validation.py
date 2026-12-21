from datetime import datetime, timedelta, timezone

import pytest

from backend.app.market_data.models import Candle
from backend.app.strategy.backtest import simulate_trade
from backend.app.strategy.risk import TradeDirection


def bars():
    start = datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc)
    return [
        Candle("ABC", start, 100, 101, 99, 100, 1000),
        Candle("ABC", start + timedelta(minutes=5), 100, 105, 99, 103, 1000),
    ]


@pytest.mark.parametrize("kwargs", [
    {"quantity": True},
    {"quantity": 1.5},
    {"quantity": 0},
    {"stop_price": True},
    {"stop_price": float("nan")},
    {"target_price": float("inf")},
    {"slippage_per_unit": float("nan")},
    {"slippage_per_unit": -0.01},
    {"fee_per_unit_per_side": float("inf")},
    {"fee_per_unit_per_side": -0.01},
    {"direction": "LONG"},
])
def test_backtest_rejects_invalid_trade_inputs(kwargs):
    args = dict(
        direction=TradeDirection.LONG,
        stop_price=98,
        target_price=104,
        quantity=1,
    )
    args.update(kwargs)
    with pytest.raises(ValueError):
        simulate_trade(bars(), **args)
