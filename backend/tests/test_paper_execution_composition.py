import pytest

from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.execution_gateway import ExecutionSource, PaperExecutionCommand
from backend.app.execution.protocol import OrderSide
from backend.app.execution.intent_store import SQLiteOrderIntentStore
from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.paper_execution_composition import (
    build_paper_execution_components,
)
from backend.app.strategy.risk import RiskConfig


def make_broker(database):
    return PaperBroker(
        "PAPER",
        order_store=SQLitePaperOrderStore(database),
        intent_store=SQLiteOrderIntentStore(database),
    )


def test_composition_uses_one_database_and_keeps_all_order_sources_off(tmp_path):
    database = str(tmp_path / "paper.sqlite3")
    broker = make_broker(database)
    broker.pause_entries()

    components = build_paper_execution_components(
        broker=broker,
        database_path=database,
        start_of_day_equity=100000,
        risk_config=RiskConfig(),
    )

    assert components.portfolio.broker is broker
    assert components.service.portfolio is components.portfolio
    assert components.service.risk_ledger is components.risk_ledger
    assert components.gateway.live_execution_available is False
    command = PaperExecutionCommand(
        intent_id="manual-check", symbol="RELIANCE", side=OrderSide.BUY,
        quantity=1, entry_reference=100, stop_price=95, target_price=110,
        source=ExecutionSource.MANUAL, human_approved=True,
    )
    with pytest.raises(RuntimeError, match="Manual paper order entry is disabled"):
        components.gateway.execute(command)
    assert broker.entries_paused is True


@pytest.mark.parametrize("equity", [0, -1, float("nan"), True, None])
def test_invalid_trusted_equity_fails_composition_closed(tmp_path, equity):
    database = str(tmp_path / "paper.sqlite3")
    with pytest.raises(ValueError):
        build_paper_execution_components(
            broker=make_broker(database),
            database_path=database,
            start_of_day_equity=equity,
            risk_config=RiskConfig(),
        )


def test_mismatched_database_path_fails_closed(tmp_path):
    database = str(tmp_path / "paper.sqlite3")
    with pytest.raises(ValueError, match="configured paper database"):
        build_paper_execution_components(
            broker=make_broker(database),
            database_path=str(tmp_path / "other.sqlite3"),
            start_of_day_equity=100000,
            risk_config=RiskConfig(),
        )

def test_composed_risk_context_uses_broker_pause_as_kill_switch(tmp_path):
    database = str(tmp_path / "paper.sqlite3")
    broker = make_broker(database)
    broker.pause_entries()

    components = build_paper_execution_components(
        broker=broker,
        database_path=database,
        start_of_day_equity=100000,
        risk_config=RiskConfig(),
    )

    context = components.risk_context_provider.build(symbol="RELIANCE")
    assert context.kill_switch_active is True


def test_strategy_source_is_also_disabled_by_default(tmp_path):
    database = str(tmp_path / "paper.sqlite3")
    broker = make_broker(database)
    components = build_paper_execution_components(
        broker=broker,
        database_path=database,
        start_of_day_equity=100000,
        risk_config=RiskConfig(),
    )
    command = PaperExecutionCommand(
        intent_id="strategy-check", symbol="RELIANCE", side=OrderSide.BUY,
        quantity=1, entry_reference=100, stop_price=95, target_price=110,
        source=ExecutionSource.STRATEGY,
    )

    with pytest.raises(RuntimeError, match="Strategy paper order execution is disabled"):
        components.gateway.execute(command)
    assert broker.list_orders() == []
