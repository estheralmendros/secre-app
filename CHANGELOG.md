# Changelog

Every release has an entry here; `backend/tests/test_version.py` checks that `version.txt` has one.

## 0.6.0

Mobile app "Secre": an Android app (Kotlin + Compose, Android 14+) that replaces the Tasker profiles and the
Tasker voice task, plus the server additions it needs. No migration and no new backend dependency.

- App screens: Hoy (mode, summary, next meeting, VIP mail, related mail), Bandeja (levels with counts,
  quick VIP/mute actions with undo), Buscar (debounced search with highlights and dictation), Reglas (toggle,
  invalid files, "Por qué pasó esto", rule editor, run history), Listas, email detail, a voice sheet with
  on-device Spanish dictation, a mode sheet and Ajustes (pairing by QR or by hand, re-pair, unpair, devices,
  places, networks, permission checklist, version check against the Pi).
- Phone signals: Wi-Fi connections, geofence enter/exit (places from `context.yml`, coordinates stay on the
  phone) and alarm dismissals are queued on the phone and sent while the app is closed; what could not be
  sent is replayed for up to 12 h when Tailscale is back. A home screen widget, a launcher shortcut and a
  Quick Settings tile open the voice sheet.
- Live updates: the WebSocket sends coalesced `changed` hints (topics `inbox`, `calendar`, `rules`, `runs`,
  `context`, `lists`, at most one message per second), a public contract the app refreshes from. A calendar
  resync that changes nothing sends no hint.
- API: inbox `counts`, `GET /api/v1/inbox/{id}` with the rule `match`, `POST /api/v1/lists/{name}/values`
  (add/remove), `GET /api/v1/calendar/next`, `last_run` on rules, a `status` filter on runs, and `networks`,
  `places` and `override_max_hours` in the context. The `muted` list also takes exact addresses.
- Build: `make test-mobile` (JVM tests) and `make apk` (signed release APK in `mobile/dist/` with its
  SHA-256; it fails rather than build unsigned). The app version comes from `version.txt`.
- Docs: `deploy/INSTALL.md` has an "Android app (Secre)" section; host-specific details were removed from the
  documentation ahead of publishing the repository.

## 0.5.0

Phone signals: the phone reports Wi-Fi, location and alarm events and sends dictated Spanish text; the Pi keeps
the context (location, network, mode) and answers voice commands from an ordered list of patterns, with no
cloud AI.

- Context: new events `context.wifi_connected` (SSID), `context.geofence_enter` / `context.geofence_exit`
  (place) and `context.alarm_dismissed` through `POST /api/v1/events`. The state lives in the new
  `context_state` table (migration `0004_context.sql`); location and network expire after a TTL, a manual mode
  override can have an end time (capped by `override_max_hours`). Every change publishes `context.changed`,
  which is reserved (422 if posted).
- Config: `context.yml` in the rules dir (known SSIDs, places, modes with `min_priority` and voice aliases,
  TTLs). It is a side file, not a rule: seeded from `rules.example/` when missing, reloaded live, and an
  invalid edit keeps the last valid version and reports the error with its line in `config.error`.
- API: `GET /api/v1/context`, `PUT /api/v1/context/mode` (optional `until`) and `DELETE /api/v1/context/mode`.
- Rules: new `context` condition key and template value, actions `context.set_mode` and
  `context.clear_override`. Five example rules `contexto-*` (night, morning, home Wi-Fi, office, alarm) are
  seeded in `dry_run`.
- Notifications follow the mode: below its `min_priority` nothing is pushed to ntfy and the WebSocket gets the
  message marked `suppressed`. `notify` gains `bypass_mode: true`; system alerts always ring.
- Voice: `POST /api/v1/voice` (`{"text"}`, answers synchronously with a title and body) and the
  `voice.command` event; `GET /api/v1/voice/commands` shows the loaded commands and their config status.
  Commands come from the side file `commands.yml` (ordered patterns with named groups, the whole phrase must
  match, first match wins, every example must match its pattern). Text is normalized (case, accents,
  spacing); no match gives a suggestion. Runs are recorded as `voice:<id>`.
- Shipped commands: search, "qué tengo hoy/mañana/<día>", free slots, next meeting, "correos de <nombre>",
  automatic mode and "modo <x> [hasta las ... | durante ...]". New actions `calendar.next` and `email.from`;
  `calendar.summary` and `calendar.free_slots` accept a day; Spanish relative dates and times are parsed by
  `relative_dates.py`.
- Docs: INSTALL.md has a "Phone signals (context and voice)" section (upgrade, example rules, Tasker profiles
  and voice task, adding a command, modes and notifications). No new package, secret, env var or unit setting.

## 0.4.0

Local search: one full-text search over your emails, calendar events and document folders. Documents are only
read, never changed. Email bodies are never indexed.

- Config: `/etc/assistant/search.yml` (path set by `ASSISTANT_SEARCH_CONFIG`) lists the document folders (name,
  absolute path, ignore globs), extensions, size/text/page limits and the night window (`night_cron`, Madrid time).
  Without the file, or with it fully commented, only emails and events are searched. Folders under `/home`,
  `/root`, `/tmp`, the assistant's own dirs or other apps' dirs are refused, and so are nested or duplicate
  folders. An unmounted folder is a normal state.
- Index: a separate, rebuildable `search.db` (path set by `ASSISTANT_SEARCH_DB`, own migrations, SQLite FTS5).
  It is not in the backup. Extraction covers md, txt, pdf (new `pypdf` dependency) and docx, with bounds against
  zip bombs and oversized files. Files over the size limit are found by name only.
- Indexing: a niced, memory-limited subprocess indexes the folders during the night window and handles queued
  changes. A file that crashes the indexer is marked and skipped. A watcher queues edits and deletes; small
  changes are indexed right away and the rest at night. New jobs: `search:reconcile` (every 5 min, syncs emails
  and events) and `search:queue` (every minute).
- Query syntax: words (all must match), `"phrases"`, `-excluded` words and `prefix*` (at least 3 characters).
  Queries are limited to 200 characters and 12 terms; a bad query gives a Spanish 422.
- API: `GET /api/v1/search` (`q`, `kinds`, `limit` 1-50, `offset`), `GET /api/v1/search/status`, and
  `GET /api/v1/search/files/{id}` to download a document through a signed, expiring link. With search off,
  they return 409 `SEARCH_DISABLED`.
- Rules: new `search.run` action (`q`, `limit`, `kinds`) that pushes the top hits by ntfy. A `search-voice`
  example rule (trigger `voice.search`, query in `event.data.q`) is seeded in `dry_run`.
- CLI: `assistant-cli search-status` and `search-reindex [--now]` (`--now` starts a full run without waiting for
  the night).
- Setup and docs: `setup_assistant.sh` creates `search.yml` from `deploy/search.yml.example` (or fixes the owner
  and mode of an existing one). It refuses forbidden or flow-style folder entries and gives the service
  read-only access to the folders. INSTALL.md has a "Local search" section.

## 0.3.0

Calendar: the assistant syncs your Google Calendar read-only (scope `calendar.readonly`). It never creates,
edits or deletes events. It reminds you before meetings and sends a morning summary of your day.

- Config: `/etc/assistant/calendar.yml` (path set by `ASSISTANT_CALENDAR_CONFIG`) holds the OAuth client, refresh
  token, calendar ids, working hours per weekday, `min_free_minutes` and `sync_minutes`. Without the file, or with
  it fully commented, the calendar is off. A bad file stops startup with a clear error and never prints a secret.
- `assistant-cli calendar-auth --client-secret <json>` (run on the PC) does the Google consent with PKCE on a
  loopback port and prints the YAML block to paste. An idle connection cannot stall it, and a port that cannot
  be opened gives a Spanish error.
- Sync: a `calendar:tick` job (every 60 s) syncs a rolling window at the configured pace. It keeps the last good
  data on errors and handles paging, a token refresh and a single 401 retry. Repeated failures send one
  "Calendario" alert and a notice on recovery. A `calendar:prune` job runs daily at 03:55. New migration
  `0003_calendar.sql` (`events`, `calendar_sync_state`, `calendar_notified`).
- Rules: new `calendar.event_starting` trigger (with a lead time). The event carries emails related to the
  meeting's attendees, and each reminder is sent once. New `calendar.summary` action: meetings, all-day events,
  free slots and pending VIP mail. Devices cannot publish `calendar.*` events. Two default rules (meeting notice,
  morning summary) are seeded in `dry_run`.
- API: `GET /api/v1/calendar/today`, `/free-slots` (`date`, `min_minutes`; a day ending at midnight shows
  `24:00`) and `/status`. With the calendar off, they return 409 `CALENDAR_DISABLED`.
- Setup and docs: `setup_assistant.sh` creates `calendar.yml` from `deploy/calendar.yml.example` (or fixes the
  owner and mode of an existing one). INSTALL.md has a "Calendar (Google)" section. The secrets file is not in
  the backup.

## 0.2.0

Email triage: the assistant watches your IMAP inboxes and sorts new mail without ever deleting it, marking it
read or moving it to Trash/Spam.

- Accounts: Gmail and generic IMAP (e.g. iCloud) accounts in `/etc/assistant/email-accounts.yml` (path set by
  `ASSISTANT_EMAIL_ACCOUNTS`). Without the file, email is off. A bad file stops startup with a clear error and
  never prints a password.
- Connector: one IMAP IDLE watcher per account (new `aioimaplib` dependency). It reads headers and a short
  excerpt only and starts from the current newest message, so old mail is never processed. It reconnects with
  backoff, and a long outage or a login failure sends one "Correo" alert.
- Classifier: each message gets a level (`vip`, `normal`, `noise`) and a reason from the `vip`, `muted` and
  `patterns` lists and newsletter headers. A returned copy of a message is stored as a duplicate. The
  `patterns` list only accepts valid regular expressions.
- Rules: new `email.received` trigger, and the actions `email.label`, `email.move`, `email.archive`,
  `digest.add`, `digest.send` and `email.archived_summary`. Destinations that are Trash, Spam or Junk folders
  are refused. Device events cannot run email actions, and `email.*` events can only come from the server.
- Six default email rules (VIP alert, newsletters, muted senders, daily digest, digest queue, weekly archived
  summary) are seeded in `dry_run`.
- API: `GET /api/v1/email/status` and `GET /api/v1/inbox` (filters, paging). New migration `0002_email.sql`
  (`emails`, `email_sync_state`) and a daily prune job.
- Setup and docs: `setup_assistant.sh` creates `/etc/assistant` (root:assistant 750) and the accounts file from
  `deploy/email-accounts.yml.example`. INSTALL.md has "Upgrading to 0.2.0" and "Email accounts" sections.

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
