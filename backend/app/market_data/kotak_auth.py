"""In-memory, market-data-only Kotak Neo authentication lifecycle."""
from __future__ import annotations
from typing import Any, Callable

class KotakSessionManager:
    def __init__(self, client_factory: Callable[[str], Any]):
        self._factory = client_factory
        self._pending_client: Any | None = None
        self._client: Any | None = None

    @staticmethod
    def _payload_ok(response: Any, require_trade: bool = False) -> bool:
        if not isinstance(response, dict):
            return False
        data = response.get("data") if isinstance(response.get("data"), dict) else response
        status = str(data.get("status", response.get("stat", response.get("status", "")))).lower()
        token_present = bool(data.get("token"))
        if status and status not in {"success", "ok"}:
            return False
        if not status and not token_present:
            return False
        if require_trade and data.get("kType") not in (None, "Trade"):
            return False
        return token_present or status in {"success", "ok"}

    def start_login(self, *, consumer_key: str, mobile_number: str, ucc: str, totp: str) -> None:
        values = (consumer_key.strip(), mobile_number.strip(), ucc.strip(), totp.strip())
        if not all(values):
            raise ValueError("Complete all Kotak login fields")
        if len(values[3]) != 6 or not values[3].isdigit():
            raise ValueError("TOTP must be exactly 6 digits")
        client = self._factory(values[0])
        response = client.totp_login(mobile_number=values[1], ucc=values[2], totp=values[3])
        if not self._payload_ok(response):
            raise RuntimeError("Kotak rejected the TOTP login. Check the details and current TOTP.")
        self._pending_client = client
        self._client = None

    def validate_mpin(self, mpin: str) -> None:
        if self._pending_client is None:
            raise RuntimeError("Start Kotak TOTP login before MPIN validation")
        if not mpin.strip():
            raise ValueError("MPIN is required")
        response = self._pending_client.totp_validate(mpin=mpin.strip())
        if not self._payload_ok(response, require_trade=True):
            self.disconnect()
            raise RuntimeError("Kotak MPIN validation failed. Start login again.")
        self._client = self._pending_client
        self._pending_client = None

    def disconnect(self) -> None:
        for client in (self._client, self._pending_client):
            if client is not None:
                close = getattr(client, "logout", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass
        self._client = None
        self._pending_client = None

    @property
    def connected(self) -> bool:
        return self._client is not None

    @property
    def login_pending(self) -> bool:
        return self._pending_client is not None

    @property
    def client(self) -> Any:
        return self._client
