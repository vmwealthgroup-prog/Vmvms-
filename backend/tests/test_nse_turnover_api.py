from datetime import date

from fastapi.testclient import TestClient

from backend.app import main
from backend.app.main import app
from backend.app.market_data.nse_bhavcopy import NSEEquityTurnover


class FakeDownloader:
    def __init__(self):
        self.closed = False
        self.args = None

    def fetch_range(self, from_date, to_date, *, symbol, series):
        self.args = (from_date, to_date, symbol, series)
        return [
            NSEEquityTurnover("ABC", "EQ", date(2026, 12, 17), 100, 10000.0),
            NSEEquityTurnover("ABC", "EQ", date(2026, 12, 18), 200, 30000.0),
        ]

    def close(self):
        self.closed = True


def test_nse_turnover_endpoint_returns_actual_traded_value_and_average(monkeypatch):
    main.nse_turnover_cache.clear()
    fake = FakeDownloader()
    monkeypatch.setattr(main, "NSEBhavcopyDownloader", lambda: fake)
    response = TestClient(app).post("/api/market-data/nse/turnover", json={
        "symbol": "abc", "series": "EQ",
        "from_date": "2026-12-17", "to_date": "2026-12-18",
        "minimum_sessions": 2,
    })
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "nse_cm_udiff_bhavcopy"
    assert data["symbol"] == "ABC"
    assert data["average_turnover"] == 20000.0
    assert data["average_available"] is True
    assert data["cache_hit"] is False
    assert data["rows"][0]["traded_value"] == 10000.0
    assert data["scanner_connected"] is False
    assert data["live_execution_enabled"] is False
    assert fake.closed is True
    assert fake.args == (date(2026, 12, 17), date(2026, 12, 18), "abc", "EQ")


def test_nse_turnover_endpoint_fails_closed_with_insufficient_sessions(monkeypatch):
    main.nse_turnover_cache.clear()
    fake = FakeDownloader()
    monkeypatch.setattr(main, "NSEBhavcopyDownloader", lambda: fake)
    response = TestClient(app).post("/api/market-data/nse/turnover", json={
        "symbol": "ABC", "from_date": "2026-12-17", "to_date": "2026-12-18",
        "minimum_sessions": 10,
    })
    assert response.status_code == 200
    assert response.json()["average_turnover"] is None
    assert response.json()["average_available"] is False
    assert response.json()["scanner_connected"] is False


def test_nse_turnover_endpoint_is_local_only(monkeypatch):
    main.nse_turnover_cache.clear()
    fake = FakeDownloader()
    monkeypatch.setattr(main, "NSEBhavcopyDownloader", lambda: fake)
    response = TestClient(app, client=("203.0.113.10", 12345)).post(
        "/api/market-data/nse/turnover", json={
            "symbol": "ABC", "from_date": "2026-12-17", "to_date": "2026-12-18",
        }
    )
    assert response.status_code == 403
    assert fake.closed is False


def test_nse_turnover_endpoint_rejects_invalid_date_range(monkeypatch):
    main.nse_turnover_cache.clear()
    fake = FakeDownloader()
    monkeypatch.setattr(main, "NSEBhavcopyDownloader", lambda: fake)
    response = TestClient(app).post("/api/market-data/nse/turnover", json={
        "symbol": "ABC", "from_date": "2026-12-18", "to_date": "2026-12-17",
    })
    assert response.status_code == 422
    # Validation happens before downloader construction, so no client needs closing.
    assert fake.closed is False

def test_nse_turnover_endpoint_reuses_cached_exchange_rows(monkeypatch):
    main.nse_turnover_cache.clear()
    fake = FakeDownloader()
    calls = []
    def factory():
        calls.append(True)
        return fake
    monkeypatch.setattr(main, "NSEBhavcopyDownloader", factory)
    payload = {
        "symbol": "ABC", "from_date": "2026-12-17", "to_date": "2026-12-18",
        "minimum_sessions": 2,
    }
    first = TestClient(app).post("/api/market-data/nse/turnover", json=payload)
    second = TestClient(app).post("/api/market-data/nse/turnover", json=payload)
    assert first.status_code == second.status_code == 200
    assert first.json()["cache_hit"] is False
    assert second.json()["cache_hit"] is True
    assert len(calls) == 1
    assert fake.closed is True
