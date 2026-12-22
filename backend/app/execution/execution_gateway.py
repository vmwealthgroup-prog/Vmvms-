"""Single paper-only gateway for manual and strategy order intents.

Both entry points share the same risk-checked PaperSignalExecutionService.
There is deliberately no live-broker route in this gateway.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import Any

from backend.app.execution.paper_signal_execution import PaperSignalExecutionService
from backend.app.execution.protocol import OrderSide
from backend.app.strategy.risk import RiskConfig, RiskContext


class ExecutionSource(StrEnum):
    MANUAL = "MANUAL"
    STRATEGY = "STRATEGY"


@dataclass(frozen=True, slots=True)
class PaperExecutionCommand:
    intent_id: str
    symbol: str
    side: OrderSide
    quantity: int
    entry_reference: float
    stop_price: float
    target_price: float
    source: ExecutionSource
    human_approved: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.intent_id, str) or not self.intent_id.strip():
            raise ValueError("A stable intent_id is required")
        if len(self.intent_id) > 200:
            raise ValueError("intent_id is too long")
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError("A trading symbol is required")
        if not isinstance(self.side, OrderSide):
            raise ValueError("Side must be BUY or SELL")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity < 1:
            raise ValueError("Quantity must be a positive integer")
        for value, label in (
            (self.entry_reference, "entry_reference"),
            (self.stop_price, "stop_price"),
            (self.target_price, "target_price"),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
                raise ValueError(f"{label} must be finite and positive")
        if not isinstance(self.source, ExecutionSource):
            raise ValueError("Unsupported execution source")
        if not isinstance(self.human_approved, bool):
            raise ValueError("human_approved must be boolean")
        if self.source is ExecutionSource.MANUAL and not self.human_approved:
            raise ValueError("Manual paper orders require explicit human approval")


class PaperExecutionGateway:
    """Permission-check manual/strategy requests before shared paper execution.

    The two source switches default OFF. Enabling either switch only permits
    paper routing; it never enables or calls a live broker adapter.
    """

    def __init__(
        self,
        *,
        paper_service: PaperSignalExecutionService,
        manual_orders_enabled: bool = False,
        strategy_orders_enabled: bool = False,
    ) -> None:
        if not callable(getattr(paper_service, "submit_approved_signal", None)):
            raise ValueError("A risk-gated paper execution service is required")
        if not isinstance(manual_orders_enabled, bool) or not isinstance(strategy_orders_enabled, bool):
            raise ValueError("Execution source permissions must be boolean")
        self._paper_service = paper_service
        self._manual_orders_enabled = manual_orders_enabled
        self._strategy_orders_enabled = strategy_orders_enabled

    @property
    def live_execution_available(self) -> bool:
        return False

    def execute(
        self,
        command: PaperExecutionCommand,
        *,
        risk_context: RiskContext,
        risk_config: RiskConfig,
    ) -> tuple[Any, Any]:
        if not isinstance(command, PaperExecutionCommand):
            raise TypeError("A validated PaperExecutionCommand is required")
        if not isinstance(risk_context, RiskContext) or not isinstance(risk_config, RiskConfig):
            raise ValueError("Current risk context and validated risk configuration are required")
        if command.source is ExecutionSource.MANUAL and not self._manual_orders_enabled:
            raise RuntimeError("Manual paper order entry is disabled")
        if command.source is ExecutionSource.STRATEGY and not self._strategy_orders_enabled:
            raise RuntimeError("Strategy paper order execution is disabled")

        return self._paper_service.submit_approved_signal(
            signal_id=f"{command.source.value.lower()}:{command.intent_id}",
            symbol=command.symbol,
            side=command.side,
            quantity=command.quantity,
            entry_reference=command.entry_reference,
            stop_price=command.stop_price,
            target_price=command.target_price,
            risk_context=risk_context,
            risk_config=risk_config,
        )
