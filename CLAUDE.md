# CLAUDE.md

Personal assistant service ("Asistente", Spanish UI/messages): a FastAPI + SQLite event bus, YAML rules engine,
scheduler, ntfy/WebSocket notifications, pairing, encrypted backups. Runs on the same
Raspberry Pi as the finance app (`D:\proyectos\bank`) behind `tailscale serve` (:8443 API, :8444 ntfy), as a
fully separate app (own user, dirs, DB, unit). Features plug in through the rules registry.

**Local-only personal repo:** no git remotes. Never push, never create PRs. Specs (git-ignored) live in
`specs/{core-platform,email-triage,calendar,local-search,phone-signals}/`: `prd.md` shared context/config/DB/API,
`prd2.md`.. further parts, `implementation-notes.md` what was built and PRD deviations.

**Version**: `version.txt` is the single source; `backend/app/__init__.py` reads it into `__version__`
(`GET /api/health`). A bump edits `version.txt` and adds a
`CHANGELOG.md` entry (`## X.Y.Z`); `test_version.py` enforces it.

## Commands (repo root; GNU make + Git Bash on Windows, venv at `backend/.venv` with `Scripts/` or `bin/`)

| Command | What it does |
|---|---|
| `make install` | venv with the first Python >= 3.11 (override `PYTHON=`), `pip install -c backend/constraints.txt -r requirements.txt -r requirements-dev.txt` |
| `make dev` | uvicorn `--reload` on 127.0.0.1:8001; DB and rules in `backend/data/`, dev login `dev@example.com`, public URL `https://localhost:8443` |
| `make test` | `test-backend` (`pytest backend/tests`) + `test-deploy` |
| `make test-deploy` | `bash -n` + shellcheck (if installed) on `deploy/**/*.sh`, every `deploy/tests/test_*.sh` |
| `make lint` / `make format` | `ruff check` + `ruff format --check` / `ruff format` + `ruff check --fix` |
| `make deploy` | `test` + `lint`, then `deploy/deploy.sh` (rsync, then `remote_deploy.sh`: install, snapshot, migrate, restart, health poll) |
| `.\deploy\deploy.ps1 -PiHost <pi> [-SkipChecks]` | PowerShell twin of `make deploy` (ASCII, PS 5.1); `test_deploy_clients.sh` keeps both in step |
| `make test-pi-compat` | optional (docker): backend tests on Python 3.11 + SQLite 3.40; not part of `make test` |

Single test: `cd backend && .venv/Scripts/python -m pytest tests/test_auth.py -k lockout` (`bin/` on Linux).
CLI (dev): `cd backend && .venv/Scripts/python -m app.cli pair --name my-phone | devices | revoke <id|name> | migrate | backup | lists [name] | snapshot [--if-exists] <path> | search-status | search-reindex [--now] | calendar-auth --client-secret <json>` (`calendar-auth` runs on the PC, no `ASSISTANT_*` needed)
(others need `ASSISTANT_DB_PATH`, `ASSISTANT_RULES_DIR`, `ASSISTANT_TAILSCALE_LOGINS`; `pair` also `ASSISTANT_PUBLIC_URL`; search also reads `ASSISTANT_SEARCH_CONFIG`, `ASSISTANT_SEARCH_DB`, both defaulted). On the Pi: `sudo assistant-cli <same>`.
Every request needs the `Tailscale-User-Login` header (set by `tailscale serve`) and, except `/api/health` and
pairing, `Authorization: Bearer <token>` from `POST /api/v1/auth/pair`. All env vars: `backend/app/config.py`,
`deploy/assistant.env.example`.

## Layout

```
version.txt  CHANGELOG.md  Makefile  .gitattributes (LF everywhere)  rules.example/ (example + 6 email + 2 calendar + search-voice, all dry_run, seeded when empty; `context.yml` is a side file, not a rule)
backend/app/
  main.py        create_app(settings, clock); lazy `app` for uvicorn; lifespan wires bus, rules, scheduler
  config.py      Settings.from_env (ASSISTANT_*); relative paths anchored to backend/
  timeutil.py    iso_utc, parse_iso, MADRID, utcnow
  db.py          connect (WAL), ConnectionPool, transaction (BEGIN IMMEDIATE), migrate, SchemaTooNewError
  migrations/    0001_schema.sql .. 0004_context.sql (numbered, applied once each)
  bus.py         Event, EventBus (single consumer)
  auth.py        tokens, pairing, lockout, rate limiter, revoke_device; never imports app.api
  notifier.py    NtfyClient + WsHub (notify action, system alerts)
  scheduler.py   AssistantScheduler: rule:<id> jobs, register_job, startup catch-up
  backup.py      snapshot, run_backup (age-encrypted), rotate; builtin_jobs.py = backup/prune jobs
  cli.py         python -m app.cli
  rules/         model, registry, conditions, templates, engine (pure); loader (`RESERVED_FILES`: `context.yml`/`commands.yml` in the rules dir are not rules), sidefile (`SideFile`: seeded, live-reloaded, keep-last-valid YAML), runner, wiring (I/O); actions/ notify, webhook, rule_toggle
  context/       config (context.yml), state (pure: effective, plan_*, diff), store (SQL), service (`ContextService`: lock-free cache, writer lock, `context.changed`; `app.state.services["context"]`)
  api/           errors, deps, guard (pure ASGI), schemas, health, auth, devices, events, lists, rules, runs, ws, email, calendar, search
  mail/          accounts, imap (aioimaplib seam), imap_utf7, parse, classifier, connector, mailbox, service, store, digest, plugin
  search/        config (search.yml), scanner, extract, query, store (search.db), indexer (niced subprocess), reconcile, watcher, links (signed doc links), service (own `slot()` limiter for search.db, never main `db_slot`), plugin (jobs, `search.run`); migrations/
  agenda/        config, google, oauth, model, store, service, slots, related, starting, summary, plugin (read-only calendar sync)
backend/tests/   pytest; conftest.py has FakeClock, settings, app, client, paired_client
deploy/          assistant.service, hardening/, *.example (env, email-accounts, calendar, search.yml), assistant-cli.sh, ntfy/server.yml, setup_assistant.sh,
                 deploy.sh / deploy.ps1 / remote_deploy.sh, check_assistant_exposure.sh, INSTALL.md, tests/test_*.sh (fake commands)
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
- `context.changed` is reserved (`api/events.py` `RESERVED_EVENT_TYPES`, 422); only `ContextService` publishes it.
- The `events` table belongs to the calendar feature (`app/agenda/`): other features may read it, never create or write it. Single user, many devices.
- Must run on **Python 3.11 and SQLite 3.40** (Pi OS Bookworm): no 3.12+ syntax, no `UPDATE ... AS alias`.
  Ruff: line length 110, `py311`. Runtime deps: exactly the 12 packages of `requirements.txt`
  (pinned with their closure in `constraints.txt`, plus `ruamel.yaml.clib` for Python < 3.13; `requirements.txt`
  adds a win32-only `tzdata`; regenerate when requirements change). One uvicorn worker, `MemoryMax=150M`.
- Line endings: LF everywhere (`.gitattributes`); the Pi runs `deploy/`.
- The search index `search.db` is a separate, rebuildable SQLite file (own migrations in `app/search/migrations/`,
  not in backups); search reads `emails`/`events` and never writes `assistant.db`.

## Extending (for later features)

- **Trigger / condition / action / context / job**: write a module with `register(registry)` calling
  `registry.register_trigger|register_condition|register_condition_key|register_context|register_action|register_job`
  (see `rules/actions/notify.py`) and call it from `default_registry()` (`rules/registry.py`). Names match `^[a-z][a-z0-9_]*$` (triggers/actions may be dotted, e.g. `email.received`). Add pure
  unit tests next to `test_rules_registry.py`. Events from a feature enter via `EventBus.publish`.
  Triggers may take parameters (`calendar.event_starting`: `validate` + `match`); jobs reach services via `JobContext.services`.
- Actions reach feature services via `ctx.services[<name>]`, the DB via `ctx.pool` + `ctx.db_slot`.
- **Migration**: add `backend/app/migrations/000N_name.sql` (next number, never edit an applied one); it is
  applied once on startup and by `assistant-cli migrate`.

## Rule grammar (summary; full spec in `specs/core-platform/prd2.md` sections 1-2)

One file `<rules_dir>/<id>.yml` per rule: `id` (= file stem), `description`, `enabled`, `dry_run`, `priority`
(-1000..1000), `stop`, `when` (trigger: an event type, or `schedule: {cron, timezone}`), optional `if` tree
(`all` / `any` / `not` with `in_list`, `matches`, time/day keys), `then` (non-empty list of single-key actions:
`notify`, `webhook`, `rule.enable`, `rule.disable`, plus registered ones). Strings are sandboxed Jinja. Unknown keys
make a rule invalid; the loader keeps the last valid version, reloads live. Examples: `rules.example/`.

## Hard rules (never violate)

- The finance app lives on the same Pi: never touch ufw, unattended-upgrades, journald, sshd, Wi-Fi power
  save, `bank-netwatch`, the hardware watchdog, or anything under `/opt/bank`, `/etc/bank`, `/var/lib/bank`.
  No new firewall rules. Never run Docker on the Pi.
- Never bind `0.0.0.0`/`[::]` (127.0.0.1 only). Never use Funnel, `tailscale serve reset` or `--https=443`.
- Never delete mail, never EXPUNGE, never set `\Seen`, never move or label into Trash/Spam/Junk; email secrets
  only in `/etc/assistant/email-accounts.yml`.
- The calendar is read-only (scope `calendar.readonly`): never create, edit or delete events; its secrets only in
  `/etc/assistant/calendar.yml`.
- Search folders are read-only for the assistant and never under `/home`; never index email bodies.
- Never edit or read `D:\proyectos\bank` from here except as a read-only reference.

## Restore a backup

Decrypt on the PC (`age -d -i assistant-backup.key assistant-<ts>.tar.age | tar x`), stop the service, copy
`assistant.db` (600, owner `assistant`) + `rules/` over `/var/lib/assistant/`, delete `-wal`/`-shm`, `sudo assistant-cli migrate`, start. Email/calendar/search config and `search.db` are not in the backup. Steps: `deploy/INSTALL.md`.

## Testing approach

Strict TDD: failing test first. Backend tests use a migrated temp SQLite per test, a `TestClient`, an injected
`FakeClock` and `respx`; `test_ws_real_server.py` runs a real uvicorn; rules/engine are pure. Deploy scripts: `deploy/tests/test_*.sh` with fake `ssh`/`systemctl`.
The `prd3.md` validation checklist is run by hand on the real Pi.
