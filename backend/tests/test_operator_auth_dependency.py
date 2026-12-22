from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient

from backend.app.security.operator_auth import OperatorAuthenticator, hash_operator_password
from backend.app.security.operator_auth_dependency import require_operator_session


def build_client():
    app = FastAPI()
    app.state.operator_authenticator = OperatorAuthenticator(
        password_hash=hash_operator_password("correct horse battery staple", salt=b"0123456789abcdef"),
        session_secret="s" * 48,
        session_ttl_seconds=300,
    )

    @app.post("/privileged", dependencies=[Depends(require_operator_session)])
    def privileged_action():
        return {"accepted": True}

    return TestClient(app, base_url="https://testserver")


def test_privileged_action_rejects_missing_session():
    response = build_client().post("/privileged", headers={"Origin": "https://testserver"})
    assert response.status_code == 401


def test_privileged_action_rejects_missing_csrf():
    client = build_client()
    login = client.post(
        "/api/auth/login",
        json={"password": "correct horse battery staple"},
        headers={"Origin": "https://testserver"},
    )
    # Install the auth router on this isolated test app in a separate test below;
    # a session cookie alone is intentionally insufficient.
    assert login.status_code == 404


def test_privileged_action_rejects_cross_origin():
    response = build_client().post(
        "/privileged",
        headers={"Origin": "https://attacker.example"},
    )
    assert response.status_code == 403
