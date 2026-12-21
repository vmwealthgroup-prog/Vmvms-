from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.app.execution.paper_broker import PaperBroker, OrderSide
from backend.app.market_data.history_store import CandleHistoryStore
from backend.app.market_data.models import Candle
from backend.app.market_data.quality import MarketQualitySnapshot, MarketQualityStore
from backend.app.strategy.continuous_scanner import ContinuousPaperScanner, ScannerRuntimeConfig
from backend.app.strategy.risk import RiskContext
from backend.app.strategy.signal_engine import SignalSide, StrategySignal
import backend.app.strategy.continuous_scanner as scanner_module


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


def test_scanner_runtime_config_accepts_complete_universe_above_50_symbols():
    selected_symbols = tuple(f"STOCK{i}" for i in range(250))
    valid = ScannerRuntimeConfig(
        symbol="STOCK0", quantity_cap=1, start_of_day_equity=100000,
        max_daily_loss_rupees=1000, max_open_positions=2, target_r_multiple=2,
        symbols=selected_symbols,
    )
    valid.validate()
    assert valid.selected_symbols == selected_symbols

def test_scanner_rejects_duplicate_symbols_in_selected_universe():
    invalid = ScannerRuntimeConfig(
        symbol="RELIANCE", quantity_cap=1, start_of_day_equity=100000,
        max_daily_loss_rupees=1000, max_open_positions=2, target_r_multiple=2,
        symbols=("RELIANCE", "TCS", "tcs"),
    )
    with pytest.raises(ValueError, match="unique"):
        invalid.validate()


def test_scanner_only_evaluates_symbols_in_selected_universe():
    selected = ScannerRuntimeConfig(
        symbol="RELIANCE", quantity_cap=10, start_of_day_equity=100000,
        max_daily_loss_rupees=1000, max_open_positions=2, target_r_multiple=2,
        symbols=("RELIANCE", "TCS"),
    )
    scanner = ContinuousPaperScanner(
        history=CandleHistoryStore(), quality=MarketQualityStore(),
        broker=PaperBroker(), config_provider=lambda: selected,
        risk_context_provider=lambda: RiskContext(
            start_of_day_equity=100000, kill_switch_active=False
        ),
    )
    scanner.start()
    ignored = Candle("INFY", candle(0).timestamp, 100, 101, 99, 100, 1000)
    assert scanner.on_completed_candle(ignored) is None
    assert len(scanner.history.get("INFY")) == 1
    assert scanner.status()["signals"] == 0
    assert scanner.status()["orders"] == 0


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
    first = scanner.on_completed_candle(item)
    assert first["event"] == "WARMING_UP"
    assert scanner.on_completed_candle(item) is None
    assert len(scanner.history.get("RELIANCE")) == 1
    assert scanner.status()["candles"] == 1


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
    broker.submit("RELIANCE", OrderSide.BUY, 1, limit_price=100)
    scanner = make_scanner(broker)
    base = RiskContext(start_of_day_equity=100000, kill_switch_active=False)
    effective = scanner._risk_context_with_pending_orders(base, "RELIANCE")
    assert effective.open_positions == 1
    assert effective.already_holding_symbol is True


def test_pending_orders_for_other_symbols_still_consume_global_position_capacity():
    broker = PaperBroker()
    broker.submit("TCS", OrderSide.BUY, 1, limit_price=100)
    broker.submit("INFY", OrderSide.BUY, 1, limit_price=100)
    scanner = make_scanner(broker)
    base = RiskContext(start_of_day_equity=100000, kill_switch_active=False)
    effective = scanner._risk_context_with_pending_orders(base, "RELIANCE")
    assert effective.open_positions == 2
    assert effective.already_holding_symbol is False


def test_validated_signal_is_preview_only_and_never_submits_an_order(monkeypatch):
    quality = MarketQualityStore()
    quality.update(MarketQualitySnapshot(
        symbol="RELIANCE", observed_at=datetime.now(timezone.utc),
        source="kotak_quotes", daily_move_pct=3.0, rvol=3.0,
        bid=120.0, ask=120.1, average_turnover=1_000_000_000.0,
    ))
    broker = PaperBroker()
    scanner = ContinuousPaperScanner(
        history=CandleHistoryStore(), quality=quality, broker=broker,
        config_provider=config,
        risk_context_provider=lambda: RiskContext(
            start_of_day_equity=100000, kill_switch_active=False
        ),
    )
    monkeypatch.setattr(
        scanner_module, "calculate_relative_volume",
        lambda _candles: SimpleNamespace(rvol=3.0),
    )
    monkeypatch.setattr(
        scanner_module, "scan_cash_candidate",
        lambda *args, **kwargs: SimpleNamespace(
            eligible=True, score=100, rejections=(),
        ),
    )
    monkeypatch.setattr(
        scanner_module, "evaluate_momentum_pullback",
        lambda candles, **kwargs: StrategySignal(
            symbol="RELIANCE", side=SignalSide.BUY,
            candle_timestamp=candles[-1].timestamp.isoformat(),
            trigger_price=120.0, invalidation_price=119.0,
            rvol=3.0, reason="test validated setup",
        ),
    )

    scanner.start()
    result = None
    for index in range(201):
        result = scanner.on_completed_candle(candle(index))

    assert result["event"] == "PAPER_SIGNAL_READY"
    assert result["side"] == "BUY"
    assert result["order_submitted"] is False
    assert result["quantity_preview"] > 0
    assert scanner.status()["signals"] == 1
    assert scanner.status()["orders"] == 0
    assert broker.list_orders() == []



def test_signal_only_scanner_runs_with_broker_kill_switch_active_and_never_requests_risk_context(monkeypatch):
    quality = MarketQualityStore()
    quality.update(MarketQualitySnapshot(
        symbol="RELIANCE", observed_at=datetime.now(timezone.utc),
        source="kotak_quotes", daily_move_pct=3.0, rvol=3.0,
        bid=120.0, ask=120.1, average_turnover=1_000_000_000.0,
    ))
    broker = PaperBroker()
    broker.pause_entries()
    scanner = ContinuousPaperScanner(
        history=CandleHistoryStore(), quality=quality, broker=broker,
        config_provider=config,
        risk_context_provider=lambda: (_ for _ in ()).throw(AssertionError("risk context must not be read in signal-only mode")),
    )
    monkeypatch.setattr(
        scanner_module, "calculate_relative_volume",
        lambda _candles: SimpleNamespace(rvol=3.0),
    )
    monkeypatch.setattr(
        scanner_module, "scan_cash_candidate",
        lambda *args, **kwargs: SimpleNamespace(eligible=True, score=100, rejections=()),
    )
    monkeypatch.setattr(
        scanner_module, "evaluate_momentum_pullback",
        lambda candles, **kwargs: StrategySignal(
            symbol="RELIANCE", side=SignalSide.BUY,
            candle_timestamp=candles[-1].timestamp.isoformat(),
            trigger_price=120.0, invalidation_price=119.0,
            rvol=3.0, reason="test validated setup",
        ),
    )

    status = scanner.start_signal_only()
    assert status["running"] is True
    assert status["kill_switch_active"] is True
    assert status["execution_mode"] == "SIGNAL_ONLY"
    result = None
    for index in range(201):
        result = scanner.on_completed_candle(candle(index))

    assert result["event"] == "SIGNAL_READY"
    assert result["order_submitted"] is False
    assert result["execution_enabled"] is False
    assert broker.entries_paused is True
    assert broker.list_orders() == []
    assert scanner.status()["orders"] == 0
