# Asistente - backend

FastAPI + SQLite service (Python 3.11+). Commands, layout, conventions and how to extend it are in
the root `../CLAUDE.md`; use the root `Makefile` (`make install`, `make dev`, `make test`, `make lint`).
Specs: `../specs/core-platform/`, `../specs/email-triage/`.

## Run locally without make

```
export ASSISTANT_DB_PATH=./data/assistant.db ASSISTANT_RULES_DIR=./data/rules
export ASSISTANT_TAILSCALE_LOGINS=you@example.com            # required; identity header is checked
export ASSISTANT_PUBLIC_URL=https://pi.tailnet.ts.net:8443   # only needed by `pair`
.venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8001   # .venv/bin on Linux/macOS
.venv/Scripts/python -m app.cli pair --name my-phone                      # pairing code + QR
```

Every request needs the `Tailscale-User-Login` header (set by `tailscale serve` in production) and, except
`/api/health` and pairing, a `Authorization: Bearer <token>` from `POST /api/v1/auth/pair`.
All variables are documented in `app/config.py`.

## Rules, runs and backups

Rules are YAML files in `ASSISTANT_RULES_DIR`; an empty directory is seeded from `../rules.example/` at
startup and changes are picked up live (`ASSISTANT_WEBHOOK_HOSTS` allowlists `webhook` targets).
API (token required): `GET /api/v1/rules`, `PUT /api/v1/rules/{id}` (raw YAML body, `application/yaml`),
`POST /api/v1/rules/{id}/toggle`, `GET /api/v1/runs?rule=&limit=&before=`.

`python -m app.cli backup` writes an `age`-encrypted snapshot to `ASSISTANT_BACKUP_DIR` (a different
filesystem from the DB; recipient in `ASSISTANT_BACKUP_RECIPIENT`); it also runs nightly. Restore with:

```
age -d -i key.txt assistant-....tar.age | tar x
```
