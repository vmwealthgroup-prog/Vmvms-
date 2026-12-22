from pathlib import Path

import pytest

from backend.app import main
from backend.app.execution.intent_store import SQLiteOrderIntentStore
from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.paper_broker import PaperBroker


def install_isolated_paper_broker(monkeypatch, database: Path):
    database_path = str(database)
    broker = PaperBroker(
        "PAPER",
        order_store=SQLitePaperOrderStore(database_path),
        intent_store=SQLiteOrderIntentStore(database_path),
    )
    monkeypatch.setattr(main, "paper_broker", broker)
    monkeypatch.setattr(main.settings, "paper_database_path", database_path)
    monkeypatch.setattr(main.settings, "global_kill_switch", True)
    return broker


@pytest.mark.asyncio
async def test_startup_without_trusted_equity_keeps_gateway_unavailable(monkeypatch, tmp_path):
    broker = install_isolated_paper_broker(monkeypatch, tmp_path / "paper.sqlite3")
    monkeypatch.setattr(main.settings, "paper_start_of_day_equity_rupees", 0)

    await main.initialize_paper_execution_components()

    assert main.app.state.paper_execution_components is None
    assert main.app.state.paper_execution_gateway is None
    assert main.app.state.paper_execution_status["composed"] is False
    assert main.app.state.paper_execution_status["manual_orders_enabled"] is False
    assert main.app.state.paper_execution_status["strategy_orders_enabled"] is False
    assert broker.entries_paused is True


@pytest.mark.asyncio
async def test_startup_composes_services_but_keeps_all_order_entry_locked(monkeypatch, tmp_path):
    broker = install_isolated_paper_broker(monkeypatch, tmp_path / "paper.sqlite3")
    monkeypatch.setattr(main.settings, "paper_start_of_day_equity_rupees", 100000)

    await main.initialize_paper_execution_components()

    components = main.app.state.paper_execution_components
    assert components is not None
    assert main.app.state.paper_execution_gateway is components.gateway
    assert main.app.state.paper_execution_status["composed"] is True
    assert main.app.state.paper_execution_status["manual_orders_enabled"] is False
    assert main.app.state.paper_execution_status["strategy_orders_enabled"] is False
    assert components.gateway.live_execution_available is False
    assert broker.entries_paused is True


@pytest.mark.asyncio
async def test_startup_composition_failure_fails_closed(monkeypatch, tmp_path):
    broker = install_isolated_paper_broker(monkeypatch, tmp_path / "paper.sqlite3")
    monkeypatch.setattr(main.settings, "paper_start_of_day_equity_rupees", 100000)

    def fail_composition(**_kwargs):
        raise RuntimeError("simulated recovery failure")

    monkeypatch.setattr(main, "build_paper_execution_components", fail_composition)
    await main.initialize_paper_execution_components()

    assert main.app.state.paper_execution_components is None
    assert main.app.state.paper_execution_gateway is None
    assert main.app.state.paper_execution_status["composed"] is False
    assert broker.entries_paused is True
