# Personal assistant with Raspberry Pi — Design document

Dec 9, 2026 · @Esther

> **Note:** this is the original, partly outdated concept. The authoritative sources are `specs/core-platform/` and `CLAUDE.md`. Where they differ (Python 3.11 and Raspberry Pi OS Bookworm instead of 3.12, no Docker on the Pi, `ufw` and other host settings are never touched by this app, ~150 MB memory budget), they win.

## Vision and principles

A personal assistant that lives on your Raspberry Pi. The Pi does all the work (email, calendar, search, rules), and the phone is just a lightweight window that sends context and shows results. Nothing leaves your network except the requests to your own providers (IMAP, Google Calendar/CalDAV).

- **Local-first:** data, indexes and credentials live on the Pi. The phone stores nothing sensitive except a token.
- **Deterministic rules, not opaque AI:** every action is explained by a readable rule (YAML) that you can read, edit and disable.
- **Dumb client, smart server:** the phone only detects context (time, GPS, Wi-Fi, voice→text) and sends it as events; the Pi decides.
- **Works without the phone:** scheduled jobs (digests, mail filtering, indexing) run on the Pi even when the phone is off.
- **Lightweight:** designed for a Pi 4/5 with 2–4 GB of RAM; no heavy databases and no local language models.

Out of scope in this version: lists, budgets and meal planning.

## Overall architecture

Everything revolves around an event bus on the Pi: the connectors (email, calendar, phone, cron) publish events, the rules engine evaluates them, and the actions produce notifications, digests or changes. The phone connects through a VPN (Tailscale or WireGuard) to a REST + WebSocket API.

&#91;embedded content: architecture · phone, Raspberry Pi and external sources\]

The rules engine is at the centre: it receives events from the API and from the connectors, and sends notifications back to the phone through ntfy.

| Layer | Proposed technology | Reason |
| --- | --- | --- |
| API | Python 3.12 + FastAPI + Uvicorn | Asynchronous, typed with Pydantic, automatic OpenAPI documentation |
| Rules engine | Custom Python module, rules in YAML | Simple, readable, no heavy dependencies |
| Scheduler | APScheduler (in-process) | Avoids mixing system cron with the logic; rules define their own schedules |
| Data | SQLite (WAL mode) | A single file, trivial backups |
| Search | SQLite FTS5 | Already included in SQLite; Whoosh is no longer actively maintained |
| Email | imaplib + email (stdlib), or imap-tools | IMAP IDLE to react in real time |
| Calendar | Google Calendar API or caldav (Python) | Covers Google, Nextcloud, iCloud, Fastmail |
| Notifications | ntfy (self-hosted) or FCM | ntfy works without Google accounts and inside the VPN |
| Remote access | Tailscale (or WireGuard) | No ports opened on the router |
| Deployment | systemd + virtual environment, or Docker Compose | Automatic restart and logs with journalctl |
| Mobile app | Flutter (or React Native) | Fast development; compiles to an APK for Android |

## Rules engine

Each rule has three parts: **when** (trigger), **if** (conditions) and **then** (actions). Every feature of the app is a set of rules on the same engine, so adding a new capability means adding a connector or an action, not rewriting logic.

- **Triggers:** `schedule` (cron), `email.received`, `calendar.event_starting`, `context.wifi_connected`, `context.geofence_enter/exit`, `context.alarm_dismissed`, `voice.command`.
- **Conditions:** comparisons on the event's fields (`from in vip`, `subject matches regex`, `time between`, `day in [mon..fri]`), combinable with `all`/`any`/`not`.
- **Actions:** `notify`, `email.label/move/archive`, `digest.add`, `calendar.summary`, `search.run`, `webhook`, `rule.enable/disable`.

Example rule in YAML:

```yaml
id: correo-vip-urgente
description: Immediate notification if a VIP writes with urgency words
when: email.received
if:
  all:
    - from: { in_list: vip }
    - any:
        - subject: { matches: "(?i)urgente|hoy|asap" }
        - body: { contains_any: ["plazo", "vence"] }
then:
  - notify: { title: "VIP: {{from.name}}", body: "{{subject}}", priority: high }
  - email.label: "Prioridad"
```

(The keywords stay in Spanish because they match Spanish email: *urgente* = urgent, *hoy* = today, *plazo* = deadline, *vence* = expires/is due. *Prioridad* = Priority.)

Engine design rules:

1. Rules are loaded from a `rules/` folder and hot-reloaded on save.
2. Every run is logged (rule, event, result) so you can see "why did this happen" from the app.
3. `dry_run` mode per rule: logs what it would do without doing it, ideal for testing mail filters.
4. Templates use Jinja2 in sandbox mode to prevent running code from a rule.

## Functional modules

Five connectors feed the engine; each one publishes events and offers its own actions.

### Email

A process keeps one IMAP IDLE connection per account and emits `email.received` with the sender, subject, headers and a body excerpt.

- **Three-level classification:** VIP (immediate notification), normal (daily digest) and noise (archive or label).
- **Newsletter detection without keywords:** `List-Unsubscribe`, `List-Id` and `Precedence: bulk` headers, and `noreply@` senders.
- **Lists editable from the app:** VIP senders, muted domains and regex patterns.
- **Security:** app passwords (Gmail, iCloud) or OAuth2; never the main password.

### Calendar and meetings

Syncs every 5–15 minutes with Google Calendar or CalDAV and keeps a local copy of the events for the next 30 days.

- **Daily summary** (e.g. 7:30): the day's meetings, free slots and pending VIP emails.
- **Free slots:** intervals with no events within your working hours, with a configurable minimum length (e.g. 30 min).
- **Meeting context:** 10 min before, looks for recent emails from the attendees or containing words from the title, and attaches them to the notification.

### Dynamic context

The phone sends context events; the Pi decides what to do with them.

| Signal | How the phone detects it | Example rule |
| --- | --- | --- |
| Time | The Pi (scheduler) | At 22:00, mute non-VIP notifications |
| Alarm dismissed | Android system broadcast | On waking up, send the day's summary |
| Geofence (GPS) | The system's geofencing APIs | On arriving at the office, show the first meeting |
| Wi-Fi | SSID change | On the home Wi-Fi, switch to "personal" mode |

The Pi keeps a **context state** (`location`, `network`, `mode`) that other rules can use as a condition.

### Local search

An indexer walks configured folders (Markdown notes, TXT, PDF, DOCX) and stores the text in an FTS5 table.

- **Incremental indexing:** compares date and hash; only reprocesses what changed. Optional: `watchdog` for live changes.
- **Extraction:** `pypdf` for PDF, `python-docx` for Word, plain text for the rest.
- **Results:** BM25 ranking, a highlighted fragment with `snippet()` and a link to open or download the file.
- **Emails and events** can be indexed in the same table for a single search.

### Voice input

The phone uses native dictation (Android's SpeechRecognizer) and sends only the text. The Pi compares it against an ordered list of patterns (in Spanish, the language the commands are spoken in):

| Pattern | Meaning | Action |
| --- | --- | --- |
| `busca (?P<q>.+)` | "search …" | Local search |
| `qué tengo (hoy\|mañana)` | "what do I have (today\|tomorrow)" | Calendar summary |
| `hueco(s)? (libre)? (?P<cuando>.+)` | "free slot(s) …when" | Find free slots |
| `correos? de (?P<quien>.+)` | "email(s) from …who" | Recent emails from a sender |
| `modo (?P<modo>casa\|trabajo\|no molestar)` | "mode (home\|work\|do not disturb)" | Change the context state |

If no pattern matches, the app shows the closest suggestions (text distance with `rapidfuzz` or `difflib`).

## API and data model

A versioned REST API (`/api/v1`) for queries and changes, and a WebSocket for real-time notifications while the app is open.

| Method and path | Use |
| --- | --- |
| `POST /auth/pair` | Pair a phone with a one-time code shown on the Pi |
| `POST /events` | The phone sends a context event or a voice command |
| `GET /inbox?level=vip` | Emails classified by level |
| `GET /calendar/today` · `/calendar/free-slots` | Today's calendar and free slots |
| `GET /search?q=` | Full-text search |
| `GET /rules` · `PUT /rules/{id}` · `POST /rules/{id}/toggle` | View, edit and enable rules |
| `GET /runs?rule=` | Rule run history |
| `GET/PUT /lists/{vip\|muted\|patterns}` | Editable mail lists |
| `GET /context` | Current context state |
| `WS /ws` | Live notifications and results |

Format of an event sent by the phone:

```json
{
  "type": "context.wifi_connected",
  "ts": "2026-12-09T08:42:10+01:00",
  "device_id": "pixel-8",
  "data": { "ssid": "Casa" }
}
```

Main SQLite tables:

| Table | Key fields |
| --- | --- |
| `emails` | id, account, message\_id, from, subject, level, received\_at |
| `events` | id, calendar, title, start, end, attendees |
| `docs_fts` (FTS5) | path, title, content, modified\_at |
| `context_state` | key, value, updated\_at |
| `rule_runs` | id, rule, event, result, ts |
| `devices` | id, name, token\_hash, last\_seen |
| `lists` | name, value |

## Security and connectivity

The API is never exposed to the Internet: it only listens on the local network and on the VPN interface, and each phone authenticates with its own revocable token.

- **Remote access:** Tailscale is the simplest option (no open ports, HTTPS with Tailscale's own certificate). Plain WireGuard if you'd rather not depend on third parties; Cloudflare Tunnel only if you need access without a VPN, adding Cloudflare Access.
- **Pairing:** the Pi shows a one-time QR code (expires in 5 min); the phone scans it and receives a long random token that it stores in the Android Keystore.
- **Tokens:** only their hash is stored on the Pi; revoking a phone = deleting its row in `devices`.
- **Transport:** always HTTPS, on the LAN too (Tailscale's certificate or one from a local CA with `mkcert`).
- **Email and calendar secrets:** in a `.env` file with mode 600, or encrypted with `age`; OAuth tokens refreshed automatically.
- **Rate limiting and logging:** a per-device limit and an access log to detect abuse.
- **System:** an unprivileged user for the service, `ufw` closing everything except SSH and the VPN, automatic updates with `unattended-upgrades`.
- **Backups:** daily SQLite dump (`.backup`) and of `rules/` to another disk or to encrypted storage.
- **SD card:** booting from an SSD over USB reduces corruption from frequent writes.

## Mobile app

The app is Android only and is installed directly as an APK, without going through Google Play. It can be built in Flutter or native Kotlin; it has five screens and a background service that sends context signals.

| Screen | Content |
| --- | --- |
| Today | Summary: upcoming meetings, free slots, VIP emails, microphone button |
| Inbox | Emails by level (VIP / normal / noise), with quick actions "mark as VIP" or "mute sender" |
| Search | Search box with results from documents, emails and events |
| Rules | List of rules with a toggle, YAML editor and "why did this happen" history |
| Settings | Pairing, geofences, known Wi-Fi networks, VIP lists |

Android details to keep in mind:

- **Android:** a foreground service can listen for Wi-Fi changes and alarms directly. Useful packages: `geofence_service`, `network_info_plus`, `speech_to_text`.
- **Notifications:** ntfy has its own Android app, which avoids implementing push in the first version.
- **Quick shortcut:** a home-screen widget or a voice shortcut that opens dictation directly.

Minimal alternative to start with: no app of your own; use ntfy for notifications, Tasker (or Automate) to send events, and a small web app (PWA) served by the Pi to search and view rules.

## Roadmap and risks

Start with email: it's the module with the most day-to-day value, and it forces you to build the rules engine that all the others reuse. Each phase ends with a checkpoint before moving on to the next.

&#91;embedded content: roadmap · 4 phases, 3 checkpoints\]

Until phase 3, the phone can be just ntfy + Tasker; the app of your own comes once the server is already useful on its own.

| Risk | Mitigation |
| --- | --- |
| A mail filter hides an important message | Never delete, only label or archive; `dry_run` on new rules; weekly summary of what was archived |
| SD card corruption | Boot from SSD; daily backup of SQLite and `rules/` |
| Android kills background processes to save battery | Foreground service; exclude the app from battery optimisation |
| Expired OAuth token or a Google API change | Alert if a sync fails twice; CalDAV as an alternative |
| The Pi goes down or the power goes out | systemd with automatic restart; "Pi offline" warning on the phone if the API doesn't respond |
| Accidental exposure to the Internet | API only on LAN and VPN; `ufw`; check open ports after every network change |
| Rules that contradict each other | Priority per rule and run history visible in the app |
