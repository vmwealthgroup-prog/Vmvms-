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


def make_gateway(*, service=None, manual=False, strategy=False, provider=None):
    provider = provider or Mock()
    provider.build.return_value = RiskContext(
        start_of_day_equity=100000, kill_switch_active=False
    )
    service = service or Mock()
    gateway = PaperExecutionGateway(
        paper_service=service,
        risk_context_provider=provider,
        risk_config=RiskConfig(),
        manual_orders_enabled=manual,
        strategy_orders_enabled=strategy,
    )
    return gateway, service, provider


def test_gateway_defaults_both_sources_off_and_never_exposes_live_execution():
    gateway, service, provider = make_gateway()
    assert gateway.live_execution_available is False
    with pytest.raises(RuntimeError, match="Manual paper order entry is disabled"):
        gateway.execute(command())
    with pytest.raises(RuntimeError, match="Strategy paper order execution is disabled"):
        gateway.execute(command(ExecutionSource.STRATEGY))
    provider.build.assert_not_called()
    service.submit_approved_signal.assert_not_called()


def test_manual_and_strategy_share_gateway_and_get_fresh_trusted_context():
    service, provider = Mock(), Mock()
    first_context = RiskContext(start_of_day_equity=100000, kill_switch_active=False)
    second_context = RiskContext(
        start_of_day_equity=100000, realized_pnl=-250,
        consecutive_losses=1, kill_switch_active=False,
    )
    provider.build.side_effect = [first_context, second_context]
    gateway, service, provider = make_gateway(
        service=service, provider=provider, manual=True, strategy=True,
    )

    gateway.execute(command())
    gateway.execute(command(ExecutionSource.STRATEGY, intent_id="signal-002"))

    assert provider.build.call_args_list[0].kwargs == {"symbol": "RELIANCE"}
    assert provider.build.call_args_list[1].kwargs == {"symbol": "RELIANCE"}
    assert service.submit_approved_signal.call_count == 2
    first = service.submit_approved_signal.call_args_list[0].kwargs
    second = service.submit_approved_signal.call_args_list[1].kwargs
    assert first["signal_id"] == "manual:ui-click-001"
    assert second["signal_id"] == "strategy:signal-002"
    assert first["risk_context"] is first_context
    assert second["risk_context"] is second_context
    assert first["risk_config"] is second["risk_config"]


def test_provider_failure_blocks_order_without_fallback():
    gateway, service, provider = make_gateway(manual=True)
    provider.build.side_effect = RuntimeError("risk ledger unavailable")
    with pytest.raises(RuntimeError, match="risk ledger unavailable"):
        gateway.execute(command())
    service.submit_approved_signal.assert_not_called()


def test_gateway_does_not_accept_dashboard_risk_context():
    gateway, service, _provider = make_gateway(manual=True)
    with pytest.raises(TypeError):
        gateway.execute(
            command(),
            risk_context=RiskContext(start_of_day_equity=1, kill_switch_active=False),
        )
    service.submit_approved_signal.assert_not_called()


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
