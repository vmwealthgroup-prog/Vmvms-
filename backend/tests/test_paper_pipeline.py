from datetime import datetime, timedelta, timezone

from backend.app.execution.paper_broker import PaperBroker
from backend.app.market_data.models import Candle
from backend.app.strategy import paper_pipeline
from backend.app.strategy.risk import RiskConfig, RiskContext
from backend.app.strategy.signal_engine import SignalSide, StrategySignal


def make_candles():
    start = datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc)
    return [Candle("RELIANCE", start + timedelta(minutes=5*i), 100, 102, 99, 101, 1000) for i in range(201)]


def fake_signal(candles, *, rvol, minimum_rvol):
    last = candles[-1]
    return StrategySignal(last.symbol, SignalSide.BUY, last.timestamp.isoformat(), 110, 100, rvol, "test")


def test_pipeline_risk_approves_and_creates_pending_paper_order(monkeypatch):
    candles = make_candles()
    monkeypatch.setattr(paper_pipeline, "evaluate_momentum_pullback", fake_signal)
    broker = PaperBroker()
    result = paper_pipeline.run_paper_replay(
        candles, rvol_by_timestamp={candles[-1].timestamp.isoformat(): 3},
        start_of_day_equity=1_000_000, broker=broker,
        risk_context=RiskContext(start_of_day_equity=1_000_000, kill_switch_active=False),
    )
    assert result.candles_replayed == 201
    assert result.signals_evaluated == result.orders_submitted == 1
    assert result.events[-1].event == "PAPER_ORDER_PENDING"
    assert broker.list_orders()[0].status == "PENDING"


def test_pipeline_defaults_to_kill_switch_active(monkeypatch):
    candles = make_candles()
    monkeypatch.setattr(paper_pipeline, "evaluate_momentum_pullback", fake_signal)
    broker = PaperBroker()
    result = paper_pipeline.run_paper_replay(
        candles, rvol_by_timestamp={candles[-1].timestamp.isoformat(): 3},
        start_of_day_equity=1_000_000, broker=broker,
    )
    assert result.orders_submitted == 0
    assert result.events[-1].event == "RISK_REJECTED"
    assert "kill switch" in result.events[-1].reason.lower()
    assert broker.list_orders() == []


def test_pipeline_respects_broker_pause(monkeypatch):
    candles = make_candles()
    monkeypatch.setattr(paper_pipeline, "evaluate_momentum_pullback", fake_signal)
    broker = PaperBroker()
    broker.pause_entries()
    result = paper_pipeline.run_paper_replay(
        candles, rvol_by_timestamp={candles[-1].timestamp.isoformat(): 3},
        start_of_day_equity=1_000_000, broker=broker,
        risk_context=RiskContext(start_of_day_equity=1_000_000, kill_switch_active=False),
    )
    assert result.orders_submitted == 0
    assert result.events[-1].event == "BROKER_REJECTED"
    assert broker.list_orders() == []


import math
import pytest


@pytest.mark.parametrize(
    "overrides",
    [
        {"start_of_day_equity": float("nan")},
        {"start_of_day_equity": True},
        {"reward_risk_multiple": float("inf")},
        {"estimated_cost_per_unit": -1},
        {"estimated_cost_per_unit": float("nan")},
        {"lot_size": True},
        {"lot_size": 0},
        {"minimum_rvol": float("inf")},
        {"minimum_rvol": 0},
        {"risk_context": object()},
        {"rvol_by_timestamp": None},
    ],
)
def test_pipeline_rejects_invalid_configuration_before_replay(monkeypatch, overrides):
    candles = make_candles()
    broker = PaperBroker()
    kwargs = {
        "rvol_by_timestamp": {},
        "start_of_day_equity": 1_000_000,
        "broker": broker,
    }
    kwargs.update(overrides)
    with pytest.raises(ValueError):
        paper_pipeline.run_paper_replay(candles, **kwargs)
    assert broker.list_orders() == []



def test_pipeline_validates_risk_config_even_without_signals():
    candles = make_candles()
    broker = PaperBroker()
    invalid_config = RiskConfig(risk_per_trade_pct=float("nan"))
    with pytest.raises(ValueError, match="risk_per_trade_pct"):
        paper_pipeline.run_paper_replay(
            candles, rvol_by_timestamp={}, start_of_day_equity=1_000_000,
            broker=broker, risk_config=invalid_config,
        )
    assert broker.list_orders() == []



def test_pipeline_counts_pending_entries_against_open_position_limit(monkeypatch):
    from types import SimpleNamespace

    candles = make_candles()
    steps = [
        SimpleNamespace(candle=candles[-1], history=tuple(candles))
        for _ in range(3)
    ]
    monkeypatch.setattr(
        paper_pipeline, "replay_completed_candles", lambda _candles: iter(steps)
    )
    symbols = iter(["AAA", "BBB", "CCC"])

    def multi_symbol_signal(history, *, rvol, minimum_rvol):
        last = history[-1]
        return StrategySignal(
            next(symbols), SignalSide.BUY, last.timestamp.isoformat(),
            110, 100, rvol, "test",
        )

    monkeypatch.setattr(
        paper_pipeline, "evaluate_momentum_pullback", multi_symbol_signal
    )
    broker = PaperBroker()
    result = paper_pipeline.run_paper_replay(
        candles,
        rvol_by_timestamp={candles[-1].timestamp.isoformat(): 3},
        start_of_day_equity=1_000_000,
        broker=broker,
        risk_context=RiskContext(
            start_of_day_equity=1_000_000, kill_switch_active=False
        ),
        risk_config=RiskConfig(max_open_positions=1),
    )
    assert result.orders_submitted == 1
    assert len(broker.list_orders()) == 1
    assert [event.event for event in result.events] == [
        "PAPER_ORDER_PENDING", "RISK_REJECTED", "RISK_REJECTED"
    ]
    assert "maximum open positions" in result.events[1].reason.lower()


def test_pipeline_reserves_pending_order_risk_against_daily_loss_limit(monkeypatch):
    from types import SimpleNamespace

    candles = make_candles()
    steps = [
        SimpleNamespace(candle=candles[-1], history=tuple(candles))
        for _ in range(3)
    ]
    monkeypatch.setattr(
        paper_pipeline, "replay_completed_candles", lambda _candles: iter(steps)
    )
    symbols = iter(["AAA", "BBB", "CCC"])

    def multi_symbol_signal(history, *, rvol, minimum_rvol):
        last = history[-1]
        return StrategySignal(
            next(symbols), SignalSide.BUY, last.timestamp.isoformat(),
            110, 100, rvol, "test",
        )

    monkeypatch.setattr(
        paper_pipeline, "evaluate_momentum_pullback", multi_symbol_signal
    )
    broker = PaperBroker()
    result = paper_pipeline.run_paper_replay(
        candles,
        rvol_by_timestamp={candles[-1].timestamp.isoformat(): 3},
        start_of_day_equity=1_000_000,
        broker=broker,
        risk_context=RiskContext(
            start_of_day_equity=1_000_000, kill_switch_active=False
        ),
        risk_config=RiskConfig(
            risk_per_trade_pct=0.25,
            max_daily_loss_pct=0.3,
            max_open_positions=5,
        ),
    )
    assert result.orders_submitted == 2
    assert len(broker.list_orders()) == 2
    assert [event.event for event in result.events] == [
        "PAPER_ORDER_PENDING", "PAPER_ORDER_PENDING", "RISK_REJECTED"
    ]
    assert "maximum daily loss" in result.events[-1].reason.lower()
