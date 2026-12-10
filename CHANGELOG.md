# Changelog

Every release has an entry here; `backend/tests/test_version.py` checks that `version.txt` has one.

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
