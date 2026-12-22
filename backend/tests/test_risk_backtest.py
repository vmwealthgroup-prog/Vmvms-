from datetime import datetime, timedelta, timezone

import pytest

from backend.app.market_data.models import Candle
from backend.app.strategy.backtest import simulate_trade, summarize_performance
from backend.app.strategy.risk import (
    RiskConfig, RiskContext, TradeDirection, assess_trade,
)


def context(**kwargs):
    defaults = dict(start_of_day_equity=100000, kill_switch_active=False)
    defaults.update(kwargs)
    return RiskContext(**defaults)


def test_risk_sizes_cash_quantity_and_respects_risk_budget():
    decision = assess_trade(
        symbol="RELIANCE", direction=TradeDirection.LONG,
        entry_price=100, stop_price=98, target_price=104,
        context=context(), estimated_cost_per_unit=0.1,
    )
    assert decision.approved
    assert decision.quantity == 119
    assert decision.planned_reward_risk == 2


def test_option_risk_sizes_whole_lots_only():
    decision = assess_trade(
        symbol="NIFTY27JAN27000CE", direction=TradeDirection.LONG,
        entry_price=100, stop_price=90, target_price=120,
        # At ₹100,000 equity the 0.25% budget is ₹250, below one
        # 65-unit lot at ₹10 risk/unit. Use ₹300,000 so one lot fits.
        context=context(start_of_day_equity=300000), lot_size=65,
    )
    assert decision.approved
    assert decision.quantity == 65
    assert decision.quantity % 65 == 0
    assert decision.lots == 1


def test_option_risk_rejects_lot_larger_than_risk_budget():
    decision = assess_trade(
        symbol="NIFTY27JAN27000CE", direction=TradeDirection.LONG,
        entry_price=100, stop_price=90, target_price=120,
        context=context(), lot_size=65,
    )
    assert not decision.approved
    assert decision.quantity == 0
    assert "insufficient" in decision.reason.lower()


@pytest.mark.parametrize("ctx,reason", [
    (context(kill_switch_active=True), "kill switch"),
    (context(open_positions=2), "Maximum open positions"),
    (context(consecutive_losses=2), "Consecutive-loss"),
    (context(realized_pnl=-1000), "Maximum daily loss"),
    (context(already_holding_symbol=True), "already exists"),
])
def test_risk_gates_fail_closed(ctx, reason):
    decision = assess_trade(
        symbol="ABC", direction=TradeDirection.LONG,
        entry_price=100, stop_price=98, target_price=104, context=ctx,
    )
    assert not decision.approved
    assert reason.lower() in decision.reason.lower()


def test_risk_rejects_reward_risk_below_two():
    decision = assess_trade(
        symbol="ABC", direction=TradeDirection.LONG,
        entry_price=100, stop_price=98, target_price=102,
        context=context(),
    )
    assert not decision.approved
    assert "reward/risk" in decision.reason


def test_risk_rejects_invalid_long_geometry():
    with pytest.raises(ValueError, match="LONG"):
        assess_trade(
            symbol="ABC", direction=TradeDirection.LONG,
            entry_price=100, stop_price=101, target_price=105,
            context=context(),
        )


def make_bar(i, o, h, l, c):
    return Candle(
        "ABC", datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc)
        + timedelta(minutes=5 * i), o, h, l, c, 1000,
    )


def test_simulator_enters_next_bar_and_takes_target():
    trades = simulate_trade(
        [make_bar(0, 100, 101, 99, 100), make_bar(1, 100, 105, 99, 103)],
        direction=TradeDirection.LONG, stop_price=98, target_price=104,
        quantity=10, slippage_per_unit=0.1, fee_per_unit_per_side=0.05,
    )
    assert trades.entry_price == 100
    assert trades.exit_price == 104
    assert trades.exit_reason == "TARGET"
    assert trades.net_pnl == pytest.approx(37.0)


def test_simulator_assumes_stop_first_when_stop_and_target_both_hit():
    trade = simulate_trade(
        [make_bar(0, 100, 101, 99, 100), make_bar(1, 100, 105, 97, 101)],
        direction=TradeDirection.LONG, stop_price=98, target_price=104,
        quantity=1,
    )
    assert trade.exit_reason == "STOP"
    assert trade.exit_price == 98


def test_performance_summary_includes_costs_and_drawdown():
    first = simulate_trade(
        [make_bar(0, 100, 101, 99, 100), make_bar(1, 100, 105, 99, 103)],
        direction=TradeDirection.LONG, stop_price=98, target_price=104, quantity=1,
    )
    second = simulate_trade(
        [make_bar(0, 100, 101, 99, 100), make_bar(1, 100, 101, 97, 98)],
        direction=TradeDirection.LONG, stop_price=98, target_price=104, quantity=1,
    )
    summary = summarize_performance([first, second])
    assert summary.trades == 2
    assert summary.wins == 1
    assert summary.losses == 1
    assert summary.net_pnl == pytest.approx(2.0)
    assert summary.max_drawdown == pytest.approx(2.0)


@pytest.mark.parametrize("kwargs", [
    {"entry_price": True},
    {"stop_price": float("nan")},
    {"target_price": float("inf")},
    {"estimated_cost_per_unit": float("nan")},
    {"lot_size": True},
    {"lot_size": 1.5},
])
def test_risk_rejects_non_finite_boolean_or_non_integer_inputs(kwargs):
    args = dict(
        symbol="ABC", direction=TradeDirection.LONG,
        entry_price=100, stop_price=98, target_price=104,
        context=context(),
    )
    args.update(kwargs)
    with pytest.raises(ValueError):
        assess_trade(**args)


@pytest.mark.parametrize("ctx", [
    context(realized_pnl=float("nan")),
    context(unrealized_pnl=float("inf")),
    context(open_positions=1.5),
    context(consecutive_losses=True),
    context(kill_switch_active=1),
])
def test_risk_rejects_invalid_portfolio_context(ctx):
    with pytest.raises(ValueError):
        assess_trade(
            symbol="ABC", direction=TradeDirection.LONG,
            entry_price=100, stop_price=98, target_price=104, context=ctx,
        )


@pytest.mark.parametrize("config", [
    RiskConfig(risk_per_trade_pct=float("nan")),
    RiskConfig(max_daily_loss_pct=float("inf")),
    RiskConfig(max_open_positions=True),
    RiskConfig(max_consecutive_losses=0),
    RiskConfig(minimum_reward_risk=float("nan")),
])
def test_risk_rejects_invalid_risk_configuration(config):
    with pytest.raises(ValueError):
        assess_trade(
            symbol="ABC", direction=TradeDirection.LONG,
            entry_price=100, stop_price=98, target_price=104,
            context=context(), config=config,
        )



def test_position_sizing_reserves_round_trip_costs_inside_risk_budget():
    decision = assess_trade(
        symbol="ABC", direction=TradeDirection.LONG,
        entry_price=100, stop_price=98, target_price=104,
        context=context(start_of_day_equity=100000),
        config=RiskConfig(risk_per_trade_pct=0.25),
        estimated_cost_per_unit=0.5,
    )
    # ₹250 risk budget / (₹2 stop distance + ₹0.50 estimated costs).
    assert decision.approved
    assert decision.quantity == 100
    assert decision.quantity * (2 + 0.5) <= decision.allowed_risk_amount


def test_position_sizing_uses_only_remaining_daily_loss_capacity():
    decision = assess_trade(
        symbol="ABC", direction=TradeDirection.LONG,
        entry_price=100, stop_price=98, target_price=104,
        context=context(
            start_of_day_equity=100000,
            realized_pnl=-900,
        ),
        config=RiskConfig(
            risk_per_trade_pct=0.25,
            max_daily_loss_pct=1.0,
        ),
    )
    # Daily cap ₹1,000; only ₹100 remains after realized losses.
    assert decision.approved
    assert decision.allowed_risk_amount == 100
    assert decision.quantity == 50
    assert decision.quantity * 2 <= 100


def test_position_sizing_rejects_when_remaining_daily_capacity_cannot_cover_one_lot():
    decision = assess_trade(
        symbol="NIFTY27JAN27000CE", direction=TradeDirection.LONG,
        entry_price=100, stop_price=98, target_price=104,
        context=context(start_of_day_equity=100000, realized_pnl=-950),
        config=RiskConfig(max_daily_loss_pct=1.0),
        lot_size=30,
    )
    assert not decision.approved
    assert decision.quantity == 0
    assert "insufficient" in decision.reason.lower()
