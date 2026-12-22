from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend.app import main
from backend.app.strategy.lifecycle_store import SQLiteSignalLifecycleStore
from backend.app.strategy.signal_engine import SignalSide, StrategySignal
from backend.app.strategy.state_machine import SignalLifecycle


def make_signal(symbol: str, side: SignalSide) -> StrategySignal:
    stamp = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    buy = side is SignalSide.BUY
    return StrategySignal(
        symbol=symbol,
        side=side,
        candle_timestamp=stamp,
        trigger_price=101.0 if buy else 99.0,
        invalidation_price=99.0 if buy else 101.0,
        rvol=2.5,
        reason="completed 5m momentum-pullback confirmation",
    )


def test_signals_api_returns_persisted_buy_and_sell_signals_after_restart(
    monkeypatch, tmp_path
):
    database = tmp_path / "signals.sqlite3"
    store = SQLiteSignalLifecycleStore(database)
    lifecycle = SignalLifecycle(ttl_bars=2)
    lifecycle.register(make_signal("RELIANCE", SignalSide.BUY))
    lifecycle.register(make_signal("INFY", SignalSide.SELL))
    store.save(lifecycle)

    # Simulate application restart by loading a fresh registry from SQLite.
    monkeypatch.setattr(main, "signal_lifecycle_store", store)
    monkeypatch.setattr(main, "signal_lifecycle", store.load())

    response = TestClient(main.app).get("/api/strategy/signals")

    assert response.status_code == 200
    payload = response.json()
    assert payload["active_count"] == 2
    assert payload["ttl_bars"] == 2
    assert payload["bar_minutes"] == 5
    assert {item["symbol"] for item in payload["signals"]} == {"RELIANCE", "INFY"}
    assert {item["side"] for item in payload["signals"]} == {"BUY", "SELL"}
    assert all(item["status"] == "ACTIVE" for item in payload["signals"])
    assert payload["orders_placed"] == 0
    assert payload["scanner_connected"] is False
    assert payload["live_execution_enabled"] is False


def test_signals_api_is_local_only():
    response = TestClient(main.app, client=("203.0.113.10", 12345)).get(
        "/api/strategy/signals"
    )
    assert response.status_code == 403
