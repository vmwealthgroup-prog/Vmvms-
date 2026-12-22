from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.app import main
from backend.app.market_data.quality import MarketQualitySnapshot, MarketQualityStore
from backend.app.strategy.signal_engine import SignalSide, StrategySignal
from backend.app.strategy.state_machine import SignalLifecycle


def setup_preview(monkeypatch, *, signal_age_minutes=1, quote_age_seconds=1):
    now = datetime.now(timezone.utc)
    stamp = (now - timedelta(minutes=signal_age_minutes)).isoformat()
    signal = StrategySignal(
        symbol="RELIANCE",
        side=SignalSide.BUY,
        candle_timestamp=stamp,
        trigger_price=101.0,
        invalidation_price=99.0,
        rvol=2.5,
        reason="completed 5m momentum-pullback confirmation",
    )
    lifecycle = SignalLifecycle(ttl_bars=2)
    record = lifecycle.register(signal)
    monkeypatch.setattr(main, "signal_lifecycle", lifecycle)
    monkeypatch.setattr(main, "signal_lifecycle_store", SimpleNamespace(save=lambda _value: None))

    quality = MarketQualityStore(max_age_seconds=30)
    quality.update(MarketQualitySnapshot(
        symbol="RELIANCE",
        observed_at=now - timedelta(seconds=quote_age_seconds),
        source="KOTAK_NEO",
        daily_move_pct=1.2,
        rvol=2.5,
        bid=100.0,
        ask=100.2,
        average_turnover=100000000.0,
    ))
    monkeypatch.setattr(main, "market_quality_store", quality)
    monkeypatch.setattr(
        main, "strategy_config_store",
        SimpleNamespace(get=lambda: {"target_r_multiple": 2.0}),
    )
    return record


def test_paper_signal_preview_is_read_only_and_never_submits_order(monkeypatch):
    record = setup_preview(monkeypatch)
    before = main.paper_broker.list_orders()

    response = TestClient(main.app).post(
        "/api/paper/signal-preview",
        json={"signal_id": record.signal_id, "side": "BUY"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["preview_only"] is True
    assert payload["order_submitted"] is False
    assert payload["execution_mode"] == "PAPER_PREVIEW_ONLY"
    assert payload["symbol"] == "RELIANCE"
    assert payload["side"] == "BUY"
    assert payload["entry_reference"] == 100.2
    assert payload["stop_reference"] == 99.0
    assert round(payload["target_reference"], 2) == 102.6
    assert payload["quantity"] is None
    assert payload["can_submit"] is False
    assert payload["live_execution_enabled"] is False
    assert main.paper_broker.list_orders() == before


def test_paper_signal_preview_rejects_side_mismatch(monkeypatch):
    record = setup_preview(monkeypatch)
    response = TestClient(main.app).post(
        "/api/paper/signal-preview",
        json={"signal_id": record.signal_id, "side": "SELL"},
    )
    assert response.status_code == 409
    assert "does not match" in response.json()["detail"]


def test_paper_signal_preview_rejects_expired_signal(monkeypatch):
    record = setup_preview(monkeypatch, signal_age_minutes=20)
    response = TestClient(main.app).post(
        "/api/paper/signal-preview",
        json={"signal_id": record.signal_id, "side": "BUY"},
    )
    assert response.status_code == 409
    assert "expired" in response.json()["detail"]


def test_paper_signal_preview_rejects_stale_quote(monkeypatch):
    record = setup_preview(monkeypatch, quote_age_seconds=60)
    response = TestClient(main.app).post(
        "/api/paper/signal-preview",
        json={"signal_id": record.signal_id, "side": "BUY"},
    )
    assert response.status_code == 409
    assert "Fresh market quote" in response.json()["detail"]


def test_paper_signal_preview_is_local_only(monkeypatch):
    record = setup_preview(monkeypatch)
    response = TestClient(main.app, client=("203.0.113.10", 12345)).post(
        "/api/paper/signal-preview",
        json={"signal_id": record.signal_id, "side": "BUY"},
    )
    assert response.status_code == 403



def test_paper_sell_preview_uses_bid_and_places_no_order(monkeypatch):
    now = datetime.now(timezone.utc)
    signal = StrategySignal(
        symbol="RELIANCE",
        side=SignalSide.SELL,
        candle_timestamp=now.isoformat(),
        trigger_price=99.0,
        invalidation_price=101.0,
        rvol=2.5,
        reason="completed 5m bearish momentum-pullback confirmation",
    )
    lifecycle = SignalLifecycle(ttl_bars=2)
    record = lifecycle.register(signal)
    monkeypatch.setattr(main, "signal_lifecycle", lifecycle)
    monkeypatch.setattr(main, "signal_lifecycle_store", SimpleNamespace(save=lambda _value: None))
    quality = MarketQualityStore(max_age_seconds=30)
    quality.update(MarketQualitySnapshot(
        symbol="RELIANCE", observed_at=now, source="KOTAK_NEO",
        daily_move_pct=-1.2, rvol=2.5, bid=99.8, ask=100.0,
        average_turnover=100000000.0,
    ))
    monkeypatch.setattr(main, "market_quality_store", quality)
    monkeypatch.setattr(
        main, "strategy_config_store",
        SimpleNamespace(get=lambda: {"target_r_multiple": 2.0}),
    )
    before = main.paper_broker.list_orders()

    response = TestClient(main.app).post(
        "/api/paper/signal-preview",
        json={"signal_id": record.signal_id, "side": "SELL"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["entry_reference"] == 99.8
    assert data["stop_reference"] == 101.0
    assert round(data["target_reference"], 2) == 97.4
    assert data["preview_only"] is True
    assert data["order_submitted"] is False
    assert data["can_submit"] is False
    assert main.paper_broker.list_orders() == before


def test_paper_signal_preview_rejects_target_below_minimum_reward_risk(monkeypatch):
    setup_preview(monkeypatch)
    monkeypatch.setattr(
        main, "strategy_config_store",
        SimpleNamespace(get=lambda: {"target_r_multiple": 1.0}),
    )

    response = TestClient(main.app).post(
        "/api/paper/signal-preview",
        json={"signal_id": main.signal_lifecycle.snapshot()[0]["signal_id"], "side": "BUY"},
    )

    assert response.status_code == 422
    assert "minimum reward/risk" in response.json()["detail"]
    assert main.paper_broker.list_orders() == []
