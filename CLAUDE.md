# CLAUDE.md

Personal assistant service ("Asistente", Spanish UI/messages): FastAPI + SQLite event bus, YAML rules engine,
scheduler, ntfy/WebSocket notifications, pairing, encrypted backups. Runs on the same
Raspberry Pi as the finance app (`D:\proyectos\bank`) behind `tailscale serve` (:8443 API, :8444 ntfy), fully separate (own user, dirs, DB, unit). Features plug in through the rules registry.

**Local-only personal repo:** no git remotes. Never push, never create PRs. Specs (git-ignored) live in
`specs/<feature>/` : `prd.md` shared context, `prd2.md`.. parts, `implementation-notes.md` what was built and deviations.

**Version**: `version.txt` is the single source; `backend/app/__init__.py` reads it into `__version__`
(`GET /api/health`). A bump edits `version.txt` + adds a `CHANGELOG.md` `## X.Y.Z` entry (`test_version.py` enforces it).

## Commands (repo root; GNU make + Git Bash on Windows, venv at `backend/.venv` with `Scripts/` or `bin/`)

| Command | What it does |
|---|---|
| `make install` | venv (first Python >= 3.11, override `PYTHON=`), pip with `backend/constraints.txt` |
| `make dev` | uvicorn `--reload` on 127.0.0.1:8001; data in `backend/data/`, login `dev@example.com` |
| `make test` | `pytest backend/tests` + `test-deploy` (`bash -n` + shellcheck on `deploy/**/*.sh`, each `deploy/tests/test_*.sh`) |
| `make lint` / `make format` | ruff check + format --check / format + check --fix |
| `make deploy` | `test` + `lint`, then `deploy/deploy.sh` (rsync, snapshot, migrate, restart, health poll); PowerShell twin `.\deploy\deploy.ps1 -PiHost <pi> [-SkipChecks]` |
| `make mobile-test` / `make mobile-build` | Android (`mobile/`, JDK + SDK; not in `make test`/`deploy`): `./gradlew test` / `assembleDebug` |
| `make test-pi-compat` | optional (docker): tests on Python 3.11 + SQLite 3.40 |

Single test: `cd backend && .venv/Scripts/python -m pytest tests/test_auth.py -k lockout`.
CLI (dev): `cd backend && .venv/Scripts/python -m app.cli pair --name my-phone | devices | revoke <id|name> | migrate | backup | lists [name] | snapshot [--if-exists] <path> | search-status | search-reindex [--now] | calendar-auth --client-secret <json>` (`calendar-auth`: on the PC, no `ASSISTANT_*`)
(others need `ASSISTANT_DB_PATH`, `_RULES_DIR`, `_TAILSCALE_LOGINS`; `pair` also `_PUBLIC_URL`). On the Pi: `sudo assistant-cli <same>`.
Every request needs the `Tailscale-User-Login` header (set by `tailscale serve`) and, except `/api/health` and
pairing, `Authorization: Bearer <token>` from `POST /api/v1/auth/pair`. Env vars: `backend/app/config.py`.

## Layout

```
version.txt  CHANGELOG.md  Makefile  .gitattributes  rules.example/ (all dry_run, seeded when empty; incl. 5 `contexto-*`; `context.yml`/`commands.yml` are side files, not rules)
backend/app/
  main.py        create_app(settings, clock); lazy `app` for uvicorn; lifespan wires bus, rules, scheduler
  config.py      Settings.from_env (ASSISTANT_*); relative paths anchored to backend/
  timeutil.py    iso_utc, parse_iso, MADRID, utcnow
  db.py          connect (WAL), ConnectionPool, transaction (BEGIN IMMEDIATE), migrate
  migrations/    0001_schema.sql .. 0004_context.sql (numbered, applied once)
  bus.py         Event, EventBus (single consumer)
  auth.py        tokens, pairing, lockout, rate limiter; never imports app.api
  notifier.py    NtfyClient + WsHub (notify action, system alerts)
  changes.py     ChangeFeed: coalesced WS `changed` hints (topics inbox|calendar|rules|runs|context|lists); services get `touch`, actions use `touch_from(ctx.services, ...)`
  scheduler.py   AssistantScheduler: rule:<id> jobs, register_job, startup catch-up
  backup.py      snapshot, run_backup (age-encrypted), rotate; builtin_jobs.py
  cli.py         python -m app.cli
  rules/         model, registry, conditions, templates, engine (pure); loader (`RESERVED_FILES`), sidefile (`SideFile`: live-reloaded, keep-last-valid), runner (`execute_action`, shared with voice), wiring (I/O); actions/
  context/       state (pure), store, service (`ContextService`), plugin (`context` condition, `context.set_mode`/`clear_override`; `make_event_handler` applies `context.*` then `voice.command` before rules)
  api/           errors, deps, guard (pure ASGI), schemas, one module per resource
  mail/          imap (aioimaplib seam), classifier, lookup (pure `email.from`), digest, plugin
  search/        indexer (niced subprocess), reconcile, watcher, service (own `slot()` limiter, never `db_slot`), plugin
  agenda/        google, oauth, store, service, plugin (read-only sync; `calendar.summary|free_slots|next`)
  voice/         normalize, commands (`commands.yml`; pure), dispatcher (`app.state.voice`; runs as `voice:<id>`)
backend/tests/   pytest; conftest.py has FakeClock, settings, app, client, paired_client
mobile/          Android app "Secre" (Kotlin + Compose, `es.secre`; `versionName` from `version.txt`; specs `specs/mobile-app/`): `core/{api,auth,net,live,time,speech}` (REST, Keystore token, WS + `RefreshCoordinator`, clock helpers, dictation), `domain/` (pure copy/style tables: RunPhraser, TriggerStyle...), `ui/{theme,components,common,pairing,today,inbox,search,rules}`, `nav/`, `AppGraph` (manual DI). Per screen: `*Data` interface (fake seam) + `Api*Data`, pure `*Presenter`, `*ViewModel` (refresh topics), `*Screen`
deploy/          assistant.service, hardening/, *.example, assistant-cli.sh, ntfy/server.yml, setup_assistant.sh, deploy.sh/.ps1, remote_deploy.sh, check_assistant_exposure.sh, INSTALL.md, tests/test_*.sh
```

## Conventions

- Human-facing text (API `message`, CLI, notifications) is **Spanish**; code, logs, error `code`s, comments, docs **English**.
- Errors use the envelope `{"error": {"code", "message", "details"}}` via `app.api.errors.ApiError`;
  validation is `422 VALIDATION_ERROR` with `details.fields`; uncaught is `500 INTERNAL_ERROR`.
- DB and JSON timestamps are UTC `2026-12-09T07:42:10Z` (`timeutil.iso_utc`). Schedules and time/day
  conditions use **Europe/Madrid** (`timeutil.MADRID`).
- Time comes from the injected clock (`app.state.clock`, `deps.get_now`); never `datetime.now()` in request, engine or scheduler code.
- Endpoints are sync `def` with one **pooled** connection per request (`get_conn` after the async `db_slot` limiter). **Every write goes through `with db.transaction(conn):`**; state checks inside it.
- Domain logic is pure: `app/rules/` except `loader.py`, `runner.py`, `wiring.py` does no I/O and takes `now`. Never hold a cursor past the request.
- `context.yml`/`commands.yml` are reserved names in the rules dir (side files, not rules). `context.changed` is reserved
  (`RESERVED_EVENT_TYPES` in `api/events.py`, 422); only `ContextService` publishes it.
- The `events` table belongs to `app/agenda/`: others may read it, never write it. Single user, many devices.
- `Notifier.notify` applies the mode policy (below `min_priority`: no ntfy push, WS gets `suppressed`); `alert()`/`bypass_mode` skip it.
- Must run on **Python 3.11 and SQLite 3.40** (Pi OS Bookworm): no 3.12+ syntax, no `UPDATE ... AS alias`.
  Ruff: line 110, `py311`. Runtime deps: exactly the 12 of `requirements.txt` (closure pinned in `constraints.txt`;
  regenerate on change). One uvicorn worker, `MemoryMax=150M`.
- Line endings: LF everywhere (`.gitattributes`); the Pi runs `deploy/`.
- Mobile: UI strings Spanish in `strings.xml` (none hard-coded); no business logic in the app (presentation, transport policy only); `cleartext` off, no CAMERA permission, token only Keystore-encrypted.
- `search.db` is a separate, rebuildable SQLite file (own migrations in `app/search/migrations/`, not in backups); search reads `emails`/`events`, never writes `assistant.db`.

## Extending (for later features)

- **Trigger / condition / action / context / job**: write a module with `register(registry)` calling
  `registry.register_trigger|condition|condition_key|context|action|job`
  (see `rules/actions/notify.py`), called from `default_registry()`. Names match `^[a-z][a-z0-9_]*$` (triggers/actions may be dotted). Add pure
  unit tests next to `test_rules_registry.py`. Feature events enter via `EventBus.publish`. Triggers may take parameters
  (`validate` + `match`); jobs reach services via `JobContext.services`.
- Actions reach services via `ctx.services[<name>]`, the DB via `ctx.pool` + `ctx.db_slot`.
- **Migration**: `backend/app/migrations/000N_name.sql` (next number, never edit an applied one); applied on startup and by `assistant-cli migrate`.

## Rule grammar (summary; full spec in `specs/core-platform/prd2.md` sections 1-2)

One file `<rules_dir>/<id>.yml` per rule: `id` (= file stem), `description`, `enabled`, `dry_run`, `priority`
(-1000..1000), `stop`, `when` (event type, or `schedule: {cron, timezone}`), optional `if` tree (`all`/`any`/`not`),
`then` (non-empty list of single-key actions: `notify`, `webhook`, `rule.enable|disable`, registered ones). Strings are
sandboxed Jinja. Unknown keys invalidate a rule: reloaded live, listed in `invalid` (`GET /api/v1/rules`), dropped until
fixed (keep-last-valid is only for side files). Examples: `rules.example/`.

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

`age -d -i assistant-backup.key assistant-<ts>.tar.age | tar x`, then `deploy/INSTALL.md`. Feature configs and `search.db` are not backed up.

## Testing approach

Strict TDD: failing test first. Backend: migrated temp SQLite, `TestClient`, injected `FakeClock`, `respx`; `test_ws_real_server.py` runs a real uvicorn; rules/engine are pure. Deploy scripts: fake `ssh`/`systemctl`. Mobile: JVM tests with fake `*Data` and virtual time. Pi validation checklists are run by hand.
