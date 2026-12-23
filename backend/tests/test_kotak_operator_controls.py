from fastapi.testclient import TestClient
import pytest

from backend.app.main import app
from backend.app.security.operator_auth import OperatorAuthenticator, hash_operator_password


KOTAK_CONTROL_REQUESTS = [
    ("/api/kotak/login", {
        "consumer_key": "consumer-key",
        "mobile_number": "9999999999",
        "ucc": "TESTUCC",
        "totp": "123456",
    }),
    ("/api/kotak/validate", {"mpin": "1234"}),
    ("/api/kotak/instruments/refresh", None),
    ("/api/kotak/feed/start", {"keys": ["nse_cm|12345"]}),
    ("/api/kotak/feed/stop", None),
    ("/api/kotak/disconnect", None),
]


@pytest.mark.parametrize("path,payload", KOTAK_CONTROL_REQUESTS)
def test_kotak_session_and_feed_controls_require_operator_session(monkeypatch, path, payload):
    previous_auth = getattr(app.state, "operator_authenticator", None)
    previous_origins = getattr(app.state, "operator_allowed_origins", None)
    app.state.operator_authenticator = OperatorAuthenticator(
        password_hash=hash_operator_password(
            "correct horse battery staple", salt=b"0123456789abcdef"
        ),
        session_secret="s" * 48,
        session_ttl_seconds=300,
    )
    app.state.operator_allowed_origins = set()
    try:
        client = TestClient(app, base_url="https://testserver")
        response = client.post(
            path,
            json=payload,
            headers={"Origin": "https://testserver"},
        )
        assert response.status_code == 401
    finally:
        app.state.operator_authenticator = previous_auth
        app.state.operator_allowed_origins = previous_origins
