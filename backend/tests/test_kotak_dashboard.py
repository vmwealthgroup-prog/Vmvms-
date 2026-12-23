from datetime import datetime, timezone

from fastapi.testclient import TestClient
from backend.app import main
from backend.app.main import app, kotak_sessions, market_candle_store
from backend.app.market_data.models import Candle
from backend.app.market_data.instruments import Instrument, InstrumentKind
from backend.app.security.operator_auth import OperatorAuthenticator, hash_operator_password


def operator_client(**kwargs):
    client = TestClient(app, base_url="https://testserver", **kwargs)
    login = client.post(
        "/api/auth/login",
        json={"password": "correct horse battery staple"},
        headers={"Origin": "https://testserver"},
    )
    assert login.status_code == 200
    client.headers.update({
        "Origin": "https://testserver",
        "X-CSRF-Token": login.json()["csrf_token"],
    })
    return client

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
    def quotes(self, **kwargs):
        return [{
            "exchange_token": "1333", "exchange": "nse_cm",
            "display_symbol": "UNTRUSTED", "lstup_time": "1797830100",
            "ltp": "801.60", "last_volume": "1000", "avg_cost": "800.00",
            "per_change": "1.25",
            "depth": {"buy": [{"price": "801.50"}], "sell": [{"price": "801.70"}]},
        }]
    def historical_data(self, **kwargs):
        self.history_args = kwargs
        return {"status": "success", "data": {"candles": [
            ["2026-12-17T00:00:00+0530", 100, 105, 98, 103, 100000, None],
            ["2026-12-18T00:00:00+0530", 103, 108, 101, 106, 120000, None],
        ]}}
    def logout(self):
        self.logged_out = True

def factory(key):
    client = FakeNeo(key)
    app.state.neo_clients.append(client)
    return client

_previous_operator_auth = None
_previous_operator_origins = None


def setup_function():
    global _previous_operator_auth, _previous_operator_origins
    _previous_operator_auth = getattr(app.state, "operator_authenticator", None)
    _previous_operator_origins = getattr(app.state, "operator_allowed_origins", None)
    kotak_sessions.disconnect()
    market_candle_store.clear()
    app.state.neo_clients = []
    app.state.operator_authenticator = OperatorAuthenticator(
        password_hash=hash_operator_password(
            "correct horse battery staple", salt=b"0123456789abcdef"
        ),
        session_secret="k" * 48,
        session_ttl_seconds=300,
    )
    app.state.operator_allowed_origins = set()
    kotak_sessions._factory = factory

def test_kotak_dashboard_is_served():
    response = operator_client().get("/")
    assert response.status_code == 200
    assert "Kotak Neo" in response.text
    assert "localStorage" not in response.text

def test_login_and_mpin_are_two_step_and_secrets_not_returned():
    client = operator_client()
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
    response = operator_client().post("/api/kotak/validate", json={"mpin":"123456"})
    assert response.status_code == 409

def test_invalid_totp_rejected_before_sdk():
    response = operator_client().post("/api/kotak/login", json={
        "consumer_key":"x", "mobile_number":"+919999999999", "ucc":"UCC123", "totp":"123"})
    assert response.status_code == 422

def test_disconnect_clears_session():
    client = operator_client()
    client.post("/api/kotak/login", json={"consumer_key":"x","mobile_number":"+919999999999","ucc":"UCC123","totp":"123456"})
    client.post("/api/kotak/validate", json={"mpin":"998877"})
    result = client.post("/api/kotak/disconnect")
    assert result.status_code == 200
    assert client.get("/api/kotak/status").json()["connected"] is False


def test_feed_status_endpoint_is_sanitized_and_paper_only():
    response = operator_client().get("/api/kotak/feed/status")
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
    client = operator_client()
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
    response = operator_client().get(
        "/api/market-data/candles", params={"symbol": "RELIANCE-EQ", "limit": 2001}
    )
    assert response.status_code == 422



def test_kotak_quotes_endpoint_returns_read_only_normalized_quote(monkeypatch):
    client = operator_client()
    login = client.post("/api/kotak/login", json={
        "consumer_key": "x", "mobile_number": "+919999999999",
        "ucc": "UCC123", "totp": "123456",
    })
    assert login.status_code == 200
    assert client.post("/api/kotak/validate", json={"mpin": "998877"}).status_code == 200
    instrument = Instrument(
        symbol="HDFCBANK-EQ", exchange="NSE", kind=InstrumentKind.EQUITY,
        token="1333", active=True,
    )
    monkeypatch.setattr(main.kotak_catalog, "resolve_keys", lambda keys: [instrument])
    response = client.post("/api/kotak/quotes", json={"keys": ["NSE:1333"]})
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "kotak_quote"
    assert data["count"] == 1
    quote = data["quotes"][0]
    assert quote["symbol"] == "HDFCBANK-EQ"
    assert quote["bid"] == 801.5
    assert quote["ask"] == 801.7
    assert quote["rvol"] is None
    assert quote["average_turnover"] is None
    assert data["quality_ready"] is False
    assert data["scanner_connected"] is False
    assert data["live_execution_enabled"] is False
    assert "trade-token" not in str(data)


def test_kotak_quotes_endpoint_requires_connected_session():
    response = operator_client().post("/api/kotak/quotes", json={"keys": ["NSE:1333"]})
    assert response.status_code == 409


def test_kotak_quotes_endpoint_rejects_remote_request(monkeypatch):
    client = TestClient(app, client=("203.0.113.10", 12345))
    response = client.post("/api/kotak/quotes", json={"keys": ["NSE:1333"]})
    assert response.status_code == 403



def test_kotak_daily_history_endpoint_returns_ohlcv_without_inventing_turnover(monkeypatch):
    client = operator_client()
    assert client.post("/api/kotak/login", json={
        "consumer_key": "x", "mobile_number": "+919999999999",
        "ucc": "UCC123", "totp": "123456",
    }).status_code == 200
    assert client.post("/api/kotak/validate", json={"mpin": "998877"}).status_code == 200
    instrument = Instrument(
        symbol="HDFCBANK-EQ", exchange="NSE", kind=InstrumentKind.EQUITY,
        token="1333", active=True,
    )
    monkeypatch.setattr(main.kotak_catalog, "resolve_keys", lambda keys: [instrument])
    response = client.post("/api/kotak/history/daily", json={
        "key": "NSE:1333", "from_date": "2026-12-17", "to_date": "2026-12-18",
    })
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "kotak_daily_ohlcv"
    assert data["symbol"] == "HDFCBANK-EQ"
    assert data["count"] == 2
    assert data["bars"][1]["volume"] == 120000
    assert data["traded_value"] is None
    assert data["average_turnover"] is None
    assert data["scanner_connected"] is False
    assert data["live_execution_enabled"] is False
    assert app.state.neo_clients[0].history_args["interval"] == "D"
    assert app.state.neo_clients[0].history_args["neosymbol"] == "nse_cm|1333"


def test_kotak_daily_history_endpoint_requires_connection_and_local_client(monkeypatch):
    payload = {"key": "NSE:1333", "from_date": "2026-12-17", "to_date": "2026-12-18"}
    disconnected = operator_client().post("/api/kotak/history/daily", json=payload)
    assert disconnected.status_code == 409
    remote = TestClient(app, client=("203.0.113.10", 12345)).post(
        "/api/kotak/history/daily", json=payload
    )
    assert remote.status_code == 403

def test_app_paper_broker_uses_durable_sqlite_store_and_starts_paused():
    from backend.app.execution.journal import SQLitePaperOrderStore

    assert isinstance(main.paper_broker.order_store, SQLitePaperOrderStore)
    assert main.paper_broker.entries_paused is True
    assert main.settings.trading_mode == "PAPER"
    assert main.settings.live_trading_enabled is False
    assert main.settings.live_order_adapter_enabled is False
    assert main.settings.allow_live is False


def test_status_reports_durable_paper_order_and_fill_counts():
    client = operator_client()
    status = client.get("/api/status")
    assert status.status_code == 200
    storage = status.json()["paper_storage"]
    assert storage["durable"] is True
    assert storage["orders"] == len(main.paper_broker.list_orders())
    assert storage["fills"] == main.paper_order_store.count()
    assert status.json()["live_trading_enabled"] is False
    assert status.json()["paper_entries_paused"] is True


def test_paper_portfolio_endpoint_is_read_only_and_excludes_pending_orders():
    response = operator_client().get("/api/paper/portfolio")
    assert response.status_code == 200
    data = response.json()
    assert data["mode"] == "PAPER"
    assert data["positions"] == []
    assert data["realized_pnl"] == 0
    assert data["unrealized_pnl"] == 0
    assert data["total_pnl"] == 0
    assert data["live_execution_enabled"] is False
    assert "confirmed simulated fills only" in data["message"]



def test_failed_feed_start_cleanup_stops_worker_feed_and_scanner(monkeypatch):
    import asyncio

    calls = []

    class FakeWorker:
        async def stop(self):
            calls.append("worker")

    class FakeFeed:
        async def stop(self):
            calls.append("feed")

    class FakeScanner:
        def stop(self):
            calls.append("scanner")

    monkeypatch.setattr(main, "quality_refresh_worker", FakeWorker())
    monkeypatch.setattr(main, "kotak_sfeed", FakeFeed())
    monkeypatch.setattr(main, "continuous_scanner", FakeScanner())

    asyncio.run(main._cleanup_failed_kotak_feed_start())

    assert calls == ["worker", "feed", "scanner"]
    assert main.continuous_scanner is None


def teardown_function():
    app.state.operator_authenticator = _previous_operator_auth
    app.state.operator_allowed_origins = _previous_operator_origins
