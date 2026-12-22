"""Fail-closed local operator login and session API.

This router authenticates the operator only; it deliberately exposes no order actions.
"""
from __future__ import annotations

import ipaddress
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.app.security.operator_auth import OperatorAuthenticator

COOKIE_NAME = "vm_operator_session"
router = APIRouter(prefix="/api/auth", tags=["operator-auth"])
_attempts: dict[str, deque[float]] = defaultdict(deque)
_BLOCKED_UNTIL: dict[str, float] = {}


class LoginInput(BaseModel):
    password: str = Field(min_length=1, max_length=256)


def _local_only(request: Request) -> str:
    host = request.client.host if request.client else ""
    try:
        if not ipaddress.ip_address(host).is_loopback:
            raise HTTPException(status_code=403, detail="Operator login is local-only.")
    except ValueError:
        if host != "testclient":
            raise HTTPException(status_code=403, detail="Operator login is local-only.")
    return host or "unknown"


def _same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    host = request.headers.get("host", "")
    host_name = urlsplit("//" + host).hostname
    if host_name not in {"localhost", "127.0.0.1", "::1", "testserver"}:
        raise HTTPException(status_code=403, detail="Request host is not allowed.")
    expected = f"{request.url.scheme}://{host}"
    allowed = getattr(request.app.state, "operator_allowed_origins", set())
    if not origin or (origin.rstrip("/") != expected.rstrip("/") and origin.rstrip("/") not in allowed):
        raise HTTPException(status_code=403, detail="Request origin is not allowed.")


def _authenticator(request: Request) -> OperatorAuthenticator:
    auth = getattr(request.app.state, "operator_authenticator", None)
    if auth is None:
        raise HTTPException(status_code=503, detail="Operator authentication is not configured.")
    return auth


def _validate_session(request: Request) -> OperatorAuthenticator:
    auth = _authenticator(request)
    token = request.cookies.get(COOKIE_NAME)
    csrf = request.headers.get("x-csrf-token")
    if not auth.validate_session(token, csrf):
        raise HTTPException(status_code=401, detail="Operator session is missing, expired, or invalid.")
    return auth


@router.post("/login")
def operator_login(payload: LoginInput, request: Request, response: Response):
    client = _local_only(request)
    _same_origin(request)
    now = time.monotonic()
    if _BLOCKED_UNTIL.get(client, 0) > now:
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")
    attempts = _attempts[client]
    while attempts and now - attempts[0] > 300:
        attempts.popleft()
    auth = _authenticator(request)
    try:
        session = auth.create_session(payload.password)
    except PermissionError:
        attempts.append(now)
        if len(attempts) >= 5:
            _BLOCKED_UNTIL[client] = now + 300
        raise HTTPException(status_code=401, detail="Invalid operator credentials.")
    attempts.clear()
    _BLOCKED_UNTIL.pop(client, None)
    response.set_cookie(
        COOKIE_NAME, session.token, max_age=max(0, session.expires_at - int(time.time())),
        httponly=True, secure=True, samesite="strict", path="/",
    )
    return {"authenticated": True, "csrf_token": session.csrf_token, "expires_at": session.expires_at}


@router.get("/me")
def operator_me(request: Request):
    auth = _validate_session(request)
    return {"authenticated": True, "session_valid": True}


@router.post("/logout")
def operator_logout(request: Request, response: Response):
    _same_origin(request)
    _validate_session(request)
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, secure=True, samesite="strict")
    return {"authenticated": False, "logged_out": True}
