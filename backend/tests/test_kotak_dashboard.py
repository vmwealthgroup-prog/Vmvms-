from datetime import datetime, timezone

from fastapi.testclient import TestClient
from backend.app import main
from backend.app.main import app, kotak_sessions, market_candle_store
from backend.app.market_data.models import Candle

class FakeNeo:
    def __init__(self, consumer_key):
        self.consumer_key = consumer_key
        self.login_args = None
        self.mpin = None
    def totp_login(self, **kwargs):
        self.login_args = kwargs
        return {"data": {"token": "view-token", "status": "success", "kType": "View"}}
    def totp_validate(self, **kwargs):
        self.mpin = kwargs["mpin"]
        return {"data": {"token": "trade-token", "status": "success", "kType": "Trade"}}
    def logout(self):
        self.logged_out = True

def factory(key):
    client = FakeNeo(key)
    app.state.neo_clients.append(client)
    return client

def setup_function():
    kotak_sessions.disconnect()
    market_candle_store.clear()
    app.state.neo_clients = []
    kotak_sessions._factory = factory

def test_kotak_dashboard_is_served():
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert "Kotak Neo" in response.text
    assert "localStorage" not in response.text

def test_login_and_mpin_are_two_step_and_secrets_not_returned():
    client = TestClient(app)
    first = client.post("/api/kotak/login", json={
        "consumer_key":"consumer-secret", "mobile_number":"+919999999999",
        "ucc":"UCC123", "totp":"123456"})
    assert first.status_code == 200
    assert first.json() == {"login_pending": True, "message": "TOTP accepted. Enter MPIN to complete connection."}
    second = client.post("/api/kotak/validate", json={"mpin":"998877"})
    assert second.status_code == 200
    assert second.json() == {"connected": True, "message": "Kotak market-data session connected."}
    status = client.get("/api/kotak/status").json()
    assert status["connected"] is True
    assert status["login_pending"] is False
    assert status["mode"] == "PAPER"
    assert status["live_execution_enabled"] is False
    assert status["market_feed"]["state"] == "stopped"
    assert "consumer-secret" not in str(first.json())
    assert "trade-token" not in str(status)
    assert app.state.neo_clients[0].login_args["totp"] == "123456"
    assert app.state.neo_clients[0].mpin == "998877"

def test_mpin_validation_requires_login():
    response = TestClient(app).post("/api/kotak/validate", json={"mpin":"123456"})
    assert response.status_code == 409

def test_invalid_totp_rejected_before_sdk():
    response = TestClient(app).post("/api/kotak/login", json={
        "consumer_key":"x", "mobile_number":"+919999999999", "ucc":"UCC123", "totp":"123"})
    assert response.status_code == 422

def test_disconnect_clears_session():
    client = TestClient(app)
    client.post("/api/kotak/login", json={"consumer_key":"x","mobile_number":"+919999999999","ucc":"UCC123","totp":"123456"})
    client.post("/api/kotak/validate", json={"mpin":"998877"})
    result = client.post("/api/kotak/disconnect")
    assert result.status_code == 200
    assert client.get("/api/kotak/status").json()["connected"] is False


def test_feed_status_endpoint_is_sanitized_and_paper_only():
    response = TestClient(app).get("/api/kotak/feed/status")
    assert response.status_code == 200
    data = response.json()
    assert data["state"] == "stopped"
    assert data["market_data_only"] is True
    assert data["live_execution_enabled"] is False
    assert "token" not in data



def test_completed_feed_history_endpoints_report_warmup_without_scanning():
    market_candle_store.append(Candle(
        symbol="RELIANCE-EQ",
        timestamp=datetime(2026, 12, 21, 3, 45, tzinfo=timezone.utc),
        open=100, high=101, low=99, close=100.5, volume=1000,
    ))
    client = TestClient(app)
    status = client.get("/api/market-data/history/status")
    assert status.status_code == 200
    assert status.json()["minimum_warmup_candles"] == 201
    assert status.json()["scanner_connected"] is False
    assert status.json()["symbols"] == [{
        "symbol": "RELIANCE-EQ",
        "candles": 1,
        "warm": False,
        "latest_candle_at": "2026-12-21T03:45:00+00:00",
    }]

    history = client.get("/api/market-data/candles", params={"symbol": "RELIANCE-EQ"})
    assert history.status_code == 200
    assert history.json()["count"] == 1
    assert history.json()["candles"][0]["complete"] is True


def test_market_history_endpoint_rejects_invalid_limit():
    response = TestClient(app).get(
        "/api/market-data/candles", params={"symbol": "RELIANCE-EQ", "limit": 2001}
    )
    assert response.status_code == 422
