#!/usr/bin/env bash
# Tests for deploy/remote_deploy.sh, the on-Pi half shared by deploy.sh (rsync) and deploy.ps1 (tar + scp).
#   bash deploy/tests/test_remote_deploy.sh
# sudo, rsync, curl and sleep are fakes on PATH that record their arguments in $CALLS; pip is a fake venv
# under $ASSISTANT_APP_DIR. FAKE_* variables choose what the fakes answer.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$HERE/../remote_deploy.sh"
WORK="$(cd "$(mktemp -d)" && pwd -P)"   # physical path: the script resolves the staging dir
trap 'rm -rf "$WORK"' EXIT
FAKEBIN="$WORK/bin"
CALLS="$WORK/calls"
mkdir -p "$FAKEBIN"
export CALLS

fake() {   # fake <path> <name> <body>
  printf '#!/usr/bin/env bash\necho "%s $*" >> "$CALLS"\n%s\n' "$2" "$3" > "$1"
  chmod +x "$1"
}
# The fake sudo fails the migrate call when FAKE_MIGRATE=fail (the real one runs assistant-cli as root).
fake "$FAKEBIN/sudo" sudo '[ "${FAKE_MIGRATE:-ok}" != ok ] && [ "$*" = "-n assistant-cli migrate" ] && exit 1
[ "${FAKE_SNAPSHOT:-ok}" != ok ] && [ "$2" = assistant-cli ] && [ "$3" = snapshot ] && exit 1; exit 0'
fake "$FAKEBIN/rsync" rsync 'exit 0'
fake "$FAKEBIN/sleep" sleep 'exit 0'
fake "$FAKEBIN/curl" curl '[ "${FAKE_HEALTH:-ok}" = ok ] && { echo "{\"status\":\"ok\"}"; exit 0; }; exit 7'

PASS=0
FAIL=0
NAME=""
OUT=""
RC=0

reset_env() {
  rm -rf "$WORK/app" "$WORK/data" "$WORK/staging" "$CALLS"
  : > "$CALLS"
  mkdir -p "$WORK/app/venv/bin" "$WORK/data" \
    "$WORK/staging/backend/app" "$WORK/staging/deploy" "$WORK/staging/rules.example"
  fake "$WORK/app/venv/bin/pip" pip '[ "${FAKE_PIP:-ok}" = ok ]'
  echo "0.0.0" > "$WORK/staging/version.txt"
  touch "$WORK/staging/backend/requirements.txt" "$WORK/data/assistant.db"
  unset FAKE_HEALTH FAKE_MIGRATE FAKE_PIP FAKE_SNAPSHOT
}

run() {   # run <staging dir>; stdout+stderr in $OUT, exit code in $RC
  OUT="$(PATH="$FAKEBIN:/usr/bin:/bin" ASSISTANT_APP_DIR="$WORK/app" ASSISTANT_DATA_DIR="$WORK/data" \
    bash "$SCRIPT" "$1" 2>&1)"
  RC=$?
}

called() { grep -qxF "$1" "$CALLS"; }
order() {   # order <first> <second>: both recorded, first before second
  local a b
  a="$(grep -nxF "$1" "$CALLS" | head -n 1 | cut -d: -f1)"
  b="$(grep -nxF "$2" "$CALLS" | head -n 1 | cut -d: -f1)"
  [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]
}
failed() { echo "FAIL  $NAME: $*"; echo "$OUT" | sed 's/^/      /'; FAIL=$((FAIL + 1)); }
check() { if ! eval "$1"; then failed "$1"; return 1; fi; }
t() { NAME="$1"; reset_env; }
done_t() { echo "ok    $NAME"; PASS=$((PASS + 1)); }

STOP="sudo -n systemctl stop assistant"
START="sudo -n systemctl start assistant"
SNAP="sudo -n assistant-cli snapshot --if-exists $WORK/data/pre-deploy.db"
MIGRATE="sudo -n assistant-cli migrate"
BE="rsync -rlt --chmod=D755,F644 --delete --exclude /tests --exclude __pycache__ --exclude /data --exclude .venv --exclude .pytest_cache --exclude .ruff_cache --exclude node_modules $WORK/staging/backend/ $WORK/app/backend/"
PIP="pip install -q -r $WORK/app/backend/requirements.txt -c $WORK/app/backend/constraints.txt"
HEALTH="curl -fsS --max-time 2 http://127.0.0.1:8001/api/health"

t "happy path: exactly stop, install, pip, snapshot, migrate, start, curl"
run "$WORK/staging"
check '[ "$RC" = 0 ]' &&
check 'order "$STOP" "$BE"' &&
check 'called "rsync -rlt --chmod=D755,F644 --delete --exclude /tests $WORK/staging/deploy/ $WORK/app/deploy/"' &&
check 'called "rsync -rlt --chmod=D755,F644 --delete $WORK/staging/rules.example/ $WORK/app/rules.example/"' &&
check 'called "rsync -rlt --chmod=F644 $WORK/staging/version.txt $WORK/app/version.txt"' &&
check 'order "rsync -rlt --chmod=F644 $WORK/staging/version.txt $WORK/app/version.txt" "$PIP"' &&
check 'order "$PIP" "$SNAP"' && check 'order "$SNAP" "$MIGRATE"' &&
check 'order "$MIGRATE" "$START"' && check 'order "$START" "$HEALTH"' &&
check '[ "$(grep -vE "^(rsync|curl|pip) " "$CALLS" | tr "\n" "|")" = "$STOP|$SNAP|$MIGRATE|$START|" ]' &&
check 'grep -q "Deployed" <<<"$OUT"' && done_t

t "sudo is only called with -n and only for the sudoers-listed commands"
run "$WORK/staging"
check '[ "$RC" = 0 ]' &&
check '[ "$(grep -c "^sudo" "$CALLS")" = 4 ]' &&
check '! grep "^sudo" "$CALLS" | grep -vE "^sudo -n (systemctl (stop|start|restart) assistant|journalctl -u assistant -n 50 --no-pager|assistant-cli( |$))"' &&
check '! grep -E "^sudo.*(rsync|pip)" "$CALLS"' && done_t

t "data dir not traversable by the deploy user: the CLI decides (--if-exists), still migrates"
rm "$WORK/data/assistant.db"
run "$WORK/staging"
check '[ "$RC" = 0 ]' && check 'order "$SNAP" "$MIGRATE"' && done_t

t "snapshot failure: no migrate, service stays stopped, guidance printed"
export FAKE_SNAPSHOT=fail
run "$WORK/staging"
check '[ "$RC" != 0 ]' && check 'called "$SNAP"' && check '! called "$MIGRATE"' && check '! called "$START"' &&
check 'grep -q "service STOPPED" <<<"$OUT"' && done_t

t "incomplete upload: nothing is stopped or changed"
rmdir "$WORK/staging/rules.example"
run "$WORK/staging"
check '[ "$RC" != 0 ]' && check '! called "$STOP"' && check '! grep -q "^rsync" "$CALLS"' &&
check 'grep -q "still running" <<<"$OUT"' && done_t

t "missing staging argument fails before stopping"
run ""
check '[ "$RC" != 0 ]' && check '! called "$STOP"' && done_t

t "staging equal to the app dir is refused"
run "$WORK/app"
check '[ "$RC" != 0 ]' && check '! called "$STOP"' && done_t

t "pip failure: the service stays stopped and the message says so"
export FAKE_PIP=fail
run "$WORK/staging"
check '[ "$RC" != 0 ]' && check '! called "$START"' && check 'grep -q "service STOPPED" <<<"$OUT"' &&
check 'grep -q "sudo systemctl start assistant" <<<"$OUT"' && done_t

t "migrate failure: stays stopped and prints guidance with the snapshot path"
export FAKE_MIGRATE=fail
run "$WORK/staging"
check '[ "$RC" != 0 ]' && check '! called "$START"' && check 'grep -q "service STOPPED" <<<"$OUT"' &&
check 'grep -q "pre-deploy.db" <<<"$OUT"' && done_t

t "unhealthy after start: logs, snapshot hint, exit 1, polls for 30 s"
export FAKE_HEALTH=fail
run "$WORK/staging"
check '[ "$RC" != 0 ]' && check 'called "$START"' && check 'grep -q "Health check FAILED" <<<"$OUT"' &&
check 'called "sudo -n journalctl -u assistant -n 50 --no-pager"' && check 'grep -q "pre-deploy.db" <<<"$OUT"' &&
check '[ "$(grep -c "^curl" "$CALLS")" = 30 ]' && done_t

echo "----"
echo "$PASS passed, $FAIL failed"
[ "$FAIL" = 0 ]
