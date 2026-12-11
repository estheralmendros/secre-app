#!/usr/bin/env bash
# Tests for the local halves of a deploy: deploy.sh (Mac/Linux) with fake ssh/rsync, plus static checks that
# keep deploy.ps1 (Windows) in step with it.   bash deploy/tests/test_deploy_clients.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DEPLOY="$(cd "$HERE/.." && pwd)"
ROOT="$(cd "$DEPLOY/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
FAKEBIN="$WORK/bin"
CALLS="$WORK/calls"
mkdir -p "$FAKEBIN"
export CALLS

fake() {
  printf '#!/usr/bin/env bash\necho "%s $*" >> "$CALLS"\n%s\n' "$1" "$2" > "$FAKEBIN/$1"
  chmod +x "$FAKEBIN/$1"
}
fake rsync '[ "${FAKE_RSYNC:-ok}" = ok ]'
fake ssh 'case "$*" in *remote_deploy.sh*) [ "${FAKE_REMOTE:-ok}" = ok ] ;; *) exit 0 ;; esac'
# Lint and tests are skipped here (SKIP_CHECKS=1): they are the project's own suites.

PASS=0
FAIL=0
NAME=""
OUT=""
RC=0
STAGING=/opt/assistant/.deploy-staging

run_sh() {
  : > "$CALLS"
  OUT="$(PATH="$FAKEBIN:/usr/bin:/bin" PI_HOST=testpi SKIP_CHECKS=1 bash "$DEPLOY/deploy.sh" 2>&1)"
  RC=$?
}
called() { grep -qxF "$1" "$CALLS"; }
failed() { echo "FAIL  $NAME: $*"; echo "$OUT" | sed 's/^/      /'; FAIL=$((FAIL + 1)); }
check() { if ! eval "$1"; then failed "$1"; return 1; fi; }
t() { NAME="$1"; unset FAKE_RSYNC FAKE_REMOTE; }
done_t() { echo "ok    $NAME"; PASS=$((PASS + 1)); }

BACKEND_EXCLUDES="--exclude /tests --exclude __pycache__ --exclude /data --exclude .venv --exclude .pytest_cache --exclude .ruff_cache --exclude node_modules"

t "deploy.sh: upload to staging (app untouched), then run remote_deploy.sh"
run_sh
check '[ "$RC" = 0 ]' &&
check 'called "ssh testpi mkdir -p $STAGING"' &&
check 'called "rsync -az --delete $BACKEND_EXCLUDES backend/ testpi:$STAGING/backend/"' &&
check 'called "rsync -az --delete --exclude /tests deploy/ testpi:$STAGING/deploy/"' &&
check 'called "rsync -az --delete rules.example/ testpi:$STAGING/rules.example/"' &&
check 'called "rsync -az version.txt testpi:$STAGING/version.txt"' &&
check 'called "ssh testpi bash $STAGING/deploy/remote_deploy.sh $STAGING"' &&
check '! grep -q "systemctl" "$CALLS"' &&
check '[ "$(tail -n 1 "$CALLS")" = "ssh testpi bash $STAGING/deploy/remote_deploy.sh $STAGING" ]' && done_t

t "deploy.sh: a positional <pi-host> wins over PI_HOST"
: > "$CALLS"
OUT="$(PATH="$FAKEBIN:/usr/bin:/bin" PI_HOST=envpi SKIP_CHECKS=1 bash "$DEPLOY/deploy.sh" argpi 2>&1)"; RC=$?
check '[ "$RC" = 0 ]' && check 'called "ssh argpi mkdir -p $STAGING"' && check '! grep -q "envpi" "$CALLS"' && done_t

t "deploy.sh: a failed upload says the app was not touched, and never runs the remote half"
export FAKE_RSYNC=fail
run_sh
check '[ "$RC" != 0 ]' && check '! grep -q "remote_deploy.sh" "$CALLS"' &&
check 'grep -q "still running" <<<"$OUT"' && done_t

t "deploy.sh: a failed remote half fails the deploy"
export FAKE_REMOTE=fail
run_sh
check '[ "$RC" != 0 ]' && done_t

PS1="$DEPLOY/deploy.ps1"

t "deploy.ps1 exists and is ASCII only (Windows PowerShell 5.1 reads BOM-less scripts as ANSI)"
check '[ -f "$PS1" ]' && check '! LC_ALL=C grep -q "[^[:print:][:space:]]" "$PS1"' && done_t

t "deploy.ps1 uses the same staging dir and remote script"
check 'grep -qF "$STAGING" "$PS1"' && check 'grep -qF "deploy/remote_deploy.sh" "$PS1"' && done_t

t "deploy.ps1 uploads the same file set (backend, deploy, rules.example, version.txt)"
check 'grep -qF "'\''backend'\'', '\''deploy'\'', '\''rules.example'\'', '\''version.txt'\''" "$PS1"' && done_t

t "deploy.ps1 excludes the same backend paths as deploy.sh"
all_ok=1
for name in backend/tests backend/data deploy/tests __pycache__ .venv .pytest_cache .ruff_cache node_modules; do
  check 'grep -qF "'\''$name'\''" "$PS1"' || { all_ok=0; break; }
done
[ "$all_ok" = 1 ] && done_t

t "deploy.ps1 uses Windows' own tar (Git's GNU tar reads C:\\ as a remote host)"
check 'grep -qF "System32\\tar.exe" "$PS1"' && done_t

t "line endings: .gitattributes keeps LF for the deploy files and none of them has CR"
check '[ "$(git -C "$ROOT" check-attr eol -- deploy/remote_deploy.sh | sed "s/.*: //")" = lf ]' &&
check '! grep -lq $'"'"'\r'"'"' "$DEPLOY"/*.sh "$DEPLOY"/hardening/* "$DEPLOY"/ntfy/* "$DEPLOY"/tests/*.sh "$DEPLOY"/assistant.service' && done_t

echo "----"
echo "$PASS passed, $FAIL failed"
[ "$FAIL" = 0 ]
