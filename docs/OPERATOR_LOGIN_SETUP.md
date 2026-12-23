# Local operator login setup

VM-VMS operator login is intentionally local-only. Do not expose this backend or its credentials to the public internet.

## 1. Configure operator credentials automatically (recommended)

From the repository root, with the backend virtual environment active, run:

```bash
python -m backend.scripts.setup_local_operator_auth
```

Choose and confirm a unique password of at least 12 characters. The setup script creates or updates the ignored repository-root `.env` file, generates a random session secret, and preserves unrelated environment settings. If operator credentials already exist, it asks before replacing them.

The script never prints the password, password hash, or session secret. The `.env` file is ignored by Git; never commit or share it.

## 2. Manual configuration (alternative)

Generate a password hash:

```bash
python -m backend.scripts.create_operator_password_hash
```

Add these entries to the repository-root `.env` file:

```dotenv
OPERATOR_PASSWORD_HASH=<generated-scrypt-hash>
OPERATOR_SESSION_SECRET=<random-secret-at-least-32-characters>
OPERATOR_SESSION_TTL_SECONDS=1800
OPERATOR_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
```

Generate a session secret locally with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Do not use the example placeholders literally.

## 3. Restart the backend

Stop Uvicorn with `Ctrl+C`, then from the repository root run:

```bash
source .venv312/Scripts/activate
python -m uvicorn backend.app.main:app --reload
```

Open the dashboard at `http://localhost:3000` or `http://127.0.0.1:3000`. These exact origins are allowlisted by default.

## 4. Security boundaries

- The operator cookie is HttpOnly, Secure, and SameSite=Strict.
- The CSRF token is held in the browser tab's sessionStorage and is sent on non-safe API requests.
- Login and privileged mutations require a loopback client and an allowlisted Host/Origin.
- Missing or invalid auth configuration fails closed.
- This login does not enable paper order submission, paper resume, automatic order execution, or live broker orders. Those remain separately gated.
