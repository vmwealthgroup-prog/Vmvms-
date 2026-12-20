from datetime import datetime, timezone, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.execution.paper_broker import OrderSide, PaperBroker
from backend.app.indicators.core import atr, ema, session_vwap, time_of_day_rvol
from backend.app.main import app, paper_broker
from backend.app.market_data.models import Candle, validate_candle_batch

client = TestClient(app)


def candle(i: int, *, symbol="NIFTY", close=100.0, volume=100.0, complete=True):
    ts = datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc) + timedelta(minutes=5 * i)
    return Candle(symbol, ts, close, close + 2, close - 2, close, volume, "5m", complete)


def test_settings_reject_live_flags():
    with pytest.raises(ValueError):
        Settings(live_trading_enabled=True)


def test_settings_reject_non_paper_mode():
    with pytest.raises(ValueError):
        Settings(trading_mode="LIVE")


def test_candle_batch_accepts_valid_ordered_candles():
    validate_candle_batch([candle(0), candle(1)])


def test_candle_batch_rejects_incomplete_candle():
    with pytest.raises(ValueError, match="Incomplete"):
        validate_candle_batch([candle(0, complete=False)])


def test_candle_batch_rejects_duplicate_timestamp():
    with pytest.raises(ValueError, match="Duplicate"):
        validate_candle_batch([candle(0), candle(0)])


def test_candle_batch_rejects_out_of_order():
    with pytest.raises(ValueError, match="chronological"):
        validate_candle_batch([candle(1), candle(0)])


def test_candle_batch_rejects_non_finite_prices():
    with pytest.raises(ValueError, match="finite"):
        validate_candle_batch([Candle(
            "NIFTY", datetime.now(timezone.utc), float("nan"), 102, 98, 100, 10
        )])


def test_ema_requires_warmup_and_calculates():
    assert ema([1, 2, 3], 3) == pytest.approx(2)
    with pytest.raises(ValueError):
        ema([1, 2], 3)


def test_atr_uses_true_range():
    candles = [candle(i, close=100 + i) for i in range(16)]
    assert atr(candles, 14) > 0


def test_vwap_uses_session_volume():
    candles = [candle(0, close=100, volume=1), candle(1, close=110, volume=3)]
    expected = ((100 * 1) + (110 * 3)) / 4
    assert session_vwap(candles) == pytest.approx(expected)


def test_rvol_uses_same_time_samples():
    assert time_of_day_rvol(300, [100, 200]) == pytest.approx(2)


def test_paper_broker_accepts_only_paper_mode():
    with pytest.raises(ValueError):
        PaperBroker("LIVE")
    order = PaperBroker().submit("RELIANCE", OrderSide.BUY, 1)
    assert order.status == "PENDING"


def test_paper_broker_pause_blocks_new_orders():
    broker = PaperBroker()
    broker.pause_entries()
    with pytest.raises(ValueError, match="paused"):
        broker.submit("RELIANCE", OrderSide.BUY, 1)
    broker.resume_entries()
    assert broker.submit("RELIANCE", OrderSide.BUY, 1).status == "PENDING"


def test_health_and_status_endpoints():
    assert client.get("/api/health").json()["status"] == "ok"
    status = client.get("/api/status").json()
    assert status["mode"] == "PAPER"
    assert status["live_trading_enabled"] is False
    assert status["live_order_adapter_enabled"] is False
    assert status["paper_entries_paused"] is True
    assert status["manual_order_api_enabled"] is False
    assert status["resume_api_enabled"] is False


def test_manual_order_api_is_blocked():
    response = client.post("/api/paper/orders", json={
        "symbol": "RELIANCE", "side": "BUY", "quantity": 1
    })
    assert response.status_code == 403
    assert "risk-gated" in response.json()["detail"]
    assert client.get("/api/paper/orders").json() == []


def test_resume_api_requires_future_authenticated_approval():
    response = client.post("/api/paper/resume")
    assert response.status_code == 409
    assert paper_broker.entries_paused is True


def test_pause_endpoint_keeps_kill_switch_engaged():
    response = client.post("/api/paper/pause")
    assert response.status_code == 200
    assert response.json()["paused"] is True
    assert client.get("/api/status").json()["paper_entries_paused"] is True
