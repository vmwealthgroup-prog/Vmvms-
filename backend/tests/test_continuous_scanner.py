from datetime import datetime, timedelta, timezone

import pytest

from backend.app.execution.paper_broker import PaperBroker
from backend.app.market_data.history_store import CandleHistoryStore
from backend.app.market_data.models import Candle
from backend.app.market_data.quality import MarketQualitySnapshot, MarketQualityStore
from backend.app.strategy.continuous_scanner import ContinuousPaperScanner, ScannerRuntimeConfig
from backend.app.strategy.risk import RiskContext


def config():
    return ScannerRuntimeConfig(
        symbol="RELIANCE", quantity_cap=10, start_of_day_equity=100000,
        max_daily_loss_rupees=1000, max_open_positions=2, target_r_multiple=2,
    )


def candle(index):
    stamp = datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc) + timedelta(minutes=5 * index)
    close = 100 + index * 0.1
    return Candle("RELIANCE", stamp, close - .05, close + .1, close - .1, close, 1000)


def make_scanner(broker=None):
    return ContinuousPaperScanner(
        history=CandleHistoryStore(), quality=MarketQualityStore(),
        broker=broker or PaperBroker(),
        config_provider=config,
        risk_context_provider=lambda: RiskContext(
            start_of_day_equity=100000, kill_switch_active=False
        ),
    )


def test_scanner_requires_explicit_start_and_stays_paper_only():
    scanner = make_scanner()
    assert scanner.status()["running"] is False
    scanner.start()
    assert scanner.status()["running"] is True
    assert scanner.status()["mode"] == "PAPER"
    assert scanner.status()["live_execution_enabled"] is False
    assert scanner.status()["broker_execution_enabled"] is False


def test_scanner_prevents_concurrent_start():
    scanner = make_scanner()
    scanner.start()
    with pytest.raises(RuntimeError, match="already running"):
        scanner.start()


def test_scanner_requires_fresh_quality_inputs_before_signal_evaluation():
    scanner = make_scanner()
    scanner.start()
    result = None
    for index in range(201):
        result = scanner.on_completed_candle(candle(index))
    assert result["event"] == "QUALITY_UNAVAILABLE"
    assert scanner.status()["orders"] == 0


def test_scanner_stop_and_kill_switch_pause_paper_entries():
    broker = PaperBroker()
    scanner = make_scanner(broker)
    scanner.start()
    scanner.stop()
    assert scanner.status()["running"] is False
    scanner.clear_kill_switch()
    scanner.activate_kill_switch()
    assert scanner.status()["kill_switch_active"] is True
    assert broker.entries_paused is True


def test_scanner_runtime_config_rejects_invalid_risk_budget():
    invalid = ScannerRuntimeConfig(
        symbol="RELIANCE", quantity_cap=1, start_of_day_equity=1000,
        max_daily_loss_rupees=1000, max_open_positions=1, target_r_multiple=2,
    )
    with pytest.raises(ValueError, match="below"):
        invalid.validate()


def test_scanner_runtime_config_rejects_risk_per_trade_above_engine_limit():
    invalid = ScannerRuntimeConfig(
        symbol="RELIANCE", quantity_cap=1, start_of_day_equity=100000,
        max_daily_loss_rupees=1000, max_open_positions=1, target_r_multiple=2,
        risk_per_trade_pct=1.1,
    )
    with pytest.raises(ValueError, match="cannot exceed 1%"):
        invalid.validate()


def test_scanner_runtime_config_accepts_dashboard_risk_per_trade():
    valid = ScannerRuntimeConfig(
        symbol="RELIANCE", quantity_cap=1, start_of_day_equity=100000,
        max_daily_loss_rupees=1000, max_open_positions=1, target_r_multiple=2,
        risk_per_trade_pct=0.5,
    )
    valid.validate()



def test_duplicate_completed_candle_is_not_evaluated_twice():
    scanner = make_scanner()
    scanner.start()
    item = candle(0)
    assert scanner.on_completed_candle(item) is None
    assert scanner.on_completed_candle(item) is None
    assert len(scanner.history.get("RELIANCE")) == 1
    assert scanner.status()["candles"] == 0


def test_conflicting_candle_does_not_escape_and_break_feed_callback():
    scanner = make_scanner()
    scanner.start()
    item = candle(0)
    scanner.on_completed_candle(item)
    conflicting = Candle(
        item.symbol, item.timestamp, item.open, item.high + 1,
        item.low, item.close, item.volume,
    )
    result = scanner.on_completed_candle(conflicting)
    assert result["event"] == "CANDLE_REJECTED"
    assert scanner.status()["running"] is True
    assert len(scanner.history.get("RELIANCE")) == 1



def test_pending_paper_orders_count_toward_position_limit_and_block_same_symbol():
    broker = PaperBroker()
    broker.submit("RELIANCE", __import__(
        "backend.app.execution.paper_broker", fromlist=["OrderSide"]
    ).OrderSide.BUY, 1, limit_price=100)
    scanner = make_scanner(broker)
    base = RiskContext(start_of_day_equity=100000, kill_switch_active=False)
    effective = scanner._risk_context_with_pending_orders(base, "RELIANCE")
    assert effective.open_positions == 1
    assert effective.already_holding_symbol is True


def test_pending_orders_for_other_symbols_still_consume_global_position_capacity():
    broker = PaperBroker()
    from backend.app.execution.paper_broker import OrderSide
    broker.submit("TCS", OrderSide.BUY, 1, limit_price=100)
    broker.submit("INFY", OrderSide.BUY, 1, limit_price=100)
    scanner = make_scanner(broker)
    base = RiskContext(start_of_day_equity=100000, kill_switch_active=False)
    effective = scanner._risk_context_with_pending_orders(base, "RELIANCE")
    assert effective.open_positions == 2
    assert effective.already_holding_symbol is False
