from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.security.operator_auth import OperatorAuthenticator, hash_operator_password
from backend.app.security import operator_auth_api


def make_client(auth=None):
    app = FastAPI()
    app.include_router(operator_auth_api.router)
    app.state.operator_authenticator = auth
    return TestClient(app, base_url="https://testserver")


def headers():
    return {"Origin": "https://testserver"}


def test_login_is_locked_when_auth_is_not_configured():
    client = make_client()
    response = client.post("/api/auth/login", json={"password": "long-enough-password"}, headers=headers())
    assert response.status_code == 503


def test_login_sets_secure_http_only_session_cookie():
    auth = OperatorAuthenticator(
        password_hash=hash_operator_password("correct horse battery staple", salt=b"0123456789abcdef"),
        session_secret="x" * 48,
        session_ttl_seconds=300,
    )
    client = make_client(auth)
    response = client.post("/api/auth/login", json={"password": "correct horse battery staple"}, headers=headers())
    assert response.status_code == 200
    assert response.json()["authenticated"] is True
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "secure" in cookie
    assert "samesite=strict" in cookie


def test_session_requires_csrf_token_and_logout_clears_cookie():
    auth = OperatorAuthenticator(
        password_hash=hash_operator_password("correct horse battery staple", salt=b"0123456789abcdef"),
        session_secret="y" * 48,
        session_ttl_seconds=300,
    )
    client = make_client(auth)
    login = client.post("/api/auth/login", json={"password": "correct horse battery staple"}, headers=headers())
    csrf = login.json()["csrf_token"]
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"x-csrf-token": csrf}).status_code == 200
    logout = client.post("/api/auth/logout", headers={**headers(), "x-csrf-token": csrf})
    assert logout.status_code == 200
    assert client.get("/api/auth/me", headers={"x-csrf-token": csrf}).status_code == 401


def test_login_rejects_cross_origin_requests():
    auth = OperatorAuthenticator(
        password_hash=hash_operator_password("correct horse battery staple", salt=b"0123456789abcdef"),
        session_secret="z" * 48,
        session_ttl_seconds=300,
    )
    client = make_client(auth)
    response = client.post(
        "/api/auth/login",
        json={"password": "correct horse battery staple"},
        headers={"Origin": "https://attacker.example"},
    )
    assert response.status_code == 403


def test_login_rejects_dns_rebinding_host_even_when_origin_matches():
    auth = OperatorAuthenticator(
        password_hash=hash_operator_password("correct horse battery staple", salt=b"0123456789abcdef"),
        session_secret="w" * 48,
        session_ttl_seconds=300,
    )
    client = make_client(auth)
    response = client.post(
        "/api/auth/login",
        json={"password": "correct horse battery staple"},
        headers={"Origin": "https://attacker.example", "Host": "attacker.example"},
    )
    assert response.status_code == 403
