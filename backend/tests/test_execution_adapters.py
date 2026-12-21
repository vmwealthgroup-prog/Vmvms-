import pytest

from backend.app.execution.kotak_live_broker import KotakLiveBroker
from backend.app.execution.paper_broker import OrderSide, PaperBroker
from backend.app.execution.protocol import ExecutionAdapter


def test_paper_broker_implements_shared_execution_interface():
    assert isinstance(PaperBroker(), ExecutionAdapter)


def test_kotak_adapter_is_present_but_hard_locked():
    broker = KotakLiveBroker(enabled=True, human_approved=True)
    assert isinstance(broker, ExecutionAdapter)
    assert broker.execution_available is False
    assert broker.entries_paused is True
    with pytest.raises(RuntimeError, match="locked"):
        broker.resume_entries()
    with pytest.raises(RuntimeError, match="disabled"):
        broker.submit("RELIANCE", OrderSide.BUY, 1)
    assert broker.list_orders() == []
