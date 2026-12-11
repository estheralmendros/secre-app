#!/usr/bin/env bash
# Deploy to the Pi over Tailscale SSH.   bash deploy/deploy.sh [pi-host]   (or PI_HOST=raspberrypi bash deploy/deploy.sh)
# Windows (PowerShell, no WSL): deploy/deploy.ps1 does the same with tar + scp.
#
# 1. Lint + tests (backend), unless SKIP_CHECKS=1.
# 2. Upload backend/, deploy/, rules.example/ and version.txt to a staging dir on the Pi with rsync. The
#    assistant keeps running and /opt/assistant is not touched, so a failed upload changes nothing.
# 3. Run deploy/remote_deploy.sh from the staging dir: stop, install files, pip, snapshot, migrate, start,
#    health poll. It prints the recovery guidance if anything fails. Every step is idempotent.
set -euo pipefail

PI_HOST="${1:-${PI_HOST:-raspberrypi}}"
STAGING=/opt/assistant/.deploy-staging   # kept between deploys, so rsync only sends what changed
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

UPLOADED=0
on_exit() {
  local rc=$?
  [ "$rc" -eq 0 ] && return
  if [ "$UPLOADED" = 0 ]; then
    echo "!! Deploy FAILED before installing anything: the assistant on $PI_HOST is still running the old version." >&2
  else
    echo "!! Deploy FAILED on $PI_HOST: see the messages above. Logs: ssh $PI_HOST sudo journalctl -u assistant -n 50" >&2
  fi
}
trap on_exit EXIT

if [ "${SKIP_CHECKS:-0}" = 1 ]; then
  echo "==> Checks skipped (SKIP_CHECKS=1)"
else
  echo "==> Backend lint and tests"
  PY=python3
  [ -x backend/.venv/bin/python ] && PY="$ROOT/backend/.venv/bin/python"
  [ -x backend/.venv/Scripts/python.exe ] && PY="$ROOT/backend/.venv/Scripts/python.exe"
  (cd backend && "$PY" -m ruff check app tests && "$PY" -m ruff format --check app tests && "$PY" -m pytest -q tests)
  echo "==> Deploy shell tests"
  for t in deploy/tests/test_*.sh; do bash "$t" >/dev/null || { echo "$t failed" >&2; exit 1; }; done
fi

echo "==> Uploading to $PI_HOST:$STAGING (the assistant keeps running)"
ssh "$PI_HOST" mkdir -p "$STAGING"
rsync -az --delete \
  --exclude /tests --exclude __pycache__ --exclude /data --exclude .venv --exclude .pytest_cache \
  --exclude .ruff_cache --exclude node_modules \
  backend/ "$PI_HOST:$STAGING/backend/"
rsync -az --delete --exclude /tests deploy/ "$PI_HOST:$STAGING/deploy/"
rsync -az --delete rules.example/ "$PI_HOST:$STAGING/rules.example/"
rsync -az version.txt "$PI_HOST:$STAGING/version.txt"
UPLOADED=1

echo "==> Installing on $PI_HOST"
ssh "$PI_HOST" bash "$STAGING/deploy/remote_deploy.sh" "$STAGING"
