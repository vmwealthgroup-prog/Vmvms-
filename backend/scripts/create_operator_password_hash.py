"""Generate an operator password hash without echoing the password."""
from getpass import getpass

from backend.app.security.operator_auth import hash_operator_password


def main() -> None:
    password = getpass("New operator password (minimum 12 characters): ")
    confirmation = getpass("Confirm operator password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")
    try:
        print("\nCopy this hash into the backend .env as OPERATOR_PASSWORD_HASH:")
        print(hash_operator_password(password))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
