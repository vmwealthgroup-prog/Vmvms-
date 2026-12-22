from datetime import datetime, timezone

import pytest

from backend.app.execution.intent_store import SQLiteOrderIntentStore
from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.paper_execution_plans import (
    PaperPlanState, SQLitePaperEntryPlanStore,
)
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.paper_signal_execution import PaperSignalExecutionService
from backend.app.execution.protective_exits import PaperProtectiveExitManager
from backend.app.execution.risk_ledger import SQLitePaperRiskLedger
from backend.app.execution.protocol import OrderSide
from backend.app.market_data.models import Candle
from backend.app.strategy.risk import RiskConfig, RiskContext


def make_service(database):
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


def submit(service, *, quantity=4, context=None, config=None):
    return service.submit_approved_signal(
        signal_id="strategy-a:RELIANCE:BUY:2026-12-22T09:30:00+00:00",
        symbol="RELIANCE", side=OrderSide.BUY, quantity=quantity,
        entry_reference=100.0, stop_price=95.0, target_price=110.0,
        risk_context=context or RiskContext(
            start_of_day_equity=100000, kill_switch_active=False
        ),
        risk_config=config or RiskConfig(),
    )


def test_risk_rejection_creates_no_plan_or_order(tmp_path):
    service = make_service(tmp_path / "paper.sqlite3")
    with pytest.raises(ValueError, match="kill switch"):
        submit(service, context=RiskContext(
            start_of_day_equity=100000, kill_switch_active=True
        ))
    assert service.plans.list_plans() == []
    assert service.portfolio.list_orders() == []


def test_signal_submission_is_durable_and_idempotent(tmp_path):
    service = make_service(tmp_path / "paper.sqlite3")
    plan, order = submit(service)
    repeated_plan, repeated_order = submit(service)

    assert plan.state is PaperPlanState.SUBMITTED
    assert plan.order_id == order.order_id
    assert repeated_plan.order_id == order.order_id
    assert repeated_order.order_id == order.order_id
    assert len(service.plans.list_plans()) == 1
    assert len(service.portfolio.list_orders()) == 1
    assert service.portfolio.get_position("RELIANCE").signed_quantity == 0


def test_quantity_cannot_exceed_current_risk_approved_amount(tmp_path):
    service = make_service(tmp_path / "paper.sqlite3")
    with pytest.raises(ValueError, match="exceeds"):
        submit(
            service, quantity=21,
            config=RiskConfig(risk_per_trade_pct=0.1),
        )
    assert service.portfolio.list_orders() == []


def test_partial_fill_is_protected_and_recovered_after_restart(tmp_path):
    database = tmp_path / "paper.sqlite3"
    service = make_service(database)
    plan, order = submit(service)

    position = service.fill_entry(
        signal_id=plan.signal_id, fill_price=100.0, quantity=2
    )
    assert position.signed_quantity == 2
    assert service.plans.get(plan.signal_id).state is PaperPlanState.PROTECTED

    recovered = make_service(database)
    recovered_plan = recovered.plans.get(plan.signal_id)
    assert recovered_plan.state is PaperPlanState.PROTECTED
    assert recovered.portfolio.get_position("RELIANCE").signed_quantity == 2

    candle = Candle(
        symbol="RELIANCE",
        timestamp=datetime(2026, 12, 22, 9, 35, tzinfo=timezone.utc),
        open=94.0, high=100.0, low=93.0, close=94.0,
        volume=1000, complete=True,
    )
    events = recovered.process_completed_candle(candle)
    assert len(events) == 1
    assert events[0]["reason"] == "STOP_LOSS"
    assert recovered.portfolio.get_position("RELIANCE").signed_quantity == 0
    assert recovered.plans.get(plan.signal_id).state is PaperPlanState.COMPLETED

    closed = recovered.risk_ledger.snapshot(
        as_of=datetime(2026, 12, 22, 9, 40, tzinfo=timezone.utc)
    )
    assert closed.closed_trade_count == 1
    assert closed.daily_realized_pnl == pytest.approx(-12.0)
    assert closed.consecutive_losses == 1

    # Restart replays the completed protective lifecycle without duplicating
    # the outcome, including the crash-recovery path after the plan is complete.
    restarted = make_service(database)
    replayed = restarted.risk_ledger.snapshot(
        as_of=datetime(2026, 12, 22, 9, 40, tzinfo=timezone.utc)
    )
    assert replayed.closed_trade_count == 1
    assert replayed.daily_realized_pnl == pytest.approx(-12.0)
    assert replayed.consecutive_losses == 1


def test_plan_levels_are_immutable_for_replayed_signal(tmp_path):
    service = make_service(tmp_path / "paper.sqlite3")
    submit(service)
    with pytest.raises(ValueError, match="different immutable"):
        service.plans.reserve(
            signal_id="strategy-a:RELIANCE:BUY:2026-12-22T09:30:00+00:00",
            idempotency_key="different-key", symbol="RELIANCE",
            side=OrderSide.BUY, quantity=4, entry_reference=100.0,
            stop_price=96.0, target_price=110.0,
        )
