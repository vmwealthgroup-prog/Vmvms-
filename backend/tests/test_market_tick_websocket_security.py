import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app.main import app


def test_market_tick_websocket_accepts_configured_dashboard_origin():
    client = TestClient(app)
    with client.websocket_connect(
        "/ws/market-ticks",
        headers={"Origin": "http://localhost:3000"},
    ):
        pass


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://attacker.example"},
    ],
)
def test_market_tick_websocket_rejects_missing_or_untrusted_origin(headers):
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/market-ticks", headers=headers):
            pass
    assert exc_info.value.code == 1008


def test_market_tick_websocket_accepts_exact_same_origin():
    client = TestClient(app, base_url="http://testserver")
    with client.websocket_connect(
        "/ws/market-ticks",
        headers={"Origin": "http://testserver"},
    ):
        pass
