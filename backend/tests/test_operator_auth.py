import pytest

from backend.app.security.operator_auth import OperatorAuthenticator, hash_operator_password


def make_auth():
    encoded = hash_operator_password("correct horse battery staple", salt=b"0123456789abcdef")
    return OperatorAuthenticator(password_hash=encoded, session_secret="s" * 48, session_ttl_seconds=300)


def test_password_hash_is_scrypt_and_verifies():
    auth = make_auth()
    assert auth.verify_password("correct horse battery staple")
    assert not auth.verify_password("incorrect password")


def test_password_hash_rejects_short_password():
    with pytest.raises(ValueError, match="12 characters"):
        hash_operator_password("short")


def test_session_requires_valid_csrf_and_expires():
    auth = make_auth()
    session = auth.create_session("correct horse battery staple", now=1000)
    assert auth.validate_session(session.token, session.csrf_token, now=1001)
    assert not auth.validate_session(session.token, "wrong-csrf", now=1001)
    assert not auth.validate_session(session.token, session.csrf_token, now=1300)


def test_session_rejects_tampering_and_missing_values():
    auth = make_auth()
    session = auth.create_session("correct horse battery staple", now=1000)
    assert not auth.validate_session(session.token + "x", session.csrf_token, now=1001)
    assert not auth.validate_session(None, session.csrf_token, now=1001)
    assert not auth.validate_session(session.token, None, now=1001)


def test_invalid_credentials_do_not_issue_session():
    auth = make_auth()
    with pytest.raises(PermissionError, match="Invalid operator credentials"):
        auth.create_session("wrong password", now=1000)


def test_authenticator_requires_strong_session_secret():
    encoded = hash_operator_password("correct horse battery staple", salt=b"0123456789abcdef")
    with pytest.raises(ValueError, match=r"32\\+ character"):
        OperatorAuthenticator(password_hash=encoded, session_secret="weak")
