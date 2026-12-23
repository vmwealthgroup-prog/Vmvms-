from backend.app.execution.live_readiness import evaluate_live_readiness


def test_live_readiness_fails_closed_with_current_vm_vms_state():
    result = evaluate_live_readiness(
        live_mode_supported=False,
        adapter_available=False,
        kotak_market_data_session_connected=False,
        market_feed_connected=False,
        market_feed_stale=True,
        live_broker_reconciliation_healthy=False,
        kill_switch_active=True,
    )
    assert result["ready"] is False
    assert result["live_orders_enabled"] is False
    assert len(result["blockers"]) == 7


def test_live_readiness_lists_only_failed_checks():
    result = evaluate_live_readiness(
        live_mode_supported=True,
        adapter_available=True,
        kotak_market_data_session_connected=True,
        market_feed_connected=True,
        market_feed_stale=False,
        live_broker_reconciliation_healthy=False,
        kill_switch_active=False,
    )
    assert result["ready"] is False
    assert [item["code"] for item in result["blockers"]] == [
        "live_broker_reconciliation_healthy"
    ]
    assert result["live_orders_enabled"] is False


def test_all_readiness_checks_pass_without_granting_order_permission():
    result = evaluate_live_readiness(
        live_mode_supported=True,
        adapter_available=True,
        kotak_market_data_session_connected=True,
        market_feed_connected=True,
        market_feed_stale=False,
        live_broker_reconciliation_healthy=True,
        kill_switch_active=False,
    )
    assert result["ready"] is True
    # This is a diagnostic only. It can never enable the broker.
    assert result["live_orders_enabled"] is False


def test_live_readiness_endpoint_is_authenticated_and_read_only(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app.main import app
    from backend.app.security.operator_auth import OperatorAuthenticator, hash_operator_password

    previous_auth = getattr(app.state, "operator_authenticator", None)
    previous_origins = getattr(app.state, "operator_allowed_origins", None)
    app.state.operator_authenticator = OperatorAuthenticator(
        password_hash=hash_operator_password(
            "correct horse battery staple", salt=b"0123456789abcdef"
        ),
        session_secret="r" * 48,
        session_ttl_seconds=300,
    )
    app.state.operator_allowed_origins = set()
    try:
        client = TestClient(app, base_url="https://testserver")
        assert client.get("/api/live/readiness", headers={"Origin": "https://testserver"}).status_code == 401
        login = client.post(
            "/api/auth/login",
            json={"password": "correct horse battery staple"},
            headers={"Origin": "https://testserver"},
        )
        assert login.status_code == 200
        response = client.get(
            "/api/live/readiness",
            headers={
                "Origin": "https://testserver",
                "X-CSRF-Token": login.json()["csrf_token"],
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["ready"] is False
        assert data["live_orders_enabled"] is False
        assert data["checks"]["live_order_adapter_available"] is False
    finally:
        app.state.operator_authenticator = previous_auth
        app.state.operator_allowed_origins = previous_origins


def test_live_master_switch_is_authenticated_and_on_stays_locked():
    from fastapi.testclient import TestClient

    from backend.app.main import app
    from backend.app.security.operator_auth import OperatorAuthenticator, hash_operator_password

    previous_auth = getattr(app.state, "operator_authenticator", None)
    previous_origins = getattr(app.state, "operator_allowed_origins", None)
    previous_switch = getattr(app.state, "live_master_switch", False)
    app.state.operator_authenticator = OperatorAuthenticator(
        password_hash=hash_operator_password(
            "correct horse battery staple", salt=b"0123456789abcdef"
        ),
        session_secret="s" * 48,
        session_ttl_seconds=300,
    )
    app.state.operator_allowed_origins = set()
    app.state.live_master_switch = False
    try:
        client = TestClient(app, base_url="https://testserver")
        # A local operator can always force the master switch OFF, even after session expiry.
        off_without_login = client.post(
            "/api/live/switch", json={"enabled": False},
            headers={"Origin": "https://testserver"},
        )
        assert off_without_login.status_code == 200
        assert off_without_login.json()["enabled"] is False
        status_without_login = client.get(
            "/api/live/switch", headers={"Origin": "https://testserver"}
        )
        assert status_without_login.status_code == 200
        assert status_without_login.json()["enabled"] is False
        assert status_without_login.json()["live_orders_enabled"] is False
        login = client.post(
            "/api/auth/login",
            json={"password": "correct horse battery staple"},
            headers={"Origin": "https://testserver"},
        )
        assert login.status_code == 200
        headers = {
            "Origin": "https://testserver",
            "X-CSRF-Token": login.json()["csrf_token"],
        }

        off = client.post("/api/live/switch", json={"enabled": False}, headers=headers)
        assert off.status_code == 200
        assert off.json()["enabled"] is False
        assert off.json()["live_orders_enabled"] is False

        on = client.post("/api/live/switch", json={"enabled": True}, headers=headers)
        assert on.status_code == 409
        assert on.json()["detail"]["enabled"] is False
        assert on.json()["detail"]["live_orders_enabled"] is False
        assert app.state.live_master_switch is False
    finally:
        app.state.operator_authenticator = previous_auth
        app.state.operator_allowed_origins = previous_origins
        app.state.live_master_switch = previous_switch
