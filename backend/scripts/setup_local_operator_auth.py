"""Configure local operator credentials in the ignored repository-root .env file.

Run from the repository root with:
    python -m backend.scripts.setup_local_operator_auth

Secrets are generated locally and are never printed or committed.
"""
from __future__ import annotations

import secrets
from getpass import getpass
from pathlib import Path

from backend.app.security.operator_auth import hash_operator_password

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
MANAGED_KEYS = {
    "OPERATOR_PASSWORD_HASH": "",
    "OPERATOR_SESSION_SECRET": "",
    "OPERATOR_SESSION_TTL_SECONDS": "1800",
    "OPERATOR_ALLOWED_ORIGINS": "http://localhost:3000,http://127.0.0.1:3000",
}


def main() -> None:
    password = getpass("Choose operator password (minimum 12 characters): ")
    confirmation = getpass("Confirm operator password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")
    try:
        password_hash = hash_operator_password(password)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    existing_lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    existing = {}
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key, value = stripped.split("=", 1)
            existing[key.strip()] = value.strip()

    if existing.get("OPERATOR_PASSWORD_HASH") or existing.get("OPERATOR_SESSION_SECRET"):
        answer = input("Operator credentials already exist. Replace them? [y/N] ").strip().lower()
        if answer != "y":
            raise SystemExit("No changes made.")

    values = {
        **MANAGED_KEYS,
        "OPERATOR_PASSWORD_HASH": password_hash,
        "OPERATOR_SESSION_SECRET": secrets.token_urlsafe(48),
    }
    keys = set(values)
    output = [line for line in existing_lines
              if not (line.strip() and not line.lstrip().startswith("#")
                      and "=" in line and line.split("=", 1)[0].strip() in keys)]
    output.extend(f"{key}={value}" for key, value in values.items())
    ENV_PATH.write_text("\\n".join(output) + "\\n", encoding="utf-8")
    try:
        ENV_PATH.chmod(0o600)
    except OSError:
        # Windows does not provide POSIX permission semantics.
        pass
    print(f"Local operator authentication configured in {ENV_PATH}.")
    print("Restart the backend. Keep .env private; do not commit it.")


if __name__ == "__main__":
    main()
