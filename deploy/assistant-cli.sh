#!/usr/bin/env bash
# Installed as a root-owned COPY at /usr/local/bin/assistant-cli by setup_assistant.sh.
#   assistant-cli pair --name <device> | devices | revoke <id> | migrate | backup | lists | snapshot <path>
#                   | search-status | search-reindex [--now] | calendar-auth --client-secret <json>
# Runs through sudo as root, so while root it reads ONLY /etc/assistant/assistant.env (line parser, never
# source/eval) and executes nothing from /opt/assistant: the last command drops to `assistant` first.
# Not root (dev PC): same command as the current user. umask 077: new files are owner-only.

ENV_FILE=/etc/assistant/assistant.env
CMD=()

# build_cmd <env-file> <args...>: fills the CMD array. CLI_UID overrides the uid (tests).
build_cmd() {
  local envfile="$1" line key val uid
  shift
  local vars=()
  if [ -r "$envfile" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      line="${line%$'\r'}"
      [[ "$line" =~ ^ASSISTANT_[A-Z0-9_]+= ]] || continue
      key="${line%%=*}"
      val="${line#*=}"
      case "$val" in
        \"*\") val="${val#\"}"; val="${val%\"}" ;;
        \'*\') val="${val#\'}"; val="${val%\'}" ;;
      esac
      vars+=("$key=$val")
    done < "$envfile"
  fi
  uid="${CLI_UID:-$(id -u)}"
  CMD=()
  [ "$uid" = 0 ] && CMD+=(/usr/sbin/runuser -u assistant --)
  CMD+=(/usr/bin/env -i -C /opt/assistant/backend PATH=/usr/bin:/bin HOME=/var/lib/assistant
    "${vars[@]}" /opt/assistant/venv/bin/python -m app.cli "$@")
}

# env_unreadable <env-file> <uid>: true when a non-root user cannot read an env file that exists.
env_unreadable() { [ "$2" != 0 ] && [ -e "$1" ] && [ ! -r "$1" ]; }

main() {
  umask 077
  if env_unreadable "$ENV_FILE" "$(id -u)"; then
    echo "No se puede leer $ENV_FILE: ejecuta con sudo (sudo assistant-cli ...)" >&2
    exit 1
  fi
  build_cmd "$ENV_FILE" "$@"
  exec "${CMD[@]}"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
