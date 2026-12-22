from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend.app.security.operator_auth import OperatorAuthenticator, hash_operator_password
from backend.app.security.operator_auth_api import router as auth_router
from backend.app.security.operator_auth_dependency import require_operator_session


def build_client():
    app = FastAPI()
    app.state.operator_authenticator = OperatorAuthenticator(
        password_hash=hash_operator_password("correct horse battery staple", salt=b"0123456789abcdef"),
        session_secret="s" * 48,
        session_ttl_seconds=300,
    )
    app.include_router(auth_router)

    @app.post("/privileged", dependencies=[Depends(require_operator_session)])
    def privileged_action():
        return {"accepted": True}

    return TestClient(app, base_url="https://testserver")


def login(client):
    response = client.post(
        "/api/auth/login",
        json={"password": "correct horse battery staple"},
        headers={"Origin": "https://testserver"},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def test_privileged_action_rejects_missing_session():
    response = build_client().post("/privileged", headers={"Origin": "https://testserver"})
    assert response.status_code == 401


def test_privileged_action_rejects_missing_csrf():
    client = build_client()
    login(client)
    response = client.post("/privileged", headers={"Origin": "https://testserver"})
    assert response.status_code == 401


def test_privileged_action_accepts_valid_session_and_csrf():
    client = build_client()
    csrf = login(client)
    response = client.post(
        "/privileged",
        headers={"Origin": "https://testserver", "x-csrf-token": csrf},
    )
    assert response.status_code == 200
    assert response.json() == {"accepted": True}


def test_privileged_action_rejects_cross_origin_even_with_session():
    client = build_client()
    csrf = login(client)
    response = client.post(
        "/privileged",
        headers={"Origin": "https://attacker.example", "x-csrf-token": csrf},
    )
    assert response.status_code == 403


def test_privileged_action_rejects_disallowed_host():
    client = build_client()
    csrf = login(client)
    response = client.post(
        "/privileged",
        headers={
            "Origin": "https://attacker.example",
            "Host": "attacker.example",
            "x-csrf-token": csrf,
        },
    )
    assert response.status_code == 403
