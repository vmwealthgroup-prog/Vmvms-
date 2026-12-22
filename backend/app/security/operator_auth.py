"""Dependency-free operator authentication primitives."""
from __future__ import annotations
import base64, hashlib, hmac, secrets, time
from dataclasses import dataclass

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1

def hash_operator_password(password: str, *, salt: bytes | None = None) -> str:
    if not isinstance(password, str) or len(password) < 12:
        raise ValueError("Operator password must contain at least 12 characters")
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return "scrypt$" + salt.hex() + "$" + digest.hex()

def _enc(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")

def _dec(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))

@dataclass(frozen=True, slots=True)
class OperatorSession:
    token: str
    csrf_token: str
    expires_at: int

class OperatorAuthenticator:
    """Issues short-lived HMAC sessions bound to a double-submit CSRF token."""
    def __init__(self, *, password_hash: str, session_secret: str, session_ttl_seconds: int = 1800):
        if not password_hash or not session_secret or len(session_secret) < 32:
            raise ValueError("Password hash and 32+ character session secret are required")
        if not 60 <= session_ttl_seconds <= 86400:
            raise ValueError("Session TTL must be between 60 and 86400 seconds")
        self._password_hash, self._secret, self._ttl = password_hash, session_secret.encode(), session_ttl_seconds

    def verify_password(self, password: str) -> bool:
        try:
            scheme, salt_hex, expected_hex = self._password_hash.split("$")
            if scheme != "scrypt": return False
            salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(expected_hex)
            if len(salt) != 16 or len(expected) != 32: return False
            actual = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
            return hmac.compare_digest(actual, expected)
        except (AttributeError, TypeError, ValueError):
            return False

    def create_session(self, password: str, *, now: int | None = None) -> OperatorSession:
        if not self.verify_password(password):
            raise PermissionError("Invalid operator credentials")
        expires = int(time.time() if now is None else now) + self._ttl
        csrf = _enc(secrets.token_bytes(24))
        payload = f"v1.{expires}.{csrf}".encode("ascii")
        signature = _enc(hmac.new(self._secret, payload, hashlib.sha256).digest())
        token = _enc(payload + b"." + signature.encode("ascii"))
        return OperatorSession(token, csrf, expires)

    def validate_session(self, token: str | None, csrf_token: str | None, *, now: int | None = None) -> bool:
        if not token or not csrf_token: return False
        try:
            version, expires_text, session_csrf, signature = _dec(token).decode("ascii").split(".")
            if version != "v1" or not expires_text.isdigit(): return False
            current, expires = int(time.time() if now is None else now), int(expires_text)
            if current >= expires or expires - current > self._ttl: return False
            payload = f"{version}.{expires_text}.{session_csrf}".encode("ascii")
            expected = hmac.new(self._secret, payload, hashlib.sha256).digest()
            return hmac.compare_digest(expected, _dec(signature)) and hmac.compare_digest(session_csrf, csrf_token)
        except (UnicodeDecodeError, ValueError, TypeError):
            return False
