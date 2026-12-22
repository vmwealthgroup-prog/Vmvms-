"""Paper-only signal execution coordinator with durable protection recovery.

This service is intentionally not wired to application startup or public API.
It can only use PaperBroker through PaperPortfolio and requires durable SQLite
order, fill, intent, and protection storage.
"""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256

from backend.app.execution.intent_store import IntentState
from backend.app.execution.models import OrderStatus
from backend.app.execution.paper_execution_plans import (
    PaperEntryPlan, PaperPlanState, SQLitePaperEntryPlanStore,
)
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.protective_exits import PaperProtectiveExitManager
from backend.app.execution.risk_ledger import SQLitePaperRiskLedger
from backend.app.execution.protocol import OrderSide
from backend.app.market_data.models import Candle
from backend.app.strategy.risk import RiskConfig, RiskContext, TradeDirection, assess_trade


class PaperSignalExecutionService:
    """Coordinate risk-checked paper orders, fills and protective plans.

    No live broker adapter is accepted. This service evaluates the risk
    context itself immediately before reserving and submitting a paper order.
    """

    def __init__(
        self, *, portfolio: PaperPortfolio,
        protective_exits: PaperProtectiveExitManager,
        plans: SQLitePaperEntryPlanStore,
        risk_ledger: SQLitePaperRiskLedger,
    ) -> None:
        if not isinstance(portfolio, PaperPortfolio):
            raise ValueError("A PaperPortfolio is required")
        if not isinstance(protective_exits, PaperProtectiveExitManager):
            raise ValueError("A paper protective-exit manager is required")
        if not isinstance(plans, SQLitePaperEntryPlanStore):
            raise ValueError("A durable paper plan store is required")
        if not isinstance(risk_ledger, SQLitePaperRiskLedger):
            raise ValueError("A durable paper risk ledger is required")
        broker = portfolio.broker
        order_store = broker.order_store
        intent_store = broker.intent_store
        if order_store is None or intent_store is None:
            raise ValueError("Durable paper order and idempotency stores are required")
        paths = {
            str(order_store.database_path),
            str(intent_store.database_path),
            str(plans.database_path),
            str(risk_ledger.database_path),
        }
        if len(paths) != 1:
            raise ValueError("Paper orders, intents and execution plans must share one SQLite database")
        if protective_exits.portfolio is not portfolio:
            raise ValueError("Protective exits must use the same paper portfolio")
        self.portfolio = portfolio
        self.protective_exits = protective_exits
        self.plans = plans
        self.risk_ledger = risk_ledger
        try:
            self._recover_protection()
            self._sync_completed_trade_outcomes()
        except Exception:
            self.portfolio.broker.pause_entries()
            raise

    @staticmethod
    def _idempotency_key(signal_id: str) -> str:
        digest = sha256(signal_id.encode("utf-8")).hexdigest()
        return f"paper-signal:{digest}"

    def submit_approved_signal(
        self, *, signal_id: str, symbol: str, side: OrderSide,
        quantity: int, entry_reference: float, stop_price: float,
        target_price: float, risk_context: RiskContext,
        risk_config: RiskConfig,
    ) -> tuple[PaperEntryPlan, object]:
        """Evaluate risk, then reserve metadata before paper order submission."""
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValueError("Quantity must be a positive integer")
        if side not in {OrderSide.BUY, OrderSide.SELL}:
            raise ValueError("Unsupported paper order side")
        if self.portfolio.broker.entries_paused:
            raise ValueError("Paper entries are paused by the kill switch")
        direction = TradeDirection.LONG if side is OrderSide.BUY else TradeDirection.SHORT
        key = self._idempotency_key(signal_id)
        existing = self.plans.get(signal_id)
        if existing is not None:
            plan, _created = self.plans.reserve(
                signal_id=signal_id, idempotency_key=key, symbol=symbol,
                side=side, quantity=quantity, entry_reference=entry_reference,
                stop_price=stop_price, target_price=target_price,
            )
            if plan.state is PaperPlanState.COMPLETED:
                raise ValueError("This signal has already completed")
            if plan.order_id is not None:
                order = self.portfolio.broker.submit_idempotent(
                    key, plan.symbol, side, quantity, limit_price=entry_reference,
                )
                return self.plans.attach_order(signal_id, order.order_id), order

        active_orders = [
            order for order in self.portfolio.list_orders()
            if order.status in {
                OrderStatus.PENDING, OrderStatus.PARTIALLY_FILLED,
                OrderStatus.CANCEL_PENDING,
            }
        ]
        effective_context = replace(
            risk_context,
            open_positions=risk_context.open_positions + len(active_orders),
            already_holding_symbol=(
                risk_context.already_holding_symbol
                or any(order.symbol == symbol.strip().upper() for order in active_orders)
            ),
        )
        decision = assess_trade(
            symbol=symbol, direction=direction, entry_price=entry_reference,
            stop_price=stop_price, target_price=target_price,
            context=effective_context, config=risk_config,
        )
        if not decision.approved:
            raise ValueError(decision.reason)
        if quantity > decision.quantity:
            raise ValueError("Requested quantity exceeds the current risk-approved quantity")

        plan, _created = self.plans.reserve(
            signal_id=signal_id, idempotency_key=key, symbol=symbol,
            side=side, quantity=quantity, entry_reference=entry_reference,
            stop_price=stop_price, target_price=target_price,
        )
        if plan.state is PaperPlanState.COMPLETED:
            raise ValueError("This signal has already completed")
        order = self.portfolio.broker.submit_idempotent(
            key, plan.symbol, side, quantity, limit_price=entry_reference,
        )
        linked = self.plans.attach_order(signal_id, order.order_id)
        return linked, order

    def fill_entry(
        self, *, signal_id: str, fill_price: float,
        quantity: int | None = None,
    ):
        """Record an explicit simulated fill, then persist protection for it."""
        plan = self.plans.get(signal_id)
        if plan is None or plan.order_id is None:
            raise ValueError("Signal has no submitted paper order")
        if plan.state is PaperPlanState.COMPLETED:
            raise ValueError("Completed paper plan cannot be filled")
        order = self.portfolio.broker.get_order(plan.order_id)
        if order is None:
            self.portfolio.broker.pause_entries()
            raise RuntimeError("Paper order is missing; entries paused for reconciliation")
        position = self.portfolio.fill_order(plan.order_id, fill_price, quantity)
        updated_order = self.portfolio.broker.get_order(plan.order_id)
        if updated_order is None or updated_order.filled_quantity < 1:
            raise RuntimeError("Paper fill was not confirmed")
        # A crash between fill persistence and this registration is repaired
        # by _recover_protection() when the service is reconstructed.
        try:
            self.protective_exits.register(
                plan.order_id, stop_price=plan.stop_price,
                target_price=plan.target_price,
            )
            self.plans.set_state(signal_id, PaperPlanState.PROTECTED)
        except Exception:
            self.portfolio.broker.pause_entries()
            raise
        return position

    def process_completed_candle(self, candle: Candle):
        """Run paper-only protective exits and persist completed plan states."""
        try:
            events = self.protective_exits.process_completed_candle(candle)
            for plan in self.plans.list_plans():
                if plan.order_id is None:
                    continue
                protection = self.protective_exits.get_plan(plan.order_id)
                if protection is None or not protection.completed:
                    continue
                position = self.portfolio.get_position(plan.symbol)
                if position.signed_quantity != 0:
                    raise RuntimeError(
                        "Protective plan is complete but its paper position is not flat"
                    )
                if plan.state is PaperPlanState.PROTECTED:
                    self.plans.set_state(plan.signal_id, PaperPlanState.COMPLETED)
            self._sync_completed_trade_outcomes()
            return events
        except Exception:
            self.portfolio.broker.pause_entries()
            raise


    def _record_completed_trade(self, plan: PaperEntryPlan) -> None:
        """Derive one outcome from reconciled entry and exit order fills."""
        if plan.order_id is None:
            raise RuntimeError("Completed paper plan has no entry order")
        protection = self.protective_exits.get_plan(plan.order_id)
        if (
            protection is None or not protection.completed
            or not protection.exit_order_id or protection.completed_at is None
        ):
            raise RuntimeError("Completed paper trade lacks durable exit evidence")
        entry = self.portfolio.broker.get_order(plan.order_id)
        exit_order = self.portfolio.broker.get_order(protection.exit_order_id)
        if entry is None or exit_order is None:
            raise RuntimeError("Completed paper trade references a missing order")
        expected_exit_side = (
            OrderSide.SELL if entry.side is OrderSide.BUY else OrderSide.BUY
        )
        if (
            entry.filled_quantity < 1
            or exit_order.side is not expected_exit_side
            or exit_order.filled_quantity != entry.filled_quantity
            or entry.average_fill_price is None
            or exit_order.average_fill_price is None
        ):
            raise RuntimeError("Entry and exit fills do not reconcile to one closed trade")
        direction = 1.0 if entry.side is OrderSide.BUY else -1.0
        gross_pnl = (
            (exit_order.average_fill_price - entry.average_fill_price)
            * entry.filled_quantity * direction
        )
        # The paper fill model has no commission/tax model yet. Zero costs are
        # explicit simulation assumptions, not estimates of real brokerage.
        self.risk_ledger.record_closed_trade(
            trade_id=plan.signal_id,
            closed_at=protection.completed_at,
            gross_pnl=gross_pnl,
            fees=0.0,
            other_costs=0.0,
        )

    def _sync_completed_trade_outcomes(self) -> None:
        """Idempotently repair the plan-to-risk-ledger gap after a restart."""
        for plan in self.plans.list_plans():
            if plan.state is not PaperPlanState.COMPLETED or plan.order_id is None:
                continue
            protection = self.protective_exits.get_plan(plan.order_id)
            if protection is None:
                raise RuntimeError("Completed paper plan has no protective lifecycle record")
            if protection.exit_order_id is not None:
                self._record_completed_trade(plan)

    def _recover_protection(self) -> None:
        """Rebuild missing protection after a crash; fail closed on ambiguity."""
        broker = self.portfolio.broker
        for plan in self.plans.list_plans():
            if plan.state is PaperPlanState.RESERVED and plan.order_id is None:
                intent = broker.intent_store.get(plan.idempotency_key)
                if intent is None or intent.state is IntentState.RESERVED:
                    broker.pause_entries()
                    raise RuntimeError(
                        "Unresolved reserved paper plan; entries paused pending reconciliation"
                    )
                order = broker.get_order(intent.internal_order_id)
                if order is None:
                    broker.pause_entries()
                    raise RuntimeError(
                        "Paper intent has no matching durable order; entries paused"
                    )
                self.plans.attach_order(plan.signal_id, order.order_id)
                plan = self.plans.get(plan.signal_id)
            if plan is None or plan.order_id is None:
                broker.pause_entries()
                raise RuntimeError("Paper plan/order relationship is incomplete")
            order = broker.get_order(plan.order_id)
            if order is None:
                broker.pause_entries()
                raise RuntimeError("Paper plan references a missing order")
            if order.filled_quantity > 0:
                protection = self.protective_exits.register(
                    plan.order_id, stop_price=plan.stop_price,
                    target_price=plan.target_price,
                )
                if protection.completed and protection.exit_order_id:
                    if self.portfolio.get_position(plan.symbol).signed_quantity != 0:
                        broker.pause_entries()
                        raise RuntimeError(
                            "Completed protective exit does not reconcile to a flat position"
                        )
                    if plan.state is PaperPlanState.PROTECTED:
                        self.plans.set_state(plan.signal_id, PaperPlanState.COMPLETED)
                elif plan.state is PaperPlanState.SUBMITTED:
                    self.plans.set_state(plan.signal_id, PaperPlanState.PROTECTED)
            elif plan.state in {PaperPlanState.PROTECTED, PaperPlanState.COMPLETED}:
                broker.pause_entries()
                raise RuntimeError(
                    "Paper plan claims protection without a confirmed entry fill"
                )
