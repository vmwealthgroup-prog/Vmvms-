import pytest

from backend.app.execution.kotak_live_broker import KotakLiveBroker
from backend.app.execution.paper_broker import OrderSide, PaperBroker
from backend.app.execution.protocol import ExecutionAdapter


def test_paper_broker_implements_shared_execution_interface():
    assert isinstance(PaperBroker(), ExecutionAdapter)


def test_kotak_adapter_is_present_but_hard_locked():
    # Even contradictory configuration flags cannot unlock the live adapter.
    broker = KotakLiveBroker(enabled=True, human_approved=True)
    assert isinstance(broker, ExecutionAdapter)
    assert broker.execution_available is False
    assert broker.entries_paused is True
    with pytest.raises(RuntimeError, match="locked"):
        broker.resume_entries()
    for side in (OrderSide.BUY, OrderSide.SELL):
        with pytest.raises(RuntimeError, match="disabled"):
            broker.submit("RELIANCE", side, 1, limit_price=100.0)
    # The scaffold has no broker order-placement/history calls.
    assert broker.list_orders() == []


def test_api_status_explicitly_confirms_live_execution_is_unavailable():
    from fastapi.testclient import TestClient
    from backend.app.main import app

    status = TestClient(app).get("/api/status").json()
    assert status["mode"] == "PAPER"
    assert status["paper_trading_enabled"] is True
    assert status["live_trading_enabled"] is False
    assert status["live_order_adapter_enabled"] is False
    assert status["manual_order_api_enabled"] is False
    assert status["resume_api_enabled"] is False
