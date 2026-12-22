"""FastAPI dependency for authenticated, CSRF-protected operator actions."""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from backend.app.security.operator_auth_api import COOKIE_NAME


def require_operator_session(request: Request) -> None:
    """Require a valid operator cookie, matching CSRF token, and same-origin request."""
    auth = getattr(request.app.state, "operator_authenticator", None)
    if auth is None:
        raise HTTPException(status_code=503, detail="Operator authentication is not configured.")

    client_host = request.client.host if request.client else ""
    try:
        client_is_local = ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        client_is_local = client_host == "testclient"
    if not client_is_local:
        raise HTTPException(status_code=403, detail="Operator actions are local-only.")

    host = request.headers.get("host", "")
    host_name = urlsplit("//" + host).hostname
    if host_name not in {"localhost", "127.0.0.1", "::1", "testserver"}:
        raise HTTPException(status_code=403, detail="Request host is not allowed.")

    origin = request.headers.get("origin")
    expected_origin = f"{request.url.scheme}://{host}"
    allowed = getattr(request.app.state, "operator_allowed_origins", set())
    if not origin or (origin.rstrip("/") != expected_origin.rstrip("/") and origin.rstrip("/") not in allowed):
        raise HTTPException(status_code=403, detail="Request origin is not allowed.")

    token = request.cookies.get(COOKIE_NAME)
    csrf_token = request.headers.get("x-csrf-token")
    if not auth.validate_session(token, csrf_token):
        raise HTTPException(status_code=401, detail="Operator session is missing, expired, or invalid.")
