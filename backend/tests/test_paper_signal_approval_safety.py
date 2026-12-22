from fastapi.testclient import TestClient

from backend.app.main import app


def test_paper_order_creation_stays_blocked_until_approval_pipeline_is_released():
    client = TestClient(app)

    response = client.post("/api/paper/orders", json={
        "symbol": "RELIANCE",
        "side": "BUY",
        "quantity": 1,
        "limit_price": 100.0,
    })

    assert response.status_code == 403
    assert "risk-gated paper pipeline" in response.json()["detail"]
    assert client.get("/api/paper/orders").json() == []


def test_paper_resume_stays_blocked_without_authenticated_human_approval():
    response = TestClient(app).post("/api/paper/resume")

    assert response.status_code == 409
    assert "authenticated human approval" in response.json()["detail"]


def test_signal_api_explicitly_reports_no_orders_and_live_execution_disabled():
    data = TestClient(app).get("/api/strategy/signals").json()

    assert data["orders_placed"] == 0
    assert data["live_execution_enabled"] is False



def test_strategy_config_api_reports_automatic_execution_unavailable():
    client = TestClient(app)

    response = client.get("/api/strategy/config")

    assert response.status_code == 200
    data = response.json()
    assert data["auto_trade_available"] is False
    assert data["live_execution_enabled"] is False


def test_strategy_config_api_rejects_auto_execution_until_release():
    client = TestClient(app)
    response = client.put("/api/strategy/config", json={
        "instrument_type": "STOCK",
        "instrument_key": "NSE:RELIANCE",
        "strategy": "momentum_pullback",
        "timeframe": "5m",
        "quantity": 1,
        "stop_loss_pct": 1,
        "target_r_multiple": 2,
        "trailing_stop_enabled": True,
        "trading_start": "09:30",
        "trading_end": "15:00",
        "risk_per_trade_pct": 0.25,
        "max_daily_loss_rupees": 1000,
        "max_open_positions": 2,
        "execution_destination": "PAPER",
        "auto_trade_enabled": True,
    })

    assert response.status_code == 422
    assert client.get("/api/status").json()["live_trading_enabled"] is False
    assert client.get("/api/status").json()["live_order_adapter_enabled"] is False
