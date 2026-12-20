from fastapi.testclient import TestClient
from backend.app.main import app, kotak_sessions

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

def setup_function():
    kotak_sessions.disconnect()
    app.state.neo_clients = []

def factory(key):
    client = FakeNeo(key)
    app.state.neo_clients.append(client)
    return client

def test_kotak_dashboard_is_served():
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert "Kotak Neo" in response.text
    assert "localStorage" not in response.text

def test_login_and_mpin_are_two_step_and_secrets_not_returned(monkeypatch):
    from backend.app import main
    monkeypatch.setattr(main.kotak_sessions, "_factory", factory)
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
    assert status == {"connected": True, "login_pending": False, "mode":"PAPER", "live_execution_enabled":False}
    assert "consumer-secret" not in str(first.json())
    assert "trade-token" not in str(status)
    assert app.state.neo_clients[0].login_args["totp"] == "123456"
    assert app.state.neo_clients[0].mpin == "998877"

def test_mpin_validation_requires_login():
    response = TestClient(app).post("/api/kotak/validate", json={"mpin":"123456"})
    assert response.status_code == 409

def test_invalid_totp_rejected_before_sdk(monkeypatch):
    from backend.app import main
    monkeypatch.setattr(main.kotak_sessions, "_factory", factory)
    response = TestClient(app).post("/api/kotak/login", json={
        "consumer_key":"x", "mobile_number":"+919999999999", "ucc":"UCC123", "totp":"123"})
    assert response.status_code == 422

def test_disconnect_clears_session(monkeypatch):
    from backend.app import main
    monkeypatch.setattr(main, "create_kotak_client", factory)
    client = TestClient(app)
    client.post("/api/kotak/login", json={"consumer_key":"x","mobile_number":"+919999999999","ucc":"UCC123","totp":"123456"})
    client.post("/api/kotak/validate", json={"mpin":"998877"})
    result = client.post("/api/kotak/disconnect")
    assert result.status_code == 200
    assert client.get("/api/kotak/status").json()["connected"] is False
