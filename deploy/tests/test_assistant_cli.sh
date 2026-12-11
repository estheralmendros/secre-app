#!/usr/bin/env bash
# Tests for build_cmd in deploy/assistant-cli.sh (sourced: runs without root).
#   bash deploy/tests/test_assistant_cli.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$HERE/../assistant-cli.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
PASS=0
FAIL=0
failed() { echo "FAIL  $1"; FAIL=$((FAIL + 1)); }
ok() { echo "ok    $1"; PASS=$((PASS + 1)); }

# shellcheck disable=SC1090
source "$SCRIPT"

ENVF="$WORK/assistant.env"
printf '%s\n' '# c' 'ASSISTANT_A=x y' 'PYTHONPATH=/tmp/x' 'export ASSISTANT_C=1' 'ASSISTANT_Q="quoted v"' 'ASSISTANT_EMPTY=' > "$ENVF"
printf 'ASSISTANT_CR=1\r\n' >> "$ENVF"

EXPECT=(/usr/sbin/runuser -u assistant -- /usr/bin/env -i -C /opt/assistant/backend PATH=/usr/bin:/bin
  HOME=/var/lib/assistant 'ASSISTANT_A=x y' 'ASSISTANT_Q=quoted v' ASSISTANT_EMPTY= ASSISTANT_CR=1
  /opt/assistant/venv/bin/python -m app.cli revoke 'a b; id')

CLI_UID=0 build_cmd "$ENVF" revoke 'a b; id'
if [ "${#CMD[@]}" = "${#EXPECT[@]}" ] && [ "$(printf '%s\0' "${CMD[@]}")" = "$(printf '%s\0' "${EXPECT[@]}")" ]; then
  ok "root: exact command array, one element each, last argument unchanged"
else
  failed "root: got: $(printf '[%s] ' "${CMD[@]}")"
fi

joined="$(printf '%s\n' "${CMD[@]}")"
if grep -qE 'PYTHONPATH|ASSISTANT_C=' <<<"$joined"; then failed "PYTHONPATH or export line leaked"; else ok "no PYTHONPATH, no export line"; fi

CLI_UID=1000 build_cmd "$ENVF" migrate
if [ "${CMD[0]}" = /usr/bin/env ] && [ "${CMD[-2]}" = app.cli ] && [ "${CMD[-1]}" = migrate ] \
   && ! printf '%s\n' "${CMD[@]}" | grep -q runuser; then
  ok "non-root: no runuser, same env command"
else
  failed "non-root: got: $(printf '[%s] ' "${CMD[@]}")"
fi

if grep -nE '^\s*(source|\.|eval)\s' "$SCRIPT" >/dev/null; then failed "script sources or evals"; else ok "no source/./eval"; fi

# Every /opt/assistant occurrence is inside build_cmd's array.
outside="$(awk '/^build_cmd\(\)/{f=1} f&&/^}/{f=0; next} !f && /\/opt\/assistant/ && $0 !~ /^[[:space:]]*#/' "$SCRIPT")"
if [ -z "$outside" ]; then ok "/opt/assistant only inside build_cmd"; else failed "/opt/assistant outside build_cmd: $outside"; fi

# An existing but unreadable env file, run without sudo, is reported (instead of a Python ValueError).
UNREAD="$WORK/unreadable.env"; : > "$UNREAD"; chmod 000 "$UNREAD"
if [ -r "$UNREAD" ]; then
  ok "unreadable env file hint: skipped (file stays readable here, e.g. running as root)"
elif env_unreadable "$UNREAD" 1000 && ! env_unreadable "$UNREAD" 0 && ! env_unreadable "$WORK/nope.env" 1000 && ! env_unreadable "$ENVF" 1000; then
  ok "unreadable env file hint: only for non-root with an existing unreadable file"
else
  failed "unreadable env file hint"
fi
chmod 600 "$UNREAD"

if bash -n "$SCRIPT"; then ok "bash -n"; else failed "bash -n"; fi
echo "----"
echo "$PASS passed, $FAIL failed"
[ "$FAIL" = 0 ]
