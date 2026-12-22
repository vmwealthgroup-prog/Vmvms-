"""Fail-closed local operator login and protected paper actions."""
from __future__ import annotations

import ipaddress
import time
from collections import defaultdict, deque
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.app.execution.execution_gateway import (
    ExecutionSource, PaperExecutionCommand,
)
from backend.app.execution.protocol import OrderSide
from backend.app.security.operator_auth import OperatorAuthenticator

COOKIE_NAME = "vm_operator_session"
router = APIRouter(tags=["operator"])
_attempts: dict[str, deque[float]] = defaultdict(deque)
_BLOCKED_UNTIL: dict[str, float] = {}


class LoginInput(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class ManualPaperOrderInput(BaseModel):
    intent_id: str = Field(min_length=1, max_length=200)
    symbol: str = Field(min_length=1, max_length=64)
    side: Literal["BUY", "SELL"]
    quantity: int = Field(ge=1, le=100000)
    entry_reference: float = Field(gt=0, allow_inf_nan=False)
    stop_price: float = Field(gt=0, allow_inf_nan=False)
    target_price: float = Field(gt=0, allow_inf_nan=False)
    confirmation: Literal[True]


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
    _local_only(request)
    _same_origin(request)
    auth = _authenticator(request)
    token = request.cookies.get(COOKIE_NAME)
    csrf = request.headers.get("x-csrf-token")
    if not auth.validate_session(token, csrf):
        raise HTTPException(status_code=401, detail="Operator session is missing, expired, or invalid.")
    return auth


@router.post("/api/auth/login")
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


@router.get("/api/auth/me")
def operator_me(request: Request):
    _validate_session(request)
    return {"authenticated": True, "session_valid": True}


@router.post("/api/auth/logout")
def operator_logout(request: Request, response: Response):
    _validate_session(request)
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, secure=True, samesite="strict")
    return {"authenticated": False, "logged_out": True}


@router.post("/api/paper/manual-orders")
def submit_manual_paper_order(payload: ManualPaperOrderInput, request: Request):
    """Authenticated, explicitly confirmed manual intent through the shared risk gateway."""
    _validate_session(request)
    gateway = getattr(request.app.state, "paper_execution_gateway", None)
    if gateway is None:
        raise HTTPException(status_code=503, detail="Paper execution gateway is unavailable; no order was submitted.")
    command = PaperExecutionCommand(
        intent_id=payload.intent_id,
        symbol=payload.symbol.strip().upper(),
        side=OrderSide(payload.side),
        quantity=payload.quantity,
        entry_reference=payload.entry_reference,
        stop_price=payload.stop_price,
        target_price=payload.target_price,
        source=ExecutionSource.MANUAL,
        human_approved=True,
    )
    try:
        plan, order = gateway.execute(command)
    except (RuntimeError, ValueError) as exc:
        # Permission, kill-switch, and risk rejections are explicit; never retry here.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "accepted": True,
        "execution_mode": "PAPER",
        "signal_id": plan.signal_id,
        "order_id": order.order_id,
        "order_status": order.status.value,
        "live_execution_enabled": False,
    }
