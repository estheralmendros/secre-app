#!/usr/bin/env bash
# The on-Pi half of a deploy, shared by deploy.sh (Mac/Linux, rsync) and deploy.ps1 (Windows, tar + scp).
# Both first upload a staging tree while the app keeps running, then run, as the deploy user:
#   bash /opt/assistant/.deploy-staging/deploy/remote_deploy.sh /opt/assistant/.deploy-staging
# Staging layout: backend/ (no tests, caches or venv), deploy/, rules.example/, version.txt.
#
# Order: stop -> install files -> pip -> snapshot -> migrate -> start -> health poll.
# The service is stopped BEFORE any file changes. The deploy user owns /opt/assistant, so only the commands
# of /etc/sudoers.d/assistant-deploy use `sudo -n`; copying files and pip run without sudo.
# Every step is idempotent: after a failure (or a reboot), fix the cause and deploy again.
# Tests: deploy/tests/test_remote_deploy.sh (ASSISTANT_APP_DIR / ASSISTANT_DATA_DIR point at a temp tree).
set -euo pipefail

STAGING="${1:-}"
APP="${ASSISTANT_APP_DIR:-/opt/assistant}"
DATA="${ASSISTANT_DATA_DIR:-/var/lib/assistant}"
# World-readable files (the service runs as `assistant`), whatever modes the upload carried.
COPY=(rsync -rlt --chmod=D755,F644)
BACKEND_EXCLUDES=(--exclude /tests --exclude __pycache__ --exclude /data --exclude .venv --exclude .pytest_cache
  --exclude .ruff_cache --exclude node_modules)

# Where we are, for the recovery message on failure: none | stopped | started | deployed.
STAGE=none
on_exit() {
  local rc=$?
  [ "$rc" -eq 0 ] && return
  case "$STAGE" in
    stopped)
      {
        echo
        echo "!! Deploy FAILED with the service STOPPED (the assistant is down)."
        echo "!! The database is unchanged unless the failure came from 'assistant-cli migrate' itself."
        echo "!! Fix the cause and deploy again (safe to repeat), or, if the code on the Pi still matches"
        echo "!! the database, start the service again on the Pi with: sudo systemctl start assistant"
        echo "!! Pre-deploy DB snapshot (if one was taken): $DATA/pre-deploy.db"
      } >&2
      ;;
    started)
      {
        echo
        echo "!! Deploy FAILED: the service was started but did not become healthy."
        echo "!! Logs on the Pi: sudo journalctl -u assistant -n 50 --no-pager"
        echo "!! Pre-deploy DB snapshot: $DATA/pre-deploy.db (restore: deploy/INSTALL.md, section Restore)."
      } >&2
      ;;
    none)
      echo "!! Deploy FAILED before stopping the service: nothing was changed, the assistant is still running." >&2
      ;;
  esac
}
trap on_exit EXIT

echo "==> Checking the upload"
if [ -z "$STAGING" ]; then echo "usage: remote_deploy.sh <staging dir>" >&2; exit 2; fi
STAGING="$(cd "$STAGING" && pwd -P)"
if [ "$STAGING" = "$(cd "$APP" && pwd -P)" ]; then echo "The staging dir must not be $APP itself" >&2; exit 2; fi
for f in backend/app backend/requirements.txt deploy rules.example version.txt; do
  if [ ! -e "$STAGING/$f" ]; then echo "Incomplete upload: $STAGING/$f is missing" >&2; exit 1; fi
done

echo "==> Stopping the service"
sudo -n systemctl stop assistant
STAGE=stopped

echo "==> Installing files"
"${COPY[@]}" --delete "${BACKEND_EXCLUDES[@]}" "$STAGING/backend/" "$APP/backend/"
"${COPY[@]}" --delete --exclude /tests "$STAGING/deploy/" "$APP/deploy/"
"${COPY[@]}" --delete "$STAGING/rules.example/" "$APP/rules.example/"
rsync -rlt --chmod=F644 "$STAGING/version.txt" "$APP/version.txt"

echo "==> Installing dependencies, snapshot, migrate"
"$APP/venv/bin/pip" install -q -r "$APP/backend/requirements.txt" -c "$APP/backend/constraints.txt"
# /var/lib/assistant is 700 and owned by `assistant`, so the deploy user cannot look for the database:
# the CLI checks (--if-exists skips a first deploy without a DB); any real snapshot failure stops the deploy.
sudo -n assistant-cli snapshot --if-exists "$DATA/pre-deploy.db"
sudo -n assistant-cli migrate

echo "==> Starting the service"
sudo -n systemctl start assistant
STAGE=started

echo "==> Health check"
for _ in $(seq 1 30); do
  if curl -fsS --max-time 2 http://127.0.0.1:8001/api/health; then
    echo
    echo "healthy"
    STAGE=deployed
    echo "==> Deployed version $(cat "$STAGING/version.txt")"
    exit 0
  fi
  sleep 1
done
echo "Health check FAILED after 30 s" >&2
sudo -n journalctl -u assistant -n 50 --no-pager >&2 || true
exit 1
