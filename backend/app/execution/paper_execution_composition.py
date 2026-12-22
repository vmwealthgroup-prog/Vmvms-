"""Fail-closed construction of the paper execution components.

This module composes existing paper-only services but does not expose an API,
resume the broker, or enable either execution source.
"""
from __future__ import annotations

from dataclasses import dataclass

from backend.app.execution.execution_gateway import PaperExecutionGateway
from backend.app.execution.intent_store import SQLiteOrderIntentStore
from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.paper_execution_plans import SQLitePaperEntryPlanStore
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.paper_risk_context import PaperRiskContextProvider
from backend.app.execution.paper_signal_execution import PaperSignalExecutionService
from backend.app.execution.protective_exits import PaperProtectiveExitManager
from backend.app.execution.risk_ledger import SQLitePaperRiskLedger
from backend.app.strategy.risk import RiskConfig


@dataclass(frozen=True, slots=True)
class PaperExecutionComponents:
    portfolio: PaperPortfolio
    risk_ledger: SQLitePaperRiskLedger
    plans: SQLitePaperEntryPlanStore
    protective_exits: PaperProtectiveExitManager
    service: PaperSignalExecutionService
    risk_context_provider: PaperRiskContextProvider
    gateway: PaperExecutionGateway


def build_paper_execution_components(
    *,
    broker: PaperBroker,
    database_path: str,
    start_of_day_equity: float,
    risk_config: RiskConfig,
) -> PaperExecutionComponents:
    """Build the shared paper lifecycle against one durable SQLite database.

    A missing/invalid trusted equity value, incompatible broker stores, or any
    recovery/reconciliation error aborts composition. Callers must keep the
    execution gateway unavailable when this function raises.
    """
    if not isinstance(broker, PaperBroker):
        raise ValueError("A paper broker is required")
    if not isinstance(database_path, str) or not database_path.strip():
        raise ValueError("A paper database path is required")
    if broker.order_store is None or broker.intent_store is None:
        raise ValueError("Durable paper order and intent stores are required")
    expected_path = str(database_path)
    if (
        str(broker.order_store.database_path) != expected_path
        or str(broker.intent_store.database_path) != expected_path
    ):
        raise ValueError("Paper broker stores must use the configured paper database")
    if not isinstance(risk_config, RiskConfig):
        raise ValueError("A validated paper risk configuration is required")

    # Startup composition never releases the global entry kill switch.
    broker.pause_entries()
    portfolio = PaperPortfolio(broker=broker, journal=broker.order_store)
    risk_ledger = SQLitePaperRiskLedger(expected_path, trading_timezone="Asia/Kolkata")
    plans = SQLitePaperEntryPlanStore(expected_path)
    protective_exits = PaperProtectiveExitManager(portfolio)
    service = PaperSignalExecutionService(
        portfolio=portfolio,
        protective_exits=protective_exits,
        plans=plans,
        risk_ledger=risk_ledger,
    )
    risk_context_provider = PaperRiskContextProvider(
        risk_ledger=risk_ledger,
        portfolio=portfolio,
        start_of_day_equity=start_of_day_equity,
    )
    gateway = PaperExecutionGateway(
        paper_service=service,
        risk_context_provider=risk_context_provider,
        risk_config=risk_config,
        manual_orders_enabled=False,
        strategy_orders_enabled=False,
    )
    return PaperExecutionComponents(
        portfolio=portfolio,
        risk_ledger=risk_ledger,
        plans=plans,
        protective_exits=protective_exits,
        service=service,
        risk_context_provider=risk_context_provider,
        gateway=gateway,
    )
