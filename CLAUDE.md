# CLAUDE.md

Personal assistant service ("Asistente", Spanish UI/messages): a FastAPI + SQLite event bus, YAML rules engine,
scheduler, ntfy/WebSocket notifications, pairing and encrypted backups. Runs on the same
Raspberry Pi as the finance app (`D:\proyectos\bank`) behind `tailscale serve` (:8443 API, :8444 ntfy), as a
fully separate app (own user, dirs, DB, unit). Features plug in through the rules registry.

**This is a local-only personal repo:** no git remotes (`git remote -v` is empty). Never push, never create
PRs. Specs live in `specs/core-platform/`, `specs/email-triage/` and `specs/calendar/` (prd..prd4 + implementation-notes; git-ignored):

- `prd.md` - shared context, conventions, config, DB, bus, auth, notifier, API, CLI.
- `prd2.md` - rules grammar, registry, engine, loader, runner, built-in actions, scheduler, backup.
- `prd3.md` - deployment, tooling, this file, the validation checklist ("Done when" mapping).
- `implementation-notes.md` - what was built and every deviation from the PRDs.

**Version**: `version.txt` is the single source; `backend/app/__init__.py` reads it into `__version__`
(`GET /api/health`; `remote_deploy.sh` installs it next to `backend/`). A bump edits `version.txt` and adds a
`CHANGELOG.md` entry (`## X.Y.Z`); `backend/tests/test_version.py` enforces it.

## Commands (repo root; GNU make + Git Bash on Windows, venv at `backend/.venv` with `Scripts/` or `bin/`)

| Command | What it does |
|---|---|
| `make install` | venv with the first Python >= 3.11 (override `PYTHON=`), `pip install -c backend/constraints.txt -r requirements.txt -r requirements-dev.txt` |
| `make dev` | uvicorn `--reload` on 127.0.0.1:8001; DB and rules in `backend/data/`, `ASSISTANT_TAILSCALE_LOGINS=dev@example.com`, `ASSISTANT_PUBLIC_URL=https://localhost:8443` |
| `make test` | `test-backend` + `test-deploy` |
| `make test-backend` | `pytest backend/tests` |
| `make test-deploy` | `bash -n` on every `deploy/**/*.sh`, shellcheck if installed, every `deploy/tests/test_*.sh` |
| `make lint` / `make format` | `ruff check` + `ruff format --check` / `ruff format` + `ruff check --fix` |
| `make deploy` | `test` + `lint`, then `deploy/deploy.sh` (rsync to the Pi's staging dir, then `remote_deploy.sh`: stop, install, pip, snapshot, migrate, start, health poll) |
| `.\deploy\deploy.ps1 -PiHost <pi> [-SkipChecks]` | Windows PowerShell twin of `make deploy` (ASCII only, PS 5.1); `deploy/tests/test_deploy_clients.sh` keeps both in step |
| `make test-pi-compat` | optional (needs docker): backend tests on Python 3.11 + SQLite 3.40 (`python:3.11-slim-bookworm`); not part of `make test` |

Single test: `cd backend && .venv/Scripts/python -m pytest tests/test_auth.py -k lockout` (`bin/` on Linux).
CLI (dev): `cd backend && .venv/Scripts/python -m app.cli pair --name my-phone | devices | revoke <id|name> | migrate | backup | lists [name] | snapshot [--if-exists] <path> | calendar-auth --client-secret <json>` (runs on the PC; needs no `ASSISTANT_*` variable)
(needs `ASSISTANT_DB_PATH`, `ASSISTANT_RULES_DIR`, `ASSISTANT_TAILSCALE_LOGINS`; `pair` also `ASSISTANT_PUBLIC_URL`). On the Pi: `sudo assistant-cli <same>`.
Every request needs the `Tailscale-User-Login` header (set by `tailscale serve`) and, except `/api/health` and
pairing, `Authorization: Bearer <token>` from `POST /api/v1/auth/pair`. All env vars (incl. `ASSISTANT_EMAIL_ACCOUNTS`, `ASSISTANT_CALENDAR_CONFIG`): `backend/app/config.py`,
`deploy/assistant.env.example`.

## Layout

```
version.txt  CHANGELOG.md  Makefile  .gitattributes (LF everywhere)  rules.example/ (example + 6 email + 2 calendar dry_run rules, seeded into an empty rules dir)
backend/app/
  main.py        create_app(settings, clock); lazy module attr `app` for uvicorn; lifespan wires bus, rules, scheduler
  config.py      Settings.from_env (ASSISTANT_*); relative paths anchored to backend/
  timeutil.py    iso_utc, parse_iso, MADRID, utcnow
  db.py          connect (WAL), ConnectionPool, transaction (BEGIN IMMEDIATE), migrate, SchemaTooNewError
  migrations/    0001_schema.sql .. 0003_calendar.sql (numbered, applied once each)
  bus.py         Event, EventBus (single consumer)
  auth.py        tokens, pairing codes, lockout, rate limiter, revoke_device; never imports app.api
  notifier.py    NtfyClient + WsHub (shared by the notify action and system alerts)
  scheduler.py   AssistantScheduler: rule:<id> schedule jobs, register_job for built-ins, startup catch-up
  backup.py      snapshot, run_backup (age-encrypted), rotate; builtin_jobs.py = backup/prune jobs
  cli.py         python -m app.cli
  rules/         model (grammar), registry, conditions, templates, engine (pure); loader, runner, wiring (I/O); actions/ notify, webhook, rule_toggle
  api/           errors, deps, guard (pure ASGI), schemas, health, auth, devices, events, lists, rules, runs, ws, email, calendar
  mail/          accounts, imap (aioimaplib seam), imap_utf7, parse, classifier, connector, mailbox, service, store, digest, plugin (email triage)
  agenda/        config, google, oauth, model, store, service, slots, related, starting, summary, plugin (read-only Google Calendar sync into `events`, free slots, `calendar.event_starting`, `calendar.summary`)
backend/tests/   pytest; conftest.py has FakeClock, settings, app, client, paired_client
deploy/          assistant.service, hardening/, assistant.env.example, email-accounts.yml.example, calendar.yml.example, assistant-cli.sh, ntfy/server.yml, setup_assistant.sh,
                 deploy.sh / deploy.ps1 / remote_deploy.sh, check_assistant_exposure.sh, INSTALL.md, tests/test_*.sh (fake commands on PATH)
```

## Conventions

- Human-facing text (API `message`, CLI output, built-in notifications) is **Spanish**. Code, logs, error
  `code`s, comments and docs are **English**.
- Errors use the envelope `{"error": {"code", "message", "details"}}` via `app.api.errors.ApiError`;
  validation is `422 VALIDATION_ERROR` with `details.fields`; uncaught is `500 INTERNAL_ERROR`.
- DB and JSON timestamps are UTC `2026-12-09T07:42:10Z` (`timeutil.iso_utc`). Schedules and time/day
  conditions use **Europe/Madrid** (`timeutil.MADRID`).
- Time comes from the injected clock (`create_app(settings, clock)`, `app.state.clock`, `deps.get_now`); never
  `datetime.now()` in request, engine or scheduler code.
- Endpoints are sync `def` with one **pooled** connection per request (`get_conn` after the async `db_slot`
  limiter). **Every write goes through `with db.transaction(conn):`**; state checks happen inside it.
- Domain logic is pure: all of `app/rules/` except `loader.py`, `runner.py` and `wiring.py` does no I/O and
  takes `now` as a parameter. Never hold a cursor past the request.
- The `events` table belongs to the calendar feature (`app/agenda/`): other features may read it, never create or write it. Single user, many devices.
- Must run on **Python 3.11 and SQLite 3.40** (Pi OS Bookworm): no 3.12+ syntax, no `UPDATE ... AS alias`.
  Ruff: line length 110, `py311`. Runtime deps are exactly the 11 packages of `requirements.txt`
  (pinned in `constraints.txt`, which also pins their closure plus `ruamel.yaml.clib` for Python < 3.13; `requirements.txt`
  adds a win32-only `tzdata`; regenerate when requirements change). One uvicorn worker, `MemoryMax=150M`.
- Line endings: LF everywhere (`.gitattributes`); the Pi runs `deploy/`.

## Extending (for later features)

- **Trigger / condition / action / context / job**: write a module with `register(registry)` calling
  `registry.register_trigger|register_condition|register_condition_key|register_context|register_action|register_job`
  (see `rules/actions/notify.py`) and call it from `default_registry()` in `rules/registry.py` at the marked
  spot. Names match `^[a-z][a-z0-9_]*$` (triggers/actions may be dotted, e.g. `email.received`). Add pure
  unit tests next to `test_rules_registry.py`. Events from a feature enter via `EventBus.publish`.
  Triggers may take parameters (`calendar.event_starting` with `minutes_before`: validated by the trigger's
  `validate`, filtered by its `match`); jobs reach feature services through `JobContext.services`.
- Actions reach feature services via `ctx.services[<name>]` and the DB via `ctx.pool` + `ctx.db_slot`; feature
  services are registered in `app.state.services`.
- **Migration**: add `backend/app/migrations/000N_name.sql` (next number, never edit an applied one); it is
  applied once on startup and by `assistant-cli migrate`. Never create a table named `events`.

## Rule grammar (summary; full spec in `specs/core-platform/prd2.md` sections 1-2)

One file `<rules_dir>/<id>.yml` per rule: `id` (= file stem), `description`, `enabled`, `dry_run`, `priority`
(-1000..1000), `stop`, `when` (trigger: an event type, or `schedule: {cron, timezone}`), optional `if` tree
(`all` / `any` / `not` with `in_list`, `matches`, time/day keys), `then` (non-empty list of single-key actions:
`notify`, `webhook`, `rule.enable`, `rule.disable`, plus registered ones). Strings are sandboxed Jinja templates. Unknown keys
make a rule invalid; the loader keeps the last valid version and reloads live. Example: `rules.example/`.

## Hard rules (never violate)

- The finance app lives on the same Pi: never touch ufw, unattended-upgrades, journald, sshd, Wi-Fi power
  save, `bank-netwatch`, the hardware watchdog, or anything under `/opt/bank`, `/etc/bank`, `/var/lib/bank`.
  No new firewall rules. Never run Docker on the Pi.
- Never bind `0.0.0.0`/`[::]` (127.0.0.1 only). Never use Funnel, `tailscale serve reset` or `--https=443`.
- Never delete mail, never EXPUNGE, never set `\Seen`, never move or label into Trash/Spam/Junk; email secrets
  only in `/etc/assistant/email-accounts.yml`.
- The calendar is read-only (scope `calendar.readonly`): never create, edit or delete events; calendar secrets only in `/etc/assistant/calendar.yml`.
- Never edit or read `D:\proyectos\bank` from here except as a read-only reference.

## Restore a backup

Decrypt on the PC (`age -d -i assistant-backup.key assistant-<ts>.tar.age | tar x`: `assistant.db` + `rules/`), stop the
service on the Pi, copy both over `/var/lib/assistant/` (owner `assistant`, db mode 600), delete `assistant.db-wal`/`-shm`,
`sudo assistant-cli migrate`, start, check `/api/health`. Full steps: `deploy/INSTALL.md`. The email and calendar secret
files are not in the backup.

## Testing approach

Strict TDD: failing test first. Backend tests use a temp SQLite file per test with migrations applied, a
`TestClient`, an injected `FakeClock`, and `respx` for httpx. `test_ws_real_server.py` runs a real uvicorn
subprocess. Rules grammar/engine/conditions/templates are pure unit tests. Deploy scripts are tested by
`deploy/tests/test_*.sh` with fake `ssh`/`systemctl`/... on PATH. The
`prd3.md` validation checklist is run by hand on the Pi.
