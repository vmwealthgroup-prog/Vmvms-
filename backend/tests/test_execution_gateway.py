from unittest.mock import Mock

import pytest

from backend.app.execution.execution_gateway import (
    ExecutionSource,
    PaperExecutionCommand,
    PaperExecutionGateway,
)
from backend.app.execution.protocol import OrderSide
from backend.app.strategy.risk import RiskConfig, RiskContext


def command(source=ExecutionSource.MANUAL, **overrides):
    values = {
        "intent_id": "ui-click-001",
        "symbol": "RELIANCE",
        "side": OrderSide.BUY,
        "quantity": 1,
        "entry_reference": 100.0,
        "stop_price": 95.0,
        "target_price": 110.0,
        "source": source,
        "human_approved": source is ExecutionSource.MANUAL,
    }
    values.update(overrides)
    return PaperExecutionCommand(**values)


def risk():
    return RiskContext(start_of_day_equity=100000, kill_switch_active=False)


def test_gateway_defaults_both_sources_off_and_never_exposes_live_execution():
    gateway = PaperExecutionGateway(paper_service=Mock())
    assert gateway.live_execution_available is False
    with pytest.raises(RuntimeError, match="Manual paper order entry is disabled"):
        gateway.execute(command(), risk_context=risk(), risk_config=RiskConfig())
    with pytest.raises(RuntimeError, match="Strategy paper order execution is disabled"):
        gateway.execute(
            command(ExecutionSource.STRATEGY),
            risk_context=risk(),
            risk_config=RiskConfig(),
        )


def test_manual_and_strategy_share_the_same_risk_gated_paper_service():
    service = Mock()
    gateway = PaperExecutionGateway(
        paper_service=service,
        manual_orders_enabled=True,
        strategy_orders_enabled=True,
    )
    context, config = risk(), RiskConfig()

    manual = command()
    strategy = command(ExecutionSource.STRATEGY, intent_id="signal-002")
    gateway.execute(manual, risk_context=context, risk_config=config)
    gateway.execute(strategy, risk_context=context, risk_config=config)

    assert service.submit_approved_signal.call_count == 2
    first = service.submit_approved_signal.call_args_list[0].kwargs
    second = service.submit_approved_signal.call_args_list[1].kwargs
    assert first["signal_id"] == "manual:ui-click-001"
    assert second["signal_id"] == "strategy:signal-002"
    assert first["risk_context"] is context and second["risk_context"] is context
    assert first["risk_config"] is config and second["risk_config"] is config


def test_manual_request_requires_human_approval():
    with pytest.raises(ValueError, match="explicit human approval"):
        command(human_approved=False)


@pytest.mark.parametrize(
    "overrides",
    [
        {"quantity": 0},
        {"quantity": True},
        {"entry_reference": float("nan")},
        {"stop_price": 0},
        {"symbol": " "},
    ],
)
def test_invalid_order_intent_is_rejected(overrides):
    with pytest.raises(ValueError):
        command(**overrides)


def test_gateway_rejects_missing_risk_context():
    gateway = PaperExecutionGateway(
        paper_service=Mock(), manual_orders_enabled=True,
    )
    with pytest.raises(ValueError, match="risk context"):
        gateway.execute(command(), risk_context=None, risk_config=RiskConfig())
