# Changelog

Every release has an entry here; `backend/tests/test_version.py` checks that `version.txt` has one.

## 0.1.1

Fixes from the first code review of the core platform.

- Setup: ntfy is enabled and started on a fresh Pi, and both units start after a reboot. ntfy restarts when
  its config changes. A re-run with nothing changed skips `apt-get`. The ntfy token is never printed. A quoted
  `ASSISTANT_BACKUP_DIR` is accepted, and a path with spaces is refused.
- Deploy: `deploy.sh` and `make deploy` use the given Pi host. `make deploy` runs tests and lint once.
  The health poll gives up after about 30 s. `ruamel.yaml.clib` is pinned so the Pi installs a wheel.
- Exposure check: each `tailscale serve` block is checked for its own target (:8443 to 8001, :8444 to 8002).
- CLI: `assistant-cli` without sudo prints a Spanish message instead of a traceback, and `revoke` with an
  out-of-range id gives a one-line error.
- API: invalid JSON bodies get a Spanish error message. `/api/health` returns 503 when the DB is unusable.
  Toggling a rule right after a hand edit applies on top of it, and an invalid file gives 409 instead of 500.
  Rules with bad cron fields, bad `rule.enable`/`rule.disable` ids, overlong event types or template syntax
  errors are refused with clear messages.
- WebSocket: messages over 64 KB are refused (1009), and devices that only use `/ws` get `last_seen`
  updated.
- Rules: templates that build huge strings fail the run instead of using up memory, and webhook responses
  are capped at 1 KB.
- Config: an `ASSISTANT_NTFY_URL` that is not http(s) stops startup and names the variable.
- Shutdown: the service stops in seconds under load. It no longer logs "client has been closed" errors, and
  refused requests still reach `access_log`.
- Docs: corrected restore steps in CLAUDE.md and INSTALL.md.

## 0.1.0

First release of the core platform.

- Event bus, SQLite storage with migrations, device pairing, token auth, rate limiting and the
  Tailscale-identity guard.
- REST API (health, devices, events, lists, rules, runs) and the authenticated `/ws` WebSocket.
- Notifier (ntfy + WebSocket), rules engine (YAML rules, schedule trigger, conditions, notify, webhook and
  rule-toggle actions), scheduler with startup catch-up, encrypted nightly backups.
- `assistant-cli` (pair, devices, revoke, migrate, lists, snapshot, backup).
- Deployment to the Raspberry Pi: systemd unit with sandbox, ntfy config, idempotent setup script,
  one-command deploy from Windows or Linux/macOS, exposure check.
- Tooling: Makefile, shell tests with fake commands, Pi compatibility check (Python 3.11 + SQLite 3.40).
