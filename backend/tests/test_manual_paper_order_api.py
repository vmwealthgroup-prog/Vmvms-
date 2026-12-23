import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.execution.execution_gateway import ExecutionSource
from backend.app.execution.protocol import OrderSide
from backend.app.security.operator_auth import (
    OperatorAuthenticator,
    hash_operator_password,
)
from backend.app.security.operator_auth_api import ManualPaperOrderInput, router


PASSWORD = "correct horse battery staple"
ORIGIN = "https://testserver"
ORDER_PAYLOAD = {
    "intent_id": "manual-test-001",
    "symbol": "RELIANCE",
    "side": "BUY",
    "quantity": 1,
    "entry_reference": 1000.0,
    "stop_price": 990.0,
    "target_price": 1020.0,
    "confirmation": True,
}


class RecordingGateway:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.commands = []

    def execute(self, command):
        self.commands.append(command)
        if self.error:
            raise self.error
        return self.result


def make_client(gateway_marker=...):
    app = FastAPI()
    app.include_router(router)
    app.state.operator_authenticator = OperatorAuthenticator(
        password_hash=hash_operator_password(
            PASSWORD, salt=b"0123456789abcdef"
        ),
        session_secret="s" * 48,
        session_ttl_seconds=300,
    )
    app.state.operator_allowed_origins = set()
    if gateway_marker is not ...:
        app.state.paper_execution_gateway = gateway_marker
    return TestClient(app, base_url=ORIGIN)


def login(client):
    response = client.post(
        "/api/auth/login",
        json={"password": PASSWORD},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def post_manual_order(client, csrf=None, payload=None):
    headers = {"Origin": ORIGIN}
    if csrf is not None:
        headers["X-CSRF-Token"] = csrf
    request_payload = payload or ORDER_PAYLOAD
    headers["Content-Type"] = "application/json"
    return client.post(
        "/api/paper/manual-orders",
        content=json.dumps(request_payload, allow_nan=True),
        headers=headers,
    )


def test_manual_order_requires_authenticated_operator_session():
    client = make_client(RecordingGateway())
    response = post_manual_order(client, csrf="not-a-session-token")
    assert response.status_code == 401


def test_manual_order_rejects_invalid_csrf_token():
    client = make_client(RecordingGateway())
    login(client)
    response = post_manual_order(client, csrf="wrong-csrf-token")
    assert response.status_code == 401


def test_manual_order_rejects_cross_origin_request():
    client = make_client(RecordingGateway())
    csrf = login(client)
    response = client.post(
        "/api/paper/manual-orders",
        json=ORDER_PAYLOAD,
        headers={"Origin": "https://attacker.example", "X-CSRF-Token": csrf},
    )
    assert response.status_code == 403


def test_manual_order_returns_unavailable_when_gateway_is_not_composed():
    client = make_client()
    csrf = login(client)
    response = post_manual_order(client, csrf=csrf)
    assert response.status_code == 503


def test_manual_order_permission_off_is_rejected_without_order():
    gateway = RecordingGateway(error=RuntimeError("Manual paper order entry is disabled"))
    client = make_client(gateway)
    csrf = login(client)
    response = post_manual_order(client, csrf=csrf)
    assert response.status_code == 409
    assert gateway.commands
    assert gateway.commands[0].source is ExecutionSource.MANUAL
    assert gateway.commands[0].human_approved is True


def test_manual_order_validation_requires_explicit_confirmation():
    gateway = RecordingGateway()
    client = make_client(gateway)
    csrf = login(client)
    payload = {**ORDER_PAYLOAD, "confirmation": False}
    response = post_manual_order(client, csrf=csrf, payload=payload)
    assert response.status_code == 422
    assert gateway.commands == []


def test_manual_order_success_uses_shared_gateway_and_returns_paper_only_result():
    plan = SimpleNamespace(signal_id="manual:manual-test-001")
    order = SimpleNamespace(
        order_id="paper-order-001",
        status=SimpleNamespace(value="PENDING"),
    )
    gateway = RecordingGateway(result=(plan, order))
    client = make_client(gateway)
    csrf = login(client)

    response = post_manual_order(client, csrf=csrf)

    assert response.status_code == 200
    assert response.json() == {
        "accepted": True,
        "execution_mode": "PAPER",
        "signal_id": "manual:manual-test-001",
        "order_id": "paper-order-001",
        "order_status": "PENDING",
        "live_execution_enabled": False,
    }
    assert len(gateway.commands) == 1
    command = gateway.commands[0]
    assert command.source is ExecutionSource.MANUAL
    assert command.side is OrderSide.BUY
    assert command.symbol == "RELIANCE"
    assert command.quantity == 1
    assert command.human_approved is True


@pytest.mark.parametrize(
    "field,value",
    [
        ("quantity", 0),
        ("symbol", ""),
    ],
)
def test_manual_order_rejects_invalid_payload_before_gateway(field, value):
    gateway = RecordingGateway()
    client = make_client(gateway)
    csrf = login(client)
    payload = {**ORDER_PAYLOAD, field: value}
    response = post_manual_order(client, csrf=csrf, payload=payload)
    assert response.status_code == 422
    assert gateway.commands == []


def test_manual_order_model_rejects_non_finite_prices():
    with pytest.raises(ValidationError):
        ManualPaperOrderInput.model_validate(
            {**ORDER_PAYLOAD, "entry_reference": float("inf")}
        )
