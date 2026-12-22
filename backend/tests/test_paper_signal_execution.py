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
from backend.app.execution.protocol import OrderSide
from backend.app.market_data.models import Candle
from backend.app.strategy.risk import RiskDecision


def make_service(database):
    orders = SQLitePaperOrderStore(database)
    intents = SQLiteOrderIntentStore(database)
    broker = PaperBroker(order_store=orders, intent_store=intents)
    portfolio = PaperPortfolio(broker=broker, journal=orders)
    protection = PaperProtectiveExitManager(portfolio)
    plans = SQLitePaperEntryPlanStore(database)
    return PaperSignalExecutionService(
        portfolio=portfolio, protective_exits=protection, plans=plans
    )


def approved(quantity=4):
    return RiskDecision(
        approved=True, quantity=quantity, lots=quantity,
        allowed_risk_amount=100.0, planned_reward_risk=2.0,
        reason="Approved by test risk gate",
    )


def submit(service, *, quantity=4, risk=None):
    return service.submit_approved_signal(
        signal_id="strategy-a:RELIANCE:BUY:2026-12-22T09:30:00+00:00",
        symbol="RELIANCE", side=OrderSide.BUY, quantity=quantity,
        entry_reference=100.0, stop_price=95.0, target_price=110.0,
        risk_decision=risk or approved(),
    )


def test_risk_rejection_creates_no_plan_or_order(tmp_path):
    service = make_service(tmp_path / "paper.sqlite3")
    with pytest.raises(ValueError, match="risk-approved"):
        submit(service, risk=RiskDecision(
            approved=False, quantity=0, lots=0, allowed_risk_amount=0,
            planned_reward_risk=0, reason="Kill switch",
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


def test_quantity_cannot_exceed_risk_approved_amount(tmp_path):
    service = make_service(tmp_path / "paper.sqlite3")
    with pytest.raises(ValueError, match="exceeds"):
        submit(service, quantity=5, risk=approved(quantity=4))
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
