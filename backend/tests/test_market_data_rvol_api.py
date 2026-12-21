from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend.app.main import app, market_candle_store
from backend.app.market_data.models import Candle


def setup_function():
    market_candle_store.clear()


def test_rvol_endpoint_reports_session_matched_baseline_without_enabling_scanner():
    for day in range(10):
        market_candle_store.append(Candle(
            symbol="RELIANCE-EQ",
            timestamp=datetime(2026, 12, 1, 3, 45, tzinfo=timezone.utc) + timedelta(days=day),
            open=100, high=101, low=99, close=100.5, volume=1000,
        ))
    market_candle_store.append(Candle(
        symbol="RELIANCE-EQ",
        timestamp=datetime(2026, 12, 11, 3, 45, tzinfo=timezone.utc),
        open=100, high=101, low=99, close=100.5, volume=2500,
    ))
    data = TestClient(app).get(
        "/api/market-data/quality/rvol", params={"symbol": "RELIANCE-EQ"}
    ).json()
    assert data["available"] is True
    assert data["rvol"] == 2.5
    assert data["sessions_used"] == 10
    assert data["average_turnover"] is None
    assert data["quality_ready"] is False
    assert data["scanner_connected"] is False
    assert data["live_execution_enabled"] is False


def test_rvol_endpoint_keeps_insufficient_history_unavailable():
    market_candle_store.append(Candle(
        symbol="RELIANCE-EQ",
        timestamp=datetime(2026, 12, 1, 3, 45, tzinfo=timezone.utc),
        open=100, high=101, low=99, close=100.5, volume=1000,
    ))
    data = TestClient(app).get(
        "/api/market-data/quality/rvol", params={"symbol": "RELIANCE-EQ"}
    ).json()
    assert data["available"] is False
    assert data["rvol"] is None
    assert data["scanner_connected"] is False


def test_rvol_endpoint_rejects_invalid_session_parameters():
    response = TestClient(app).get(
        "/api/market-data/quality/rvol",
        params={"symbol": "RELIANCE-EQ", "lookback_sessions": 5, "minimum_sessions": 6},
    )
    assert response.status_code == 422
