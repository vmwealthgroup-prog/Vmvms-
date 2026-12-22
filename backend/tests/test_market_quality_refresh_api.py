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


def test_scanner_readiness_handles_dictionary_fno_universe_rows(monkeypatch):
    class Catalog:
        count = 1

        def fno_stock_universe(self):
            return [{
                "symbol": "RELIANCE",
                "active_option_contracts": 12,
                "cash_instrument_key": None,
            }]

        def fno_cash_instruments(self):
            return []

    class Feed:
        def status(self):
            return {
                "connected": False,
                "stale": True,
                "subscribed_symbols": [],
                "subscribed_instruments": 0,
                "state": "DISCONNECTED",
            }

    monkeypatch.setattr(main, "kotak_catalog", Catalog())
    monkeypatch.setattr(main, "kotak_sfeed", Feed())
    response = TestClient(app).get("/api/scanner/readiness")

    assert response.status_code == 200
    payload = response.json()
    assert payload["universe_count"] == 1
    assert payload["ready_count"] == 0
    assert payload["stocks"][0]["symbol"] == "RELIANCE"
    assert payload["stocks"][0]["status"] == "UNMAPPED_CASH_INSTRUMENT"
    assert payload["scanner_can_run_continuously"] is False
    assert payload["live_execution_enabled"] is False
