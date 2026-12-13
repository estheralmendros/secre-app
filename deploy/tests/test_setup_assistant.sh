#!/usr/bin/env bash
# Tests for deploy/setup_assistant.sh with fake apt-get, systemctl, tailscale, ntfy, useradd, visudo, install,
# ... on PATH and a fake root tree (ASSISTANT_SETUP_ROOT).   bash deploy/tests/test_setup_assistant.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DEPLOY="$(cd "$HERE/.." && pwd)"
SCRIPT="$DEPLOY/setup_assistant.sh"
WORK="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$WORK"' EXIT
FAKEBIN="$WORK/bin"
R="$WORK/root"
STATE="$WORK/state"
CALLS="$WORK/calls"
mkdir -p "$FAKEBIN"
export CALLS STATE R
REAL_PY="$(command -v python || command -v python3)"
REAL_CHMOD="$(command -v chmod)"   # resolved before any PATH change; the recording fake below execs it
export REAL_PY REAL_CHMOD

fake() {   # fake <name> <body>: records "<name> <args>" in $CALLS, then runs the body
  printf '#!/usr/bin/env bash\necho "%s $*" >> "$CALLS"\n%s\n' "$1" "$2" > "$FAKEBIN/$1"
  chmod +x "$FAKEBIN/$1"
}
quiet() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "$FAKEBIN/$1"; chmod +x "$FAKEBIN/$1"; }   # not recorded

quiet id 'case "$1" in
  -u) echo 0 ;;
  -gn) echo deploygrp ;;
  pi) exit 0 ;;
  assistant) [ -e "$STATE/assistant_user" ] ;;
  ntfy) exit 0 ;;
  *) exit 1 ;;
esac'
quiet python3 'if [ "$1" = "--version" ]; then echo "Python ${FAKE_PYVER:-3.11.2}"; else exec "$REAL_PY" "$@"; fi'
fake useradd 'touch "$STATE/assistant_user"'
fake apt-get 'case "$*" in
  *"install"*ntfy*) [ -e "$R/etc/ntfy/server.yml" ] && echo "server.yml present at install" >> "$CALLS"; touch "$STATE/ntfy_pkg" ;;
  *"install"*python3-venv*) touch "$STATE/base_pkgs" ;;
esac'
quiet dpkg 'case "$1" in --print-architecture) echo arm64 ;; -s) shift; for p in "$@"; do case "$p" in ntfy) [ -e "$STATE/ntfy_pkg" ] || exit 1 ;; *) [ -e "$STATE/base_pkgs" ] || exit 1 ;; esac; done ;; esac'
# Per-unit enabled state ($STATE/enabled_<unit>) and ntfy running state ($STATE/ntfy_running).
fake systemctl 'now=0; units=()
for a in "$@"; do case "$a" in --now) now=1 ;; --quiet|-*) ;; *) units+=("$a") ;; esac; done
verb="${units[0]:-}"; units=("${units[@]:1}")
case "$verb" in
  enable) for u in "${units[@]}"; do touch "$STATE/enabled_$u"; if [ "$now" = 1 ] && [ "$u" = ntfy ]; then touch "$STATE/ntfy_running"; fi; done ;;
  is-enabled) for u in "${units[@]}"; do [ -e "$STATE/enabled_$u" ] || exit 1; done ;;
  is-active) for u in "${units[@]}"; do if [ "$u" != ntfy ] || [ ! -e "$STATE/ntfy_running" ]; then exit 3; fi; done ;;
  start|restart) for u in "${units[@]}"; do if [ "$u" = ntfy ]; then touch "$STATE/ntfy_running"; fi; done ;;
  stop) for u in "${units[@]}"; do if [ "$u" = ntfy ]; then rm -f "$STATE/ntfy_running"; fi; done ;;
esac
exit 0'
fake tailscale 'case "$1 $2" in
  "status --json") cat "$STATE/ts.json" ;;
  "serve status") cat "$STATE/serve" 2>/dev/null ;;
  "serve --bg") echo "proxy ${4:-$3}" >> "$STATE/serve" ;;
esac'
fake ntfy 'case "$1 $2" in
  "user list") [ -e "$STATE/ntfy_user" ] && echo "user assistant (role: user, tier: none)"; exit 0 ;;
  "user add") [ -n "${NTFY_PASSWORD:-}" ] && echo "password given" >> "$CALLS"; touch "$STATE/ntfy_user" ;;
  "token add") echo "token tk_abc123xyz created for user assistant, never expires" ;;
esac'
fake visudo '[ "${FAKE_VISUDO:-ok}" = ok ]'
# The real install without -o/-g/-m (the fake root tree is owned by the test user); records the full argv.
printf '#!/usr/bin/env bash\necho "install $*" >> "$CALLS"\nargs=()\nwhile [ $# -gt 0 ]; do case "$1" in -o|-g|-m) shift 2 ;; *) args+=("$1"); shift ;; esac; done\nexec /usr/bin/install "${args[@]}"\n' > "$FAKEBIN/install"
chmod +x "$FAKEBIN/install"
fake chown 'exit 0'
fake chmod 'exec "$REAL_CHMOD" "$@"'
fake ln 'exit 0'
# sudo -u <user> python3 -m venv <dir>: create a fake venv
fake sudo 'if [ "$1" = -u ] && [ "$3" = python3 ]; then mkdir -p "$6/bin"; echo "#!/bin/sh" > "$6/bin/python"; chmod +x "$6/bin/python"; fi'
quiet curl 'out=""; while [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done; [ -n "$out" ] && echo KEY > "$out"; exit 0'
# A listener exists only while the fake ntfy service is running (package install does NOT start it).
quiet ss '[ -e "$STATE/ntfy_running" ] || exit 0
if [ -n "${FAKE_NTFY_PUBLIC:-}" ]; then echo "LISTEN 0 100 0.0.0.0:8002 0.0.0.0:*"; else echo "LISTEN 0 100 127.0.0.1:8002 0.0.0.0:*"; fi'
# findmnt -n -o TARGET --target <path>: fails on a missing path (like the real one); /mnt/usb for paths under it.
fake findmnt 'p="$5"; [ -e "$p" ] || exit 1
case "$p" in *mnt/usb*) echo /mnt/usb ;; */mnt/backup*) echo "$MNT" ;; *) echo / ;; esac'
quiet systemd-escape 'case "${!#}" in /mnt/usb) echo "mnt-usb.mount" ;; *) echo "mnt-backup.mount" ;; esac'
# runuser -u assistant -- test -r <p> -a -x <p>: unreadable when FAKE_UNREADABLE is set.
fake runuser '[ -z "${FAKE_UNREADABLE:-}" ]'
# stat -c '%U:%G %a' <path> reports the owner/mode of /etc/assistant ($FAKE_ETC_STAT); stat -c %d <path> the device.
quiet stat 'if [ "$2" = "%U:%G %a" ]; then echo "${FAKE_ETC_STAT:-root:assistant 750}"; exit 0; fi
p="$3"; if [ "${p#"$R"}" = /var/lib/assistant ] || [ -n "${FAKE_SAME_FS:-}" ]; then echo 1; else echo 2; fi'

TS_JSON='{"BackendState":"Running","Self":{"DNSName":"pi.tail1234.ts.net.","UserID":42},"User":{"42":{"LoginName":"esther@example.com"}}}'
TS_TAGGED='{"BackendState":"Running","Self":{"DNSName":"pi.tail1234.ts.net.","UserID":7,"Tags":["tag:server"]},"User":{"7":{"LoginName":"tagged-devices"}}}'

PASS=0
FAIL=0
NAME=""
OUT=""
RC=0

reset_env() {
  rm -rf "$R" "$STATE" "$CALLS"
  mkdir -p "$R/etc" "$STATE" "$WORK/mnt/backup"
  : > "$CALLS"
  printf 'PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\nVERSION_CODENAME=bookworm\nID=debian\n' > "$R/etc/os-release"
  printf '%s' "$TS_JSON" > "$STATE/ts.json"
  unset FAKE_PYVER FAKE_VISUDO FAKE_NTFY_PUBLIC FAKE_SAME_FS FAKE_ETC_STAT FAKE_UNREADABLE ASSISTANT_LOGINS SUDO_USER
  export DEPLOY_USER=pi MNT="$WORK/mnt"
}
run() {   # run: stdout+stderr in $OUT, exit code in $RC
  OUT="$(PATH="$FAKEBIN:/usr/bin:/bin" ASSISTANT_SETUP_ROOT="$R" bash "$SCRIPT" 2>&1)"
  RC=$?
}
tree_hash() { (cd "$R" && find . -type f | sort | xargs md5sum | md5sum); }
called() { grep -qxF "$1" "$CALLS"; }
envfile="$R/etc/assistant/assistant.env"
set_env() { sed -i "s|^$1=.*|$1=$2|" "$envfile"; }
failed() { echo "FAIL  $NAME: $*"; echo "$OUT" | sed 's/^/      /'; FAIL=$((FAIL + 1)); }
check() { if ! eval "$1"; then failed "$1"; return 1; fi; }
t() { NAME="$1"; reset_env; }
done_t() { echo "ok    $NAME"; PASS=$((PASS + 1)); }

t "refuses without DEPLOY_USER/SUDO_USER, with root, or with an unknown account, before changing anything"
unset DEPLOY_USER
run
check '[ "$RC" = 1 ]' && check '[ ! -s "$CALLS" ]' && check '[ -z "$(ls -A "$R")" ] || [ "$(ls "$R")" = etc ]' &&
{ export DEPLOY_USER=root; run; check '[ "$RC" = 1 ]'; } && { export DEPLOY_USER=ghost; run; check '[ "$RC" = 1 ]'; } &&
check '! grep -q "^apt-get" "$CALLS"' && done_t

t "refuses on a wrong Python or OS"
export FAKE_PYVER=3.9.2
run
check '[ "$RC" = 1 ]' && check '! grep -q "^apt-get" "$CALLS"' &&
{ unset FAKE_PYVER; sed -i 's/bookworm/bullseye/' "$R/etc/os-release"; run; check '[ "$RC" = 1 ]'; } && done_t

t "first run: env filled from tailscale, ntfy base-url, ownership, sudoers, serve, ntfy account"
run
check '[ "$RC" = 0 ]' &&
check 'grep -qx "ASSISTANT_PUBLIC_URL=https://pi.tail1234.ts.net:8443" "$envfile"' &&
check 'grep -qx "ASSISTANT_TAILSCALE_LOGINS=esther@example.com" "$envfile"' &&
check 'grep -qx "ASSISTANT_NTFY_TOKEN=tk_abc123xyz" "$envfile"' &&
check 'grep -qx "base-url: https://pi.tail1234.ts.net:8444" "$R/etc/ntfy/server.yml"' &&
check 'grep -qx "listen-http: 127.0.0.1:8002" "$R/etc/ntfy/server.yml"' &&
check 'called "server.yml present at install"' &&
check 'called "apt-get install -y --no-upgrade --no-install-recommends python3-venv age curl"' &&
check 'called "useradd --system --home-dir /var/lib/assistant --no-create-home --shell /usr/sbin/nologin assistant"' &&
check 'called "sudo -u pi python3 -m venv $R/opt/assistant/venv"' &&
check 'called "chown -R pi:deploygrp $R/opt/assistant"' &&
check 'called "ntfy access assistant asistente write-only"' &&
check 'called "password given"' && check '! grep -q "NTFY_PASSWORD" <<<"$OUT"' &&
check 'called "tailscale serve --bg --https=8443 http://127.0.0.1:8001"' &&
check 'called "tailscale serve --bg --https=8444 http://127.0.0.1:8002"' &&
check '[ -e "$STATE/enabled_assistant" ] && [ -e "$STATE/enabled_ntfy" ]' &&
check 'called "systemctl enable --now ntfy"' &&
check 'called "systemctl daemon-reload"' &&
check 'grep -q "https://pi.tail1234.ts.net:8443" <<<"$OUT"' &&
check 'grep -q "ntfy user add" <<<"$OUT" && grep -q "read-only" <<<"$OUT"' &&
check '! grep -q "tk_abc123xyz" <<<"$OUT"' && done_t

t "regression: assistant is enabled even when ntfy is already enabled (is-enabled is per unit)"
touch "$STATE/enabled_ntfy"
run
check '[ "$RC" = 0 ]' && check '[ -e "$STATE/enabled_assistant" ]' && done_t

t "regression: ntfy is started after a fresh install, and restarted when only server.yml changed"
run
check '[ "$RC" = 0 ]' && check '[ -e "$STATE/ntfy_running" ]' &&
{ echo "# stale" >> "$R/etc/ntfy/server.yml"; : > "$CALLS"; run; check '[ "$RC" = 0 ]' && check 'called "systemctl restart ntfy"'; } &&
{ rm -f "$STATE/ntfy_running"; : > "$CALLS"; run; check '[ "$RC" = 0 ]' && check '[ -e "$STATE/ntfy_running" ]'; } && done_t

t "regression: restart ntfy when REFRESH and YML_CHANGED are both set (no elif)"
run
rm -f "$R/etc/apt/sources.list.d/ntfy.list"; echo "# stale" >> "$R/etc/ntfy/server.yml"; : > "$CALLS"
run
check '[ "$RC" = 0 ]' && check 'called "systemctl restart ntfy"' && done_t

t "ntfy user.db is handed to the ntfy service user when it exists"
mkdir -p "$R/var/lib/ntfy"; : > "$R/var/lib/ntfy/user.db"
run
check '[ "$RC" = 0 ]' && check 'called "chown ntfy:ntfy $R/var/lib/ntfy/user.db"' && done_t

t "sudoers: exact spec text, validated with visudo -cf before it is installed (mode 440)"
run
SUDOERS="$R/etc/sudoers.d/assistant-deploy"
check '[ "$RC" = 0 ]' &&
check 'grep -qxF "pi ALL=(root) NOPASSWD: /usr/bin/systemctl stop assistant, /usr/bin/systemctl start assistant, /usr/bin/systemctl restart assistant, /usr/bin/journalctl -u assistant -n 50 --no-pager, /usr/local/bin/assistant-cli" "$SUDOERS"' &&
check 'grep -q "^visudo -cf " "$CALLS"' &&
check '[ "$(grep -n "^visudo -cf" "$CALLS" | cut -d: -f1)" -lt "$(grep -n "^install .*sudoers.d/assistant-deploy" "$CALLS" | cut -d: -f1)" ]' &&
check 'grep -q "^install -o root -g root -m 440 .* $SUDOERS$" "$CALLS"' && done_t

t "an invalid sudoers file is never installed"
export FAKE_VISUDO=bad
run
check '[ "$RC" != 0 ]' && check '[ ! -e "$R/etc/sudoers.d/assistant-deploy" ]' && done_t

t "assistant-cli is COPIED with install -o root -g root -m 755, never linked"
run
check 'called "install -o root -g root -m 755 $DEPLOY/assistant-cli.sh $R/usr/local/bin/assistant-cli"' &&
check '! grep -q "^ln " "$CALLS"' && check '[ -f "$R/usr/local/bin/assistant-cli" ] && [ ! -L "$R/usr/local/bin/assistant-cli" ]' && done_t

t "second run: only 'already done', no file changes, no ntfy user/token creation, no second install of the CLI"
run
h1="$(tree_hash)"
: > "$CALLS"
run
h2="$(tree_hash)"
check '[ "$RC" = 0 ]' && check '[ "$h1" = "$h2" ]' &&
check '! grep -q "^ntfy user add" "$CALLS"' && check '! grep -q "^ntfy token add" "$CALLS"' &&
check '! grep -q "^useradd" "$CALLS"' && check '! grep -q "^tailscale serve --bg" "$CALLS"' &&
check '! grep -q "assistant-cli.sh" "$CALLS"' &&
check '! grep -qE "^  \+" <<<"$OUT"' && check '[ "$(grep -c "ok (already done)" <<<"$OUT")" -ge 8 ]' && done_t

t "email accounts: /etc/assistant is root:assistant 750; the file is created from the example (640) and never printed"
run
check '[ "$RC" = 0 ]' &&
check 'grep -qx "install -d -o root -g assistant -m 750 $R/etc/assistant" "$CALLS"' &&
check 'grep -qx "install -o root -g assistant -m 640 $DEPLOY/email-accounts.yml.example $R/etc/assistant/email-accounts.yml" "$CALLS"' &&
check 'cmp -s "$DEPLOY/email-accounts.yml.example" "$R/etc/assistant/email-accounts.yml"' &&
check 'grep -q "email-accounts.yml created from the example" <<<"$OUT"' &&
check '! grep -qi "password:" <<<"$OUT"' && done_t

t "email accounts: an existing edited file is kept byte-identical, chown/chmod only, step 4 'already done'"
run
printf 'accounts:\n  - name: x\n    password: "S3cr3t-Pa55-XYZ"\n' > "$R/etc/assistant/email-accounts.yml"
before="$(md5sum < "$R/etc/assistant/email-accounts.yml")"
: > "$CALLS"
run
check '[ "$RC" = 0 ]' && check '[ "$before" = "$(md5sum < "$R/etc/assistant/email-accounts.yml")" ]' &&
check 'called "chown root:assistant $R/etc/assistant/email-accounts.yml"' &&
check 'called "chmod 640 $R/etc/assistant/email-accounts.yml"' &&
check '! grep -q "email-accounts.yml.example" "$CALLS"' &&
check '! grep -q "created from the example" <<<"$OUT"' &&
check '! grep -qi "password:\|S3cr3t" <<<"$OUT"' &&
check 'awk "/^==> 4\\/9/{f=1;next} /^==> 5\\/9/{f=0} f" <<<"$OUT" | grep -qx "ok (already done)"' && done_t

t "calendar: the file is created from the example (root:assistant 640) and never printed"
run
check '[ "$RC" = 0 ]' &&
check 'grep -qx "install -o root -g assistant -m 640 $DEPLOY/calendar.yml.example $R/etc/assistant/calendar.yml" "$CALLS"' &&
check 'cmp -s "$DEPLOY/calendar.yml.example" "$R/etc/assistant/calendar.yml"' &&
check 'grep -q "calendar.yml created from the example" <<<"$OUT"' &&
check '! grep -qi "refresh_token" <<<"$OUT"' && done_t

t "calendar: an existing edited file is kept byte-identical, chown/chmod only, never printed"
run
printf 'refresh_token: "rt-S3cr3t-XYZ"\n' > "$R/etc/assistant/calendar.yml"
before="$(md5sum < "$R/etc/assistant/calendar.yml")"
: > "$CALLS"
run
check '[ "$RC" = 0 ]' && check '[ "$before" = "$(md5sum < "$R/etc/assistant/calendar.yml")" ]' &&
check 'called "chown root:assistant $R/etc/assistant/calendar.yml"' &&
check 'called "chmod 640 $R/etc/assistant/calendar.yml"' &&
check '! grep -q "calendar.yml.example" "$CALLS"' &&
check '! grep -q "calendar.yml created" <<<"$OUT"' &&
check '! grep -q "rt-S3cr3t-XYZ" <<<"$OUT"' && done_t

t "calendar: an existing file with a wrong mode (644) is chmod 640 again, content unchanged"
run
printf 'refresh_token: "rt-S3cr3t-XYZ"\n' > "$R/etc/assistant/calendar.yml"
chmod 644 "$R/etc/assistant/calendar.yml"
before="$(md5sum < "$R/etc/assistant/calendar.yml")"
: > "$CALLS"
run
check '[ "$RC" = 0 ]' && check '[ "$before" = "$(md5sum < "$R/etc/assistant/calendar.yml")" ]' &&
check 'called "chmod 640 $R/etc/assistant/calendar.yml"' &&
check '! grep -q "calendar.yml.example" "$CALLS"' &&
check '! grep -q "rt-S3cr3t-XYZ" <<<"$OUT"' && done_t

t "an existing /etc/assistant with another owner/mode (0.1.x: root:root 700) is reported and fixed, only that path"
run
export FAKE_ETC_STAT="root:root 700"
: > "$CALLS"
run
check '[ "$RC" = 0 ]' && check 'grep -qxF "  + /etc/assistant -> root:assistant 750" <<<"$OUT"' &&
check 'grep -qx "install -d -o root -g assistant -m 750 $R/etc/assistant" "$CALLS"' &&
{ unset FAKE_ETC_STAT; run; check '! grep -qF "/etc/assistant -> " <<<"$OUT"'; } && done_t

t "existing env values are kept; ASSISTANT_LOGINS is used when given"
mkdir -p "$R/etc/assistant"
cp "$DEPLOY/assistant.env.example" "$envfile"
set_env ASSISTANT_PUBLIC_URL https://custom.example:8443
export ASSISTANT_LOGINS="a@b.com,c@d.com"
run
check '[ "$RC" = 0 ]' && check 'grep -qx "ASSISTANT_PUBLIC_URL=https://custom.example:8443" "$envfile"' &&
check 'grep -qx "ASSISTANT_TAILSCALE_LOGINS=a@b.com,c@d.com" "$envfile"' && done_t

t "a tagged node without ASSISTANT_LOGINS stops with a Spanish message"
printf '%s' "$TS_TAGGED" > "$STATE/ts.json"
run
check '[ "$RC" != 0 ]' && check 'grep -q "ASSISTANT_LOGINS" <<<"$OUT"' && done_t

t "an existing ASSISTANT_NTFY_TOKEN is never replaced and no token is created"
mkdir -p "$R/etc/assistant"
cp "$DEPLOY/assistant.env.example" "$envfile"
set_env ASSISTANT_NTFY_TOKEN tk_mine
run
check '[ "$RC" = 0 ]' && check 'grep -qx "ASSISTANT_NTFY_TOKEN=tk_mine" "$envfile"' && check '! grep -q "^ntfy token add" "$CALLS"' && done_t

t "ntfy listening on a public address: ntfy is stopped and setup fails"
export FAKE_NTFY_PUBLIC=1
run
check '[ "$RC" != 0 ]' && check 'called "systemctl stop ntfy"' && done_t

t "drop-in without a backup dir: no @BACKUP_RW@, no -path, no After="
run
D="$R/etc/systemd/system/assistant.service.d/hardening.conf"
check '[ "$RC" = 0 ]' && check '! grep -q "@BACKUP_RW@" "$D"' && check 'grep -qx "ReadWritePaths=/var/lib/assistant" "$D"' &&
check '! grep -q "^After=" "$D"' && check 'grep -qx "MemoryMax=150M" "$D"' && done_t

t "drop-in with a backup dir: -<dir> and After=<mount unit>; re-run is stable"
mkdir -p "$R/etc/assistant"
cp "$DEPLOY/assistant.env.example" "$envfile"
set_env ASSISTANT_BACKUP_DIR "$WORK/mnt/backup"
run
D="$R/etc/systemd/system/assistant.service.d/hardening.conf"
check '[ "$RC" = 0 ]' && check 'grep -qxF "ReadWritePaths=/var/lib/assistant -$WORK/mnt/backup" "$D"' &&
check 'grep -qx "After=mnt-backup.mount" "$D"' && check '! grep -q "Requires=" "$D"' &&
{ h1="$(tree_hash)"; run; [ "$h1" = "$(tree_hash)" ]; } && done_t

t "a backup dir under /home, /opt/bank, /var/lib/bank or on the same filesystem is refused"
mkdir -p "$R/etc/assistant"
cp "$DEPLOY/assistant.env.example" "$envfile"
ok=1
for bad in /home/pi/backups /opt/bank/x /var/lib/bank/b; do
  set_env ASSISTANT_BACKUP_DIR "$bad"; run
  [ "$RC" != 0 ] && [ ! -e "$R/etc/systemd/system/assistant.service.d/hardening.conf" ] || { ok=0; failed "$bad accepted"; }
done
set_env ASSISTANT_BACKUP_DIR "$WORK/mnt/backup"; export FAKE_SAME_FS=1; run
[ "$RC" != 0 ] || { ok=0; failed "same filesystem accepted"; }
[ "$ok" = 1 ] && done_t

t "a quoted backup dir is accepted; a path with a space or & is refused"
mkdir -p "$R/etc/assistant"
cp "$DEPLOY/assistant.env.example" "$envfile"
set_env ASSISTANT_BACKUP_DIR "\"$WORK/mnt/backup\""
run
D="$R/etc/systemd/system/assistant.service.d/hardening.conf"
check '[ "$RC" = 0 ]' && check 'grep -qxF "ReadWritePaths=/var/lib/assistant -$WORK/mnt/backup" "$D"' &&
{ set_env ASSISTANT_BACKUP_DIR "/mnt/a\&b c"; run; check '[ "$RC" != 0 ]'; } && done_t

t "search.yml: created from the example (root:assistant 640, identical); no ReadOnlyPaths line in the drop-in"
run
D="$R/etc/systemd/system/assistant.service.d/hardening.conf"
check '[ "$RC" = 0 ]' &&
check 'grep -qx "install -o root -g assistant -m 640 $DEPLOY/search.yml.example $R/etc/assistant/search.yml" "$CALLS"' &&
check 'cmp -s "$DEPLOY/search.yml.example" "$R/etc/assistant/search.yml"' &&
check 'grep -q "search.yml created from the example" <<<"$OUT"' &&
check 'grep -q "^==> 4/9 .*search.yml" <<<"$OUT"' &&
check '! grep -q "ReadOnlyPaths=" "$D"' && check '! grep -q "@SEARCH_RO@" "$D"' && check '! grep -q "^After=" "$D"' &&
check 'grep -q "search.yml (b" <<<"$OUT"' && done_t

search_yml() { mkdir -p "$R/etc/assistant"; printf '%s\n' "$@" > "$R/etc/assistant/search.yml"; }
two_folders() {
  mkdir -p "$R/srv/docs/notas" "$R/mnt/usb/trabajo"
  search_yml "folders:" "  - name: notas" "    path: /srv/docs/notas" "    ignore: [\"*.tmp\"]" \
    "  - name: trabajo" "    path: \"/mnt/usb/trabajo\"   # usb"
}

t "search folders: ReadOnlyPaths=-<p1> -<p2> and After=<mount unit>; re-run is stable"
two_folders
run
D="$R/etc/systemd/system/assistant.service.d/hardening.conf"
check '[ "$RC" = 0 ]' && check '[ "$(grep -c "^ReadOnlyPaths=" "$D")" = 1 ]' &&
check 'grep -qxF "ReadOnlyPaths=-/srv/docs/notas -/mnt/usb/trabajo" "$D"' &&
check 'grep -qx "After=mnt-usb.mount" "$D"' && check '[ "$(grep -c "^After=" "$D")" = 1 ]' &&
check 'grep -qx "ReadWritePaths=/var/lib/assistant" "$D"' &&
{ h1="$(tree_hash)"; run; [ "$h1" = "$(tree_hash)" ]; } && done_t

t "search folders + backup dir: one [Unit] section with both After= lines, both path lines (single render)"
two_folders
mkdir -p "$R/etc/assistant"; cp "$DEPLOY/assistant.env.example" "$envfile"
set_env ASSISTANT_BACKUP_DIR "$WORK/mnt/backup"
run
D="$R/etc/systemd/system/assistant.service.d/hardening.conf"
check '[ "$RC" = 0 ]' && check 'grep -qxF "ReadWritePaths=/var/lib/assistant -$WORK/mnt/backup" "$D"' &&
check 'grep -qxF "ReadOnlyPaths=-/srv/docs/notas -/mnt/usb/trabajo" "$D"' &&
check '[ "$(grep -c "^\[Unit\]" "$D")" = 1 ]' &&
check 'grep -qx "After=mnt-backup.mount" "$D"' && check 'grep -qx "After=mnt-usb.mount" "$D"' && done_t

t "search folders + backup dir on the same mount: After= appears once"
two_folders
mkdir -p "$R/etc/assistant" "$WORK/mnt/usb/backup"; cp "$DEPLOY/assistant.env.example" "$envfile"
set_env ASSISTANT_BACKUP_DIR "$WORK/mnt/usb/backup"
run
D="$R/etc/systemd/system/assistant.service.d/hardening.conf"
check '[ "$RC" = 0 ]' && check '[ "$(grep -c "^After=mnt-usb.mount" "$D")" = 1 ]' &&
check '[ "$(grep -c "^After=" "$D")" = 1 ]' && done_t

t "search folders: commented path lines are ignored"
search_yml "# folders:" "#   - name: x" "#     path: /home/x" "# path: /etc"
run
D="$R/etc/systemd/system/assistant.service.d/hardening.conf"
check '[ "$RC" = 0 ]' && check '! grep -q "ReadOnlyPaths=" "$D"' && done_t

t "search folders under or above a forbidden root are refused and no drop-in is written"
ok=1
for bad in /tmp/docs /tmp /var/tmp/x /home/esther/docs /root/x /var/lib/assistant/x /etc/assistant /opt/bank/x /var/lib/bank /proc/1 /var /etc / /opt /run /var/lib /home; do
  reset_env
  search_yml "folders:" "  - name: bad" "    path: $bad"
  run
  { [ "$RC" != 0 ] && [ ! -e "$R/etc/systemd/system/assistant.service.d/hardening.conf" ] &&
    grep -q "Carpeta de b.squeda no permitida: $bad" <<<"$OUT"; } || { ok=0; failed "$bad accepted"; }
done
[ "$ok" = 1 ] && done_t

t "an existing search folder that is a symlink into a forbidden root is refused"
mkdir -p "$R/srv/docs" "$R/opt/bank/x"
if ln -s "$R/opt/bank/x" "$R/srv/docs/link" 2>/dev/null && [ -L "$R/srv/docs/link" ]; then
  search_yml "folders:" "  - name: link" "    path: /srv/docs/link"
  run
  check '[ "$RC" != 0 ]' && check '[ ! -e "$R/etc/systemd/system/assistant.service.d/hardening.conf" ]' &&
  check 'grep -qF "(apunta a /opt/bank/x)" <<<"$OUT"' && done_t
else
  echo "skip  $NAME (symlinks not available here)"
fi

t "a forbidden root that is itself a symlink: a folder under its target is refused"
mkdir -p "$R/srv/vault/sub" "$R/opt"
if ln -s "$R/srv/vault" "$R/opt/bank" 2>/dev/null && [ -L "$R/opt/bank" ]; then
  search_yml "folders:" "  - name: v" "    path: /srv/vault/sub"
  run
  check '[ "$RC" != 0 ]' && check '[ ! -e "$R/etc/systemd/system/assistant.service.d/hardening.conf" ]' &&
  check 'grep -q "Carpeta de b.squeda no permitida: /srv/vault/sub" <<<"$OUT"' && done_t
else
  echo "skip  $NAME (symlinks not available here)"
fi

t "search folders: path: lines that are not the block form (relative, space, flow mapping) are refused"
ok=1
for bad in "    path: docs" "    path: /srv/a b" "  - {name: x, path: /srv/x}"; do
  reset_env
  mkdir -p "$R/srv/x"
  search_yml "folders:" "$bad"
  run
  { [ "$RC" != 0 ] && [ ! -e "$R/etc/systemd/system/assistant.service.d/hardening.conf" ] &&
    grep -q "Carpeta de b.squeda no permitida" <<<"$OUT"; } || { ok=0; failed "[$bad] accepted"; }
done
[ "$ok" = 1 ] && done_t

t "search.yml: an existing edited file is kept byte-identical, chown/chmod only"
run
printf 'folders:\n  - name: n\n    path: /srv/docs/notas\n' > "$R/etc/assistant/search.yml"
mkdir -p "$R/srv/docs/notas"
before="$(md5sum < "$R/etc/assistant/search.yml")"
: > "$CALLS"
run
check '[ "$RC" = 0 ]' && check '[ "$before" = "$(md5sum < "$R/etc/assistant/search.yml")" ]' &&
check 'called "chown root:assistant $R/etc/assistant/search.yml"' &&
check 'called "chmod 640 $R/etc/assistant/search.yml"' &&
check '! grep -q "search.yml.example" "$CALLS"' &&
check '! grep -q "search.yml created" <<<"$OUT"' && done_t

t "a missing search folder only warns (exit 0) and findmnt is not called for it"
search_yml "folders:" "  - name: gone" "    path: /mnt/gone/docs"
run
D="$R/etc/systemd/system/assistant.service.d/hardening.conf"
check '[ "$RC" = 0 ]' && check 'grep -q "La carpeta de b.squeda /mnt/gone/docs no existe" <<<"$OUT"' &&
check '! grep -q "^findmnt .*gone" "$CALLS"' && check 'grep -qxF "ReadOnlyPaths=-/mnt/gone/docs" "$D"' &&
check '! grep -q "^After=" "$D"' && done_t

t "an unreadable search folder warns that assistant cannot read it (no permission change)"
mkdir -p "$R/srv/docs/notas"
search_yml "folders:" "  - name: notas" "    path: /srv/docs/notas"
export FAKE_UNREADABLE=1
run
check '[ "$RC" = 0 ]' && check 'grep -q "El usuario assistant no puede leer /srv/docs/notas: revisa los permisos" <<<"$OUT"' &&
check 'grep -q "^runuser -u assistant -- test -r .*srv/docs/notas -a -x .*srv/docs/notas" "$CALLS"' && done_t

t "packages are not reinstalled on a re-run"
run
: > "$CALLS"
run
check '! grep -q "^apt-get" "$CALLS"' && done_t

t "script source never mentions the finance app's host settings"
check '! grep -inE "ufw|unattended|journald|sshd|watchdog|funnel|serve reset|/opt/bank" "$SCRIPT"' &&
check 'bash -n "$SCRIPT"' && done_t

echo "----"
echo "$PASS passed, $FAIL failed"
[ "$FAIL" = 0 ]
