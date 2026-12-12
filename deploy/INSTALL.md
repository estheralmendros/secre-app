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
   | `muted` | domains, e.g. `promo.example.com` (a leading `@` or `.` is ignored) | sender domain equals the domain or is a subdomain of it |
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

## Deploying

`bash deploy/deploy.sh <pi-host>` (Linux/macOS/Git Bash; `SKIP_CHECKS=1` skips lint and tests) or
`.\deploy\deploy.ps1 -PiHost <pi-host> [-SkipChecks]` (Windows PowerShell). It uploads to
`/opt/assistant/.deploy-staging` while the assistant keeps running, then runs `remote_deploy.sh`: stop, install
files, pip, snapshot to `/var/lib/assistant/pre-deploy.db`, migrate, start, health poll (30 s). Every step is
idempotent: if a deploy is interrupted (for example by a reboot) just repeat it. On failure the script prints
whether the service is stopped or unhealthy, with the journal command and the snapshot path.

## Restore

The email accounts file is not part of the backup: see "Email accounts", item 8.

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
