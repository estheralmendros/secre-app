# Installing the assistant on the Raspberry Pi

The assistant runs next to the finance app on the same Pi and the same Tailscale node, as a fully separate
app (user `assistant`, `/opt/assistant`, `/var/lib/assistant`, `/etc/assistant`, unit `assistant`).

```
Phone/PC --HTTPS--> tailscale serve :443  -> 127.0.0.1:8000  finance app (untouched)
                    tailscale serve :8443 -> 127.0.0.1:8001  assistant API
                    tailscale serve :8444 -> 127.0.0.1:8002  ntfy
```

Everything listens on 127.0.0.1 only. Never use Funnel, `tailscale serve reset` or `--https=443`.

## First install (in this order)

1. **HTTPS certificates**: enable them for the tailnet in the Tailscale admin console (DNS page).
2. **age key pair** on the PC (the private key never goes to the Pi):
   `age-keygen -o assistant-backup.key` and keep the file safe; note the public key (`age1...`).
3. **Backup disk**: mount it on a separate disk, not under `/home`, with `nofail` in `/etc/fstab` so a missing
   disk never blocks boot. After mounting it by hand, run `sudo systemctl restart assistant`: a disk mounted
   after the service started is not guaranteed to be writable inside its sandbox.
4. **Copy `deploy/` to the Pi** and run setup once from the deploy account (it creates the env file):
   `sudo bash setup_assistant.sh` (or `sudo DEPLOY_USER=<user> [ASSISTANT_LOGINS=<a@b,...>] bash setup_assistant.sh`).
   Setup is idempotent; a second run prints only `ok (already done)`.
5. **Edit the env file**: `sudoedit /etc/assistant/assistant.env`. Set `ASSISTANT_BACKUP_RECIPIENT` (the
   `age1...` key) and `ASSISTANT_BACKUP_DIR`, and review the derived `ASSISTANT_PUBLIC_URL` and
   `ASSISTANT_TAILSCALE_LOGINS`.
6. **Re-run setup** (`sudo bash setup_assistant.sh`): it renders the backup path into the sandbox drop-in.
   Changing `ASSISTANT_BACKUP_DIR` later always requires re-running setup; otherwise the backup fails with
   "not writable by the service; re-run setup_assistant.sh". Setup never restarts a running service, so after
   changing the env file or the drop-in run `sudo systemctl restart assistant`.
7. **Deploy** from the PC: `bash deploy/deploy.sh <pi-host>` (or `make deploy PI_HOST=<pi-host>`, or `.\deploy\deploy.ps1 -PiHost <pi-host>`).
   The first deploy starts the service.
8. **Check exposure** on the Pi, from the root-owned checkout you ran setup from (never from `/opt/assistant`,
   which the deploy user can write): `sudo bash <that-dir>/deploy/check_assistant_exposure.sh`.
9. **Pair the phone**: `sudo assistant-cli pair --name <device>` and scan the QR.
10. **Phone notifications**: create a read-only ntfy user (you choose the password):
    `sudo ntfy user add <name>` and `sudo ntfy access <name> asistente read-only`, then subscribe in the ntfy
    app to `https://<node>.<tailnet>.ts.net:8444`.

## Upgrading to 0.2.0 (email triage)

On a Pi that already runs the core platform, `/etc/assistant` is `root:root 700` and the service (user
`assistant`) could not read the new accounts file. Upgrade in this order:

1. Copy the new `deploy/` to the root-owned checkout on the Pi that setup runs from (as in "First install").
2. Run `sudo bash setup_assistant.sh`. `/etc/assistant` becomes `root:assistant 750` and `email-accounts.yml`
   is created from the example (empty, so email stays off).
3. Run `make deploy` (or `deploy.ps1`).
4. Edit the accounts file (see "Email accounts"), then `sudo systemctl restart assistant`.

If step 3 happens first, the service still starts and stays healthy: an unreadable accounts file at the default
path means "email disabled" and the journal shows a WARNING asking to re-run `setup_assistant.sh`. Email turns
on after steps 2 and 4.

## Upgrading to the local-search version

1. `make deploy` (or `deploy.ps1`) with the new `deploy/`; copy it to the root-owned checkout on the Pi too.
2. Run `sudo bash setup_assistant.sh`: it creates `/etc/assistant/search.yml` from the example (search of
   documents stays off; mail and events search works already).
3. Edit it (see "Local search"): `sudoedit /etc/assistant/search.yml`.
4. Re-run `sudo bash setup_assistant.sh` to render the folders into `ReadOnlyPaths=`.
5. `sudo systemctl restart assistant`.

## Email accounts

The accounts live in `/etc/assistant/email-accounts.yml` (`root:assistant`, mode 640; the deploy user cannot
read it). Always use an app password, never the main one. With `accounts: []` email is off.

1. **Gmail**: enable 2-Step Verification on the Google account, then create an app password at Google Account,
   Security, 2-Step Verification, App passwords. If Gmail still shows the setting, check that IMAP access is
   enabled (Forwarding and POP/IMAP). Use `host: imap.gmail.com`, `user`: the full address, `password`: the
   16-character app password.
2. **iCloud**: at account.apple.com, Sign-In and Security, App-Specific Passwords, create one. Use
   `host: imap.mail.me.com`, `provider: imap`, `user`: usually the name part of the address (`yo`, not
   `yo@icloud.com`; if login fails try the full address), `archive_folder: Archive`.
3. **Other IMAP**: `provider: imap`, port 993 with implicit TLS only; the server must support IDLE (and MOVE
   for the archive and move actions).
4. **Apply**: `sudoedit /etc/assistant/email-accounts.yml`, then `sudo systemctl restart assistant`. Check
   `GET /api/v1/email/status` (state `connected`) or `journalctl -u assistant -n 50`. A file with an error
   makes the service refuse to start; the journal names the file, account and field.
5. **Lists**: `PUT /api/v1/lists/vip`, `/muted` and `/patterns` with `{"values": [...]}`:

   | List | Values | Matching |
   |---|---|---|
   | `vip` | sender addresses, e.g. `ana@example.com` | case-insensitive exact match on the sender address |
   | `muted` | domains, e.g. `promo.example.com` (a leading `@` or `.` is ignored), or exact addresses, e.g. `ana@ruiz.es` | sender domain equals the domain or is a subdomain of it; an address matches only that sender |
   | `patterns` | regexes (case-insensitive search, used as written) | on `"<from_name> <<from_addr>>"` and on the subject |
6. **Default rules on an existing Pi** (the rules dir is not empty, so nothing is seeded):
   `sudo install -o assistant -g assistant -m 600 /opt/assistant/rules.example/correo-*.yml /var/lib/assistant/rules/`
   (the watcher loads them live, all in dry run).
7. **Dry run workflow**: leave the rules in dry run for a few days and read `GET /api/v1/runs?rule=<id>`. The
   daily digest stays empty while `correo-resumen-anadir` is in dry run. Switch a rule to live with
   `dry_run: false` in its file (or `PUT /api/v1/rules/{id}` with the edited YAML);
   `POST /api/v1/rules/{id}/toggle` changes `enabled`, not `dry_run`.
8. **Backups and restore**: the accounts file is NOT in the encrypted backup (it holds secrets). After a restore
   on a new SD card, recreate it from your notes and new app passwords.

## Calendar (Google)

Read-only sync of Google Calendar. The settings live in `/etc/assistant/calendar.yml` (`root:assistant`, mode 640;
created from the example by `setup_assistant.sh`). A missing or fully commented file means the calendar is off.

1. **Google Cloud project** (once, in a browser on the PC): at console.cloud.google.com create a project (e.g.
   `asistente`); APIs & Services, Library: enable **Google Calendar API**.
2. **OAuth consent screen** (Google Auth Platform): user type **External**, app name and support email, add the
   scope `.../auth/calendar.readonly` under Data access, and add yourself as a test user while setting it up.
   Then, under Audience, **Publish app** so the publishing status is **In production**. **Important:** in
   "Testing" status Google expires refresh tokens after 7 days and the sync would break every week. The app
   stays unverified; that is fine for personal use: during consent Google shows "Google hasn't verified this
   app", choose Advanced, then "Go to asistente (unsafe)".
3. **OAuth client**: Clients, Create client, application type **Desktop app**; download the JSON
   (`client_secret_....json`). Keep it on the PC, outside the repository.
4. **Authorize on the PC**: `cd backend && .venv/Scripts/python -m app.cli calendar-auth --client-secret
   <path to the JSON>` (`bin/` on Linux; no `ASSISTANT_*` variables needed). Approve read-only access in the
   browser that opens (or open the printed URL). The command prints a YAML block.
5. **Apply on the Pi**: `sudoedit /etc/assistant/calendar.yml`, paste the block, edit `working_hours` (days
   `mon`..`sun`, ranges `HH:MM-HH:MM` separated by commas; a missing day is non-working) and `calendar_ids`
   (`primary` is the main calendar; other ids are in Google Calendar, Settings, the calendar, "Integrate
   calendar", Calendar ID). Then `sudo systemctl restart assistant`. Check `GET /api/v1/calendar/status`
   (`enabled: true`, `last_success_at` set, `last_error: null`) or `journalctl -u assistant -n 50`
   (`calendar sync ok`). A file with an error makes the service refuse to start; the journal names the file and
   key (never the secret).
6. **Existing Pi**: copy the new `deploy/` to the root-owned checkout and re-run `sudo bash setup_assistant.sh`
   to create `/etc/assistant/calendar.yml` from the example (calendar disabled until filled), then
   `make deploy`. Either order works: a missing file only means "calendar disabled".
7. **Default rules on an existing Pi** (the rules dir is not empty, so nothing is seeded):
   `sudo install -o assistant -g assistant -m 600 /opt/assistant/rules.example/calendario-*.yml /var/lib/assistant/rules/`
   (the watcher loads them live, both in dry run).
8. **Dry run workflow**: read `GET /api/v1/runs?rule=calendario-resumen-manana` and `?rule=calendario-reunion`
   for a few days, then set `dry_run: false` in each file.
9. **Custom lead times**: a rule with `when: {calendar.event_starting: {minutes_before: 30}}` (1..120) and any
   `if` on the event data (`title`, `location`, `attendees`, `calendar_id`...).
10. **"Calendario: acceso denegado" alert**: the refresh token was revoked or expired (password change, access
    removed at myaccount.google.com/permissions, or the app left in "Testing"). Repeat step 4, replace the three
    secret lines on the Pi, restart. A "sincronización restablecida" notice follows.
11. **Backups and restore**: `calendar.yml` is NOT in the encrypted backup (secrets); the `events` table is.
    After a restore on a new SD card, repeat steps 4-5.
12. **Turning it off**: comment out the file's content (or delete the file) and restart; revoke the access at
    myaccount.google.com/permissions if it is not coming back.

## Local search

Full-text search over documents (md, txt, pdf, docx) in folders you choose, plus your mail and events. The
settings live in `/etc/assistant/search.yml` (`root:assistant`, mode 640; created from the example by
`setup_assistant.sh`). A missing or fully commented file means document search is off.

1. **Choose folders outside `/home`** (e.g. `/srv/docs/<name>` on the SD card, or a USB disk under
   `/mnt/usb`). The files may be owned by the deploy user; `assistant` only needs read access:
   `sudo chgrp -R assistant /srv/docs && sudo chmod -R g+rX /srv/docs` (or world-readable). Never point
   it at `/home`; to keep notes edited from the PC, sync them into the folder (e.g. `rsync`).
2. **Edit** `sudoedit /etc/assistant/search.yml`: uncomment `folders:` and add one entry per folder.
3. **Re-render the sandbox**: copy `deploy/` to the root-owned checkout and run `sudo bash
   setup_assistant.sh` (adds the folders to `ReadOnlyPaths=`, warns about unreadable or missing ones),
   then `sudo systemctl restart assistant`. A file with an error makes the service refuse to start; the
   journal names the file and key.
4. **First index**: happens in the next night window (`night_cron`, 02:30 by default). To start it now:
   `sudo assistant-cli search-reindex --now` (heavy: niced, but avoid doing it during finance-app jobs).
   Follow it with `sudo assistant-cli search-status` or `GET /api/v1/search/status`.
5. **Mail and events** are indexed automatically within 5 minutes of the first start; no setup.
6. **Searching**: `GET /api/v1/search?q=...` with the phone token; syntax: words (prefix, accents and
   case ignored; words of 1-2 letters match exactly), `"exact phrase"`, `-excluded`. Open a document
   with the hit's `url`: a link signed for your device, valid 15 minutes, that a browser or another app
   can open without the token (search again when it expires; restarting the service also expires it).
7. **Voice/rule search**: copy the example `sudo install -o assistant -g assistant -m 600
   /opt/assistant/rules.example/search-voice.yml /var/lib/assistant/rules/` (existing Pi: the rules dir
   is not seeded again). The phone posts `{"type": "voice.search", "data": {"q": "<text>"}}` as an event;
   read `GET /api/v1/runs?rule=search-voice`, then set `dry_run: false`.
8. **Unplugged disk**: its documents stay in the index (findable, not downloadable) until it is back; the
   watcher picks the folder up again within 5 minutes of mounting. Restart the service after mounting if
   you want the `ReadOnlyPaths=` bind applied to the new mount.
9. **Backups and restore**: `search.db` is NOT in the backup. After a restore, `sudo rm -f
   /var/lib/assistant/search.db*` (optional) and restart: mail/events return within 5 minutes, documents
   at the next night run or with `search-reindex --now`.
10. **Turning it off**: comment out `folders:` and restart (mail/event search keeps working); delete
    `search.db*` to free the space.

## Phone signals (context and voice)

The phone reports Wi-Fi, location and alarm events; rules switch the mode (casa, trabajo, no-molestar) and
a voice command ("qué tengo mañana") runs actions and answers on the phone. No new package, secret,
env var or unit setting.

1. **Upgrading**: deploy. On restart `context.yml` and `commands.yml` appear in `/var/lib/assistant/rules/`
   (seeded, owner `assistant`, included in the backup with `rules/`). Edit
   `sudo -u assistant nano /var/lib/assistant/rules/context.yml`: real SSIDs, places and modes. Check
   `GET /api/v1/context` (`config.error` must be null) and `GET /api/v1/voice/commands`.
   A side file deleted while the service runs is not seeded again until the next restart, and its feature
   stays off (empty) in the meantime.
2. **Example rules** (the rules dir is not seeded again): copy the `contexto-*.yml` you want, e.g.
   `sudo install -o assistant -g assistant -m 600 /opt/assistant/rules.example/contexto-*.yml
   /var/lib/assistant/rules/`. Watch `GET /api/v1/runs?rule=contexto-noche`, then set `dry_run: false`.
   If you use `contexto-alarma`, disable `calendario-resumen-manana` (two summaries otherwise).
3. **Tasker** (`tailscale serve` adds the `Tailscale-User-Login` header; Tasker only sends
   `Authorization: Bearer <token>` from `assistant-cli pair` and `Content-Type: application/json` to
   `https://<pi>.<tailnet>.ts.net:8443`):

   | Tasker profile | Body of `POST /api/v1/events` |
   |---|---|
   | State Wifi Connected (any SSID) | `{"type":"context.wifi_connected","data":{"ssid":"<SSID variable>"}}` |
   | Location enter "oficina" | `{"type":"context.geofence_enter","data":{"place":"oficina"}}` |
   | Location exit "oficina" | `{"type":"context.geofence_exit","data":{"place":"oficina"}}` |
   | Event "Alarm Done" | `{"type":"context.alarm_dismissed","data":{}}` |

   The SSID variable name depends on the Tasker version (check the variables of the Wifi Connected
   state). Voice task:

   ```
   [Widget / Assistant shortcut] -> Task "Asistente"
     1. Get Voice                         -> %VOICE   (Android dictation, es-ES)
     2. HTTP Request  POST https://<pi>:8443/api/v1/voice
                      Headers: Authorization: Bearer <token>
                               Content-Type: application/json
                      Body:    {"text":"%VOICE"}          Timeout: 30 s
     3. If %http_response_code = 200
          Flash / Popup  %http_data.answer.title  +  %http_data.answer.body
        Else
          Flash "Asistente no disponible (%http_response_code)"
   ```

   The popup shows the answer, e.g. "Agenda del martes 15 de diciembre", the meetings and the free slots.
   A `"` in the dictated text breaks the JSON body; dictation rarely produces one, and the request then
   fails with 422 (shown by the Else branch).
4. **Adding a command**: edit `commands.yml`, save, call `GET /api/v1/voice/commands`; an error keeps the
   previous commands working. Remember: the whole phrase must match, the first match wins and every
   example must match its own pattern.
5. **Modes and notifications**: below the mode's `min_priority` nothing reaches ntfy (the app's WebSocket
   still gets it, marked `suppressed`); use `priority: high` or `bypass_mode: true` in a `notify` that
   must always ring; system alerts always ring. Expiries are silent (no `context.changed`), and two rules
   on `context.changed` that set each other's mode can loop.

## Android app (Secre)

The app replaces the Tasker profiles and the Tasker voice task. It needs no new Pi package, secret or setting.

1. **Prerequisites**: the Tailscale app connected to the tailnet with the allowed login, and the ntfy app
   subscribed as today (push notifications stay on ntfy). Android 14 or later.
2. **Build** (on the PC, JDK 17+ and the Android SDK via `ANDROID_HOME` or `mobile/local.properties`): create the
   signing key once, outside the repo, and back it up (updates must be signed with the same key):
   `keytool -genkeypair -v -keystore ~/secre-release.jks -alias secre -keyalg RSA -keysize 4096 -validity 10000`.
   Give it to the build with `SECRE_KEYSTORE` (path), `SECRE_KEYSTORE_PASSWORD`, `SECRE_KEY_ALIAS`,
   `SECRE_KEY_PASSWORD`, or copy `mobile/keystore.properties.example` to the git-ignored
   `mobile/keystore.properties` (env wins). Then `make apk` runs the JVM tests and writes
   `mobile/dist/secre-X.Y.Z.apk` and prints its SHA-256; without signing it fails and builds nothing.
3. **Install**: `adb install -r mobile/dist/secre-X.Y.Z.apk`, or copy the file to the phone and allow
   "Instalar apps desconocidas" for the file manager.
4. **Pair**: `sudo assistant-cli pair --name <phone>` on the Pi, then "Escanear código QR" in the app (or type the
   code by hand).
5. **Permission checklist** (Ajustes shows each item with a button): location "Permitir siempre" (geofences),
   microphone, battery exemption ("Sin restricciones"), and the Spanish on-device speech model.
6. **Geofences**: one per place listed in `places` of `context.yml` (`casa`, `oficina`...): in Ajustes create it
   from the current location, using the exact place name. Coordinates stay on the phone. The app reports Wi-Fi
   connections (the SSID needs location permission; `<unknown ssid>` is never sent), geofence enter/exit and
   alarm dismissals while closed, and replays what it could not send (up to 12 h) when Tailscale is back.
7. **Updates**: install the new APK over the old one, signed with the same key (otherwise uninstall and
   pair again). After an update, reboot or force-stop Android may not deliver signals until the app is opened
   once; a force-stop also cancels its geofences until then.
8. **Tasker**: once the app works, turn off the Tasker profiles from "Phone signals" above (otherwise each
   signal arrives twice).

## API notes: WebSocket `changed` (public contract)

Besides `notification` messages, authenticated sockets on `/ws` receive
`{"type": "changed", "ts": "2026-12-16T07:12:06Z", "topics": ["inbox", "runs"]}` when server state changes.
`topics` is a sorted subset of `inbox`, `calendar`, `rules`, `runs`, `context`, `lists`; the server coalesces
changes into at most one message per second. Clients must treat it as a hint to re-fetch what they show,
never as data, and must ignore unknown `type`s and topics. Close codes and the auth handshake are unchanged.
Related read endpoints: `GET /api/v1/calendar/next`, `GET /api/v1/runs?status=ok,error,dry_run`, `last_run`
in `GET /api/v1/rules`, and `networks`, `places`, `override_max_hours` in `GET /api/v1/context`.

## Deploying

`bash deploy/deploy.sh <pi-host>` (Linux/macOS/Git Bash; `SKIP_CHECKS=1` skips lint and tests) or
`.\deploy\deploy.ps1 -PiHost <pi-host> [-SkipChecks]` (Windows PowerShell). It uploads to
`/opt/assistant/.deploy-staging` while the assistant keeps running, then runs `remote_deploy.sh`: stop, install
files, pip, snapshot to `/var/lib/assistant/pre-deploy.db`, migrate, start, health poll (30 s). Every step is
idempotent: if a deploy is interrupted (for example by a reboot) just repeat it. On failure the script prints
whether the service is stopped or unhealthy, with the journal command and the snapshot path.

## Restore

The email accounts file is not part of the backup: see "Email accounts", item 8.
The calendar file is not part of the backup either: see "Calendar (Google)", item 11.
The search file (`/etc/assistant/search.yml`) is not part of the backup either: keep a copy of it.
The search index (`search.db`) is not either; it is rebuilt: see "Local search", item 9.

1. Stop the service: `sudo systemctl stop assistant`.
2. Restore the files. From a backup, decrypt it on the PC in an empty directory:
   `age -d -i assistant-backup.key assistant-<ts>.tar.age | tar x` (it holds `assistant.db` and `rules/`).
   Copy `assistant.db` (or the `pre-deploy.db` snapshot) over `/var/lib/assistant/assistant.db`, owner
   `assistant`, mode 600, copy `rules/` into `/var/lib/assistant/` (owner `assistant`), and remove any
   `assistant.db-wal` / `assistant.db-shm` next to the database.
3. `sudo assistant-cli migrate`, then `sudo systemctl start assistant` and
   `curl -fsS http://127.0.0.1:8001/api/health`.

## Updating ntfy

ntfy comes from its official apt repository and is never upgraded automatically by setup. Update it by hand:
`sudo apt-get install --only-upgrade ntfy`, then `sudo systemctl restart ntfy`.

## Rollback of the sandbox

`sudo rm /etc/systemd/system/assistant.service.d/hardening.conf && sudo systemctl daemon-reload && sudo systemctl restart assistant`.
Check the sandbox score with `systemd-analyze security assistant.service` (target 4.0 or lower).

## Reboot

Both units are enabled, `tailscale serve` persists in tailscaled's state, and the backup mount uses `nofail`.
After a reboot at any moment the service comes back by itself.
