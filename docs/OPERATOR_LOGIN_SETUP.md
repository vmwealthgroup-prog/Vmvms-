# Local operator login setup

VM-VMS operator login is intentionally local-only. Do not expose this backend or its credentials to the public internet.

## 1. Generate a password hash

From the repository root, with the backend virtual environment active:

```bash
python -m backend.scripts.create_operator_password_hash
```

Choose a unique password of at least 12 characters. The script prompts without echoing the password and prints only the scrypt hash.

## 2. Configure the backend environment

Add these entries to the backend process's `.env` file. Keep this file out of Git:

```dotenv
OPERATOR_PASSWORD_HASH=<paste-the-generated-scrypt-hash>
OPERATOR_SESSION_SECRET=<a-random-secret-at-least-32-characters>
OPERATOR_SESSION_TTL_SECONDS=1800
OPERATOR_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
```

Generate the session secret locally with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Do not use the example placeholders literally. Restart the backend after changing the environment.

## 3. Start the local dashboard

The dashboard defaults to the backend at `http://127.0.0.1:8000`. If your backend uses a different local URL, set `NEXT_PUBLIC_API_BASE_URL` before starting/building the Next.js frontend, for example:

```bash
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000 npm run dev
```

Open the dashboard at `http://localhost:3000` or `http://127.0.0.1:3000`. These exact origins are allowlisted by default. Add any alternative origin explicitly to `OPERATOR_ALLOWED_ORIGINS`; do not use a wildcard.

## 4. Security boundaries

- The operator cookie is HttpOnly, Secure, and SameSite=Strict.
- The CSRF token is held in the browser tab's sessionStorage and is sent on non-safe API requests.
- Login and privileged mutations require a loopback client and an allowlisted Host/Origin.
- Missing or invalid auth configuration fails closed.
- This login does not enable paper order submission, paper resume, automatic order execution, or live broker orders. Those remain separately gated.
