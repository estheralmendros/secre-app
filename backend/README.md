# Asistente - backend

FastAPI + SQLite service (Python 3.11+). See `../specs/core-platform/` for the PRDs.

## Setup

```
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt -c constraints.txt   # Windows
# .venv/bin/python on Linux/macOS
```

## Tests and lint

```
.venv/Scripts/python -m pytest
.venv/Scripts/python -m ruff check .
.venv/Scripts/python -m ruff format --check .
```

## Run locally

```
export ASSISTANT_DB_PATH=./dev/assistant.db ASSISTANT_RULES_DIR=./dev/rules
export ASSISTANT_TAILSCALE_LOGINS=you@example.com            # required; identity header is checked
export ASSISTANT_PUBLIC_URL=https://pi.tailnet.ts.net:8443   # only needed by `pair`
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
python -m app.cli pair --name my-phone                      # pairing code + QR
```

Every request needs the `Tailscale-User-Login` header (set by `tailscale serve` in production) and, except
`/api/health` and pairing, a `Authorization: Bearer <token>` from `POST /api/v1/auth/pair`.
All variables are documented in `app/config.py`.
