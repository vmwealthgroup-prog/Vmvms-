from fastapi.testclient import TestClient

from backend.app import main
from backend.app.main import app


def test_quality_refresh_requires_connected_kotak_session(monkeypatch):
    class Disconnected:
        connected = False
        client = None

    monkeypatch.setattr(main, "kotak_sessions", Disconnected())
    response = TestClient(app).post("/api/market-data/quality/refresh", json={
        "key": "NSE:RELIANCE",
        "turnover_from_date": "2026-11-01",
        "turnover_to_date": "2026-12-01",
    })
    assert response.status_code == 409
    assert "Connect Kotak Neo" in response.json()["detail"]


def test_quality_refresh_rejects_turnover_ranges_over_31_calendar_days(monkeypatch):
    class Connected:
        connected = True
        client = object()

    monkeypatch.setattr(main, "kotak_sessions", Connected())
    response = TestClient(app).post("/api/market-data/quality/refresh", json={
        "key": "NSE:RELIANCE",
        "turnover_from_date": "2026-01-01",
        "turnover_to_date": "2026-02-02",
    })
    assert response.status_code == 422
    assert "31 calendar days" in response.json()["detail"]


def test_quality_refresh_is_local_only(monkeypatch):
    class Connected:
        connected = True
        client = object()

    monkeypatch.setattr(main, "kotak_sessions", Connected())
    response = TestClient(app, client=("203.0.113.10", 12345)).post(
        "/api/market-data/quality/refresh", json={
            "key": "NSE:RELIANCE",
            "turnover_from_date": "2026-11-01",
            "turnover_to_date": "2026-12-01",
        }
    )
    assert response.status_code == 403
