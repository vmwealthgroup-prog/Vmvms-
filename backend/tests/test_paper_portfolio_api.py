from fastapi.testclient import TestClient

from backend.app.main import app


def test_portfolio_endpoint_reports_reconciliation_health():
    client = TestClient(app)
    response = client.get("/api/paper/portfolio")
    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "PAPER"
    assert payload["reconciliation"]["healthy"] is True
    assert payload["reconciliation"]["issues"] == []
    assert payload["live_execution_enabled"] is False
