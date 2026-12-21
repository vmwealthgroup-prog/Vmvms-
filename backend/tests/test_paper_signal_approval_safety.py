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
