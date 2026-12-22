from datetime import datetime, timedelta, timezone

import pytest

from backend.app.execution.intent_store import SQLiteOrderIntentStore
from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.paper_execution_plans import SQLitePaperEntryPlanStore
from backend.app.execution.paper_fill_simulator import PaperNextCandleFillSimulator
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.paper_signal_execution import PaperSignalExecutionService
from backend.app.execution.protective_exits import PaperProtectiveExitManager
from backend.app.execution.risk_ledger import SQLitePaperRiskLedger
from backend.app.execution.protocol import OrderSide
from backend.app.market_data.models import Candle
from backend.app.strategy.risk import RiskConfig, RiskContext


def make_execution(database):
    orders = SQLitePaperOrderStore(database)
    intents = SQLiteOrderIntentStore(database)
    broker = PaperBroker(order_store=orders, intent_store=intents)
    portfolio = PaperPortfolio(broker=broker, journal=orders)
    protection = PaperProtectiveExitManager(portfolio)
    plans = SQLitePaperEntryPlanStore(database)
    risk_ledger = SQLitePaperRiskLedger(database)
    return PaperSignalExecutionService(
        portfolio=portfolio, protective_exits=protection, plans=plans,
        risk_ledger=risk_ledger,
    )


def make_candle(timestamp, *, symbol="TEST", open_price=100.0, complete=True):
    return Candle(
        symbol=symbol, timestamp=timestamp, open=open_price,
        high=open_price + 2, low=open_price - 2, close=open_price,
        volume=1000, timeframe="5m", complete=complete,
    )


@pytest.mark.parametrize(
    "side, expected",
    [(OrderSide.BUY, 100.05), (OrderSide.SELL, 99.95)],
)
def test_next_candle_open_applies_adverse_slippage(tmp_path, side, expected):
    database = tmp_path / "paper.sqlite3"
    execution = make_execution(database)
    signal_time = datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)
    plan, order = execution.submit_approved_signal(
        signal_id=f"test:{side.value}", symbol="TEST", side=side,
        quantity=1, entry_reference=100, stop_price=90 if side is OrderSide.BUY else 110,
        target_price=120 if side is OrderSide.BUY else 80,
        risk_context=RiskContext(start_of_day_equity=100000, kill_switch_active=False),
        risk_config=RiskConfig(),
    )
    simulator = PaperNextCandleFillSimulator(
        execution=execution, database_path=database, slippage_bps=5,
    )
    simulator.register_signal(
        signal_id=plan.signal_id, signal_candle_timestamp=signal_time,
    )
    # Same candle cannot fill.
    assert simulator.process_completed_candle(make_candle(signal_time)) == []
    next_candle = make_candle(signal_time + timedelta(minutes=5))
    result = simulator.process_completed_candle(next_candle)
    assert result[0]["order_id"] == order.order_id
    assert result[0]["fill_price"] == pytest.approx(expected)
    assert execution.portfolio.get_position("TEST").quantity == 1
    assert simulator.process_completed_candle(next_candle) == []


def test_incomplete_candle_is_rejected(tmp_path):
    database = tmp_path / "paper.sqlite3"
    execution = make_execution(database)
    signal_time = datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)
    plan, _ = execution.submit_approved_signal(
        signal_id="test:incomplete", symbol="TEST", side=OrderSide.BUY,
        quantity=1, entry_reference=100, stop_price=90, target_price=120,
        risk_context=RiskContext(start_of_day_equity=100000, kill_switch_active=False),
        risk_config=RiskConfig(),
    )
    simulator = PaperNextCandleFillSimulator(execution=execution, database_path=database)
    simulator.register_signal(signal_id=plan.signal_id, signal_candle_timestamp=signal_time)
    with pytest.raises(ValueError, match="Incomplete"):
        simulator.process_completed_candle(
            make_candle(signal_time + timedelta(minutes=5), complete=False)
        )


def test_signal_candle_boundary_survives_restart(tmp_path):
    database = tmp_path / "paper.sqlite3"
    execution = make_execution(database)
    signal_time = datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)
    plan, _ = execution.submit_approved_signal(
        signal_id="test:restart", symbol="TEST", side=OrderSide.BUY,
        quantity=1, entry_reference=100, stop_price=90, target_price=120,
        risk_context=RiskContext(start_of_day_equity=100000, kill_switch_active=False),
        risk_config=RiskConfig(),
    )
    simulator = PaperNextCandleFillSimulator(execution=execution, database_path=database)
    simulator.register_signal(signal_id=plan.signal_id, signal_candle_timestamp=signal_time)

    recovered_execution = make_execution(database)
    recovered_simulator = PaperNextCandleFillSimulator(
        execution=recovered_execution, database_path=database
    )
    assert recovered_simulator.process_completed_candle(make_candle(signal_time)) == []
    result = recovered_simulator.process_completed_candle(
        make_candle(signal_time + timedelta(minutes=5))
    )
    assert len(result) == 1
    assert recovered_execution.portfolio.get_position("TEST").quantity == 1
