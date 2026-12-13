#!/usr/bin/env bash
# One-time (idempotent) host setup for the assistant. Run on the Pi from the deploy account:
#   sudo bash setup_assistant.sh
#   sudo DEPLOY_USER=<user> [ASSISTANT_LOGINS=<a@b,...>] bash setup_assistant.sh   (e.g. when running as root)
# Expects assistant.service, assistant.env.example, email-accounts.yml.example, calendar.yml.example, search.yml.example, assistant-cli.sh, hardening/ and ntfy/ next to this script.
# Every step checks before it acts and prints "==> step" then "ok (already done)" or the actions it took ("  + ...").
# It touches only the assistant's own files and the ntfy package; it does not start the assistant (the first
# deploy does). ASSISTANT_SETUP_ROOT prefixes every absolute path (tests only).
set -euo pipefail

R="${ASSISTANT_SETUP_ROOT:-}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$R/etc/assistant/assistant.env"
FINANCE=bank   # the other app on this Pi: its directories are never used by the assistant

TMP=""
SUDOERS_TMP=""
trap 'rm -f "$TMP" "$SUDOERS_TMP"' EXIT
ACTED=0
step() { echo "==> $*"; ACTED=0; }
act() { echo "  + $*"; ACTED=1; }
end_step() { if [ "$ACTED" = 0 ]; then echo "ok (already done)"; fi; }
die() { echo "$*" >&2; exit 1; }
warn() { echo "  ! $*" >&2; }   # non-fatal

# put <mode> <src> <dst>: install a root-owned file only when it differs from what is there.
put() {
  if cmp -s "$2" "$3" 2>/dev/null; then return 0; fi
  install -d "$(dirname "$3")"
  install -o root -g root -m "$1" "$2" "$3"
  act "$3"
}
# env_value <KEY>: last value of KEY, with one pair of surrounding quotes removed (systemd and assistant-cli do too).
env_value() {
  sed -n "s/^$1=//p" "$ENV_FILE" 2>/dev/null | tail -n 1 | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"
}
# set_env_if_empty <KEY> <value>: fills the key only when it is empty or absent (never overwrites an owner's value).
set_env_if_empty() {
  [ -z "$(env_value "$1")" ] || return 0
  local tmp
  tmp="$(mktemp)"
  if grep -q "^$1=" "$ENV_FILE"; then
    KEY="$1" VAL="$2" awk 'index($0, ENVIRON["KEY"] "=") == 1 { print ENVIRON["KEY"] "=" ENVIRON["VAL"]; next } { print }' "$ENV_FILE" > "$tmp"
  else
    { cat "$ENV_FILE"; echo "$1=$2"; } > "$tmp"
  fi
  cat "$tmp" > "$ENV_FILE"
  rm -f "$tmp"
  case "$1" in
    *TOKEN*) act "$1 = (set)" ;;   # never print a secret
    *) act "$1 = $2" ;;
  esac
}

step "1/9 Checks (root, deploy user, Debian Bookworm, Python 3.11, Tailscale)"
[ "$(id -u)" -eq 0 ] || die "Ejecuta con sudo: sudo bash setup_assistant.sh"
DEPLOY="${DEPLOY_USER:-${SUDO_USER:-}}"
if [ -z "$DEPLOY" ] || [ "$DEPLOY" = root ]; then
  die "Ejecuta con sudo desde la cuenta de despliegue, o indica DEPLOY_USER=<usuario> (no root)"
fi
id "$DEPLOY" >/dev/null 2>&1 || die "El usuario $DEPLOY no existe"
DEPLOY_GROUP="$(id -gn "$DEPLOY")"
grep -qx 'VERSION_CODENAME=bookworm' "$R/etc/os-release" 2>/dev/null || die "Solo se admite Debian Bookworm (/etc/os-release)"
python3 --version 2>&1 | grep -q '^Python 3\.11\.' || die "Se necesita Python 3.11 (python3 --version)"
TS_JSON="$(tailscale status --json 2>/dev/null)" || die "tailscale status --json ha fallado: Tailscale no esta instalado o activo"
{ IFS= read -r TS_DNS; IFS= read -r TS_LOGIN; IFS= read -r TS_STATE; } < <(
  python3 -c '
import json, sys
d = json.load(sys.stdin)
s = d.get("Self") or {}
login = ""
if not s.get("Tags"):
    login = ((d.get("User") or {}).get(str(s.get("UserID"))) or {}).get("LoginName", "")
    if login == "tagged-devices":
        login = ""
print((s.get("DNSName") or "").rstrip("."))
print(login)
print(d.get("BackendState") or "")
' <<<"$TS_JSON" | tr -d '\r')
{ [ "$TS_STATE" = Running ] && [ -n "$TS_DNS" ]; } || die "Tailscale no tiene sesion iniciada (tailscale up) o el nodo no tiene nombre DNS"
end_step

step "2/9 Packages"
if ! dpkg -s python3-venv age curl >/dev/null 2>&1; then
  apt-get update -q
  apt-get install -y --no-upgrade --no-install-recommends python3-venv age curl
  act "packages python3-venv age curl"
fi
end_step

step "3/9 User and directories"
if ! id assistant >/dev/null 2>&1; then
  useradd --system --home-dir /var/lib/assistant --no-create-home --shell /usr/sbin/nologin assistant
  act "user assistant"
fi
for d in /opt/assistant /opt/assistant/backend; do
  [ -d "$R$d" ] || act "$d"
  install -d -o "$DEPLOY" -g "$DEPLOY_GROUP" -m 755 "$R$d"
done
if [ ! -x "$R/opt/assistant/venv/bin/python" ]; then
  sudo -u "$DEPLOY" python3 -m venv "$R/opt/assistant/venv"
  act "venv /opt/assistant/venv"
fi
chown -R "$DEPLOY:$DEPLOY_GROUP" "$R/opt/assistant"
for d in /var/lib/assistant /var/lib/assistant/rules; do
  [ -d "$R$d" ] || act "$d"
  install -d -o assistant -g assistant -m 700 "$R$d"
done
# 0.1.x created it root:root 700; the email feature needs root:assistant 750 (the service reads accounts there).
if [ ! -d "$R/etc/assistant" ] || [ "$(stat -c '%U:%G %a' "$R/etc/assistant")" != "root:assistant 750" ]; then
  act "/etc/assistant -> root:assistant 750"
fi
install -d -o root -g assistant -m 750 "$R/etc/assistant"
end_step

step "4/9 Configuration /etc/assistant (assistant.env, email-accounts.yml, calendar.yml, search.yml)"
if [ ! -f "$ENV_FILE" ]; then
  install -o root -g root -m 600 "$HERE/assistant.env.example" "$ENV_FILE"
  act "created from assistant.env.example"
fi
LOGINS="${ASSISTANT_LOGINS:-$TS_LOGIN}"
if [ -z "$(env_value ASSISTANT_TAILSCALE_LOGINS)" ] && [ -z "$LOGINS" ]; then
  die "El nodo tiene etiquetas (sin propietario personal): indica ASSISTANT_LOGINS=<correo,...> y vuelve a ejecutar"
fi
set_env_if_empty ASSISTANT_PUBLIC_URL "https://$TS_DNS:8443"
set_env_if_empty ASSISTANT_TAILSCALE_LOGINS "$LOGINS"
echo "ASSISTANT_PUBLIC_URL=$(env_value ASSISTANT_PUBLIC_URL)"
echo "ASSISTANT_TAILSCALE_LOGINS=$(env_value ASSISTANT_TAILSCALE_LOGINS)"
# Config files (email accounts, calendar, search): created from the example only when absent, otherwise only
# chown/chmod. The secret files (email, calendar) are never read or printed; search.yml is parsed for its
# path: lines only (step 7).
ensure_secret_file() {
  local dest="$1" example="$2" label="$3"
  if [ ! -f "$dest" ]; then
    install -o root -g assistant -m 640 "$HERE/$example" "$dest"
    act "$label created from the example"
  else
    chown root:assistant "$dest"
    chmod 640 "$dest"
  fi
}
ensure_secret_file "$R/etc/assistant/email-accounts.yml" email-accounts.yml.example email-accounts.yml
ensure_secret_file "$R/etc/assistant/calendar.yml" calendar.yml.example calendar.yml
ensure_secret_file "$R/etc/assistant/search.yml" search.yml.example search.yml
end_step

step "5/9 ntfy (official apt repository, listening on 127.0.0.1:8002 only)"
KEY="$R/etc/apt/keyrings/ntfy.asc"
SRC="$R/etc/apt/sources.list.d/ntfy.list"
REFRESH=0
if [ ! -s "$KEY" ]; then
  install -d -m 755 "$(dirname "$KEY")"
  curl -fsSL https://archive.heckel.io/apt/pubkey.txt -o "$KEY"
  act "signing key $KEY"
  REFRESH=1
fi
TMP="$(mktemp)"
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/ntfy.asc] https://archive.heckel.io/apt debian main" > "$TMP"
if ! cmp -s "$TMP" "$SRC" 2>/dev/null; then
  install -d -m 755 "$(dirname "$SRC")"
  install -o root -g root -m 644 "$TMP" "$SRC"
  act "$SRC"
  REFRESH=1
fi
# server.yml goes in BEFORE the package, so ntfy never starts with its default :80 listener.
sed "s|@BASE_URL@|https://$TS_DNS:8444|" "$HERE/ntfy/server.yml" > "$TMP"
YML_CHANGED=0
if ! cmp -s "$TMP" "$R/etc/ntfy/server.yml" 2>/dev/null; then
  install -d -m 755 "$R/etc/ntfy"
  install -o root -g root -m 644 "$TMP" "$R/etc/ntfy/server.yml"
  act "/etc/ntfy/server.yml"
  YML_CHANGED=1
fi
rm -f "$TMP"
INSTALLED=0
if ! dpkg -s ntfy >/dev/null 2>&1; then
  apt-get update -q
  apt-get install -y -o Dpkg::Options::=--force-confold ntfy
  act "package ntfy"
  INSTALLED=1
elif [ "$REFRESH" = 1 ]; then
  apt-get update -q
fi
# The package does not necessarily start the service: enable and start it (also repairs a failed earlier run).
if [ "$INSTALLED" = 1 ] || ! systemctl is-active --quiet ntfy 2>/dev/null; then
  systemctl enable --now ntfy
  act "ntfy enabled and started"
fi
# Independent of the above: a changed server.yml must reach a service that was already running.
if [ "$YML_CHANGED" = 1 ] && [ "$INSTALLED" = 0 ]; then
  systemctl restart ntfy
  act "ntfy restarted"
fi
listening=""
for _ in 1 2 3 4 5 6 7 8 9 10; do
  listening="$(ss -ltn 2>/dev/null | awk '$4 ~ /:8002$/ {print $4}' | sort -u)"
  [ -n "$listening" ] && break
  sleep 1
done
if [ "$listening" != "127.0.0.1:8002" ]; then
  systemctl stop ntfy || true
  die "ntfy no escucha solo en 127.0.0.1:8002 (escucha en: ${listening:-nada}); detenido. Revisa /etc/ntfy/server.yml"
fi
end_step

step "6/9 ntfy publisher account"
TOPIC="$(env_value ASSISTANT_NTFY_TOPIC)"
TOPIC="${TOPIC:-asistente}"
if ! ntfy user list 2>/dev/null | grep -q '^user assistant\b'; then
  # The password is random, never printed or stored: the service authenticates with a token.
  NTFY_PASSWORD="$(head -c 32 /dev/urandom | base64)" ntfy user add assistant
  act "ntfy user assistant"
fi
# The root-run `ntfy user add` creates user.db owned by root: hand it to the service user, if both exist.
for f in "$R/var/lib/ntfy/user.db" "$R/var/lib/ntfy/user.db-wal" "$R/var/lib/ntfy/user.db-shm"; do
  if [ -f "$f" ] && id ntfy >/dev/null 2>&1; then chown ntfy:ntfy "$f"; fi
done
ntfy access assistant "$TOPIC" write-only
if [ -z "$(env_value ASSISTANT_NTFY_TOKEN)" ]; then
  token="$(ntfy token add assistant | grep -o 'tk_[A-Za-z0-9]*' | head -n 1)"
  [ -n "$token" ] || die "ntfy token add no ha devuelto ningun token"
  set_env_if_empty ASSISTANT_NTFY_TOKEN "$token"
fi
cat <<MSG
Para recibir avisos en el movil crea un usuario de SOLO LECTURA en la app ntfy (tu eliges la contrasena):
  sudo ntfy user add <nombre>
  sudo ntfy access <nombre> $TOPIC read-only
MSG
end_step

step "7/9 Unit, sandbox drop-in, assistant-cli, sudoers"
BACKUP_DIR="$(env_value ASSISTANT_BACKUP_DIR)"
BACKUP_DIR="${BACKUP_DIR%/}"
AFTER_UNITS=""   # .mount units for After= (ordering only: the service still starts without the disk)
if [ -n "$BACKUP_DIR" ]; then
  # The path is rendered with sed into a systemd unit: only plain path characters are allowed.
  if ! printf '%s\n' "$BACKUP_DIR" | grep -Eq '^/[A-Za-z0-9._/-]+$'; then
    die "ASSISTANT_BACKUP_DIR debe ser una ruta absoluta con solo letras, cifras, . _ - y /: $BACKUP_DIR"
  fi
  for bad in /home "/opt/$FINANCE" "/var/lib/$FINANCE"; do
    case "$BACKUP_DIR" in
      "$bad" | "$bad"/*) die "ASSISTANT_BACKUP_DIR ($BACKUP_DIR) no puede estar bajo $bad" ;;
    esac
  done
  [ -d "$BACKUP_DIR" ] || die "ASSISTANT_BACKUP_DIR ($BACKUP_DIR) no existe: monta el disco antes"
  if [ "$(stat -c %d "$BACKUP_DIR")" = "$(stat -c %d "$R/var/lib/assistant")" ]; then
    die "ASSISTANT_BACKUP_DIR ($BACKUP_DIR) esta en el mismo sistema de ficheros que /var/lib/assistant: usa otro disco"
  fi
  MOUNT_POINT="$(findmnt -n -o TARGET --target "$BACKUP_DIR")"
  AFTER_UNITS="$(systemd-escape --path --suffix=mount "$MOUNT_POINT")"
fi

# in_forbidden <path>: 0 when the path is, is under, or is an ancestor of a root the assistant must never
# read (same rule as path_allowed in app/search/config.py).
in_forbidden() {
  local p="$1" f r v
  [ "$p" = / ] && return 0
  for f in /home /root /run/user /var/lib/assistant /etc/assistant "/opt/$FINANCE" "/etc/$FINANCE" "/var/lib/$FINANCE" /proc /sys /dev /tmp /var/tmp; do
    r=""
    # A forbidden root that is itself a symlink: compare against where it really points too.
    if [ -e "$R$f" ]; then r="$(readlink -f "$R$f")"; r="${r#"$R"}"; fi
    for v in "$f" "$r"; do
      [ -n "$v" ] || continue
      case "$p" in "$v" | "$v"/*) return 0 ;; esac
      case "$v" in "$p"/*) return 0 ;; esac
    done
  done
  return 1
}
# search_paths: validates the folders of search.yml; prints "P <path>" per folder and "U <unit>" per
# mount to order after. Runs in a subshell ($(...)): die/warn reach the terminal, die aborts setup.
search_paths() {
  local file="$R/etc/assistant/search.yml" re p real mp
  re="^[[:space:]]*(-[[:space:]]+)?path:[[:space:]]*[\"']?(/[A-Za-z0-9._/-]+)[\"']?[[:space:]]*(#.*)?\$"
  # A live path: line the strict pattern does not match (such as "/" or a path with a space) is refused too:
  # the loader would reject it and the service would not start.
  { grep -E '^[^#]*(^|[^A-Za-z0-9_])path:' "$file" 2>/dev/null || true; } | while IFS= read -r p; do
    grep -Eq "$re" <<<"$p" || die "Carpeta de búsqueda no permitida: $(sed -E 's/^.*path:[[:space:]]*//' <<<"$p")"
  done || exit 1   # errexit is not inherited by $(...): fail explicitly
  { sed -nE "s|$re|\2|p" "$file" 2>/dev/null || true; } | while IFS= read -r p; do
    [ "$p" = / ] || p="${p%/}"
    case "$p/" in */./* | */../* | *//*) die "Carpeta de búsqueda no permitida: $p" ;; esac
    if in_forbidden "$p"; then die "Carpeta de búsqueda no permitida: $p"; fi
    if [ -e "$R$p" ]; then
      real="$(readlink -f "$R$p")"
      real="${real#"$R"}"
      if in_forbidden "${real:-/}"; then die "Carpeta de búsqueda no permitida: $p (apunta a $real)"; fi
      if ! runuser -u assistant -- test -r "$R$p" -a -x "$R$p"; then
        warn "El usuario assistant no puede leer $p: revisa los permisos"
      fi
      mp="$(findmnt -n -o TARGET --target "$R$p" || true)"
      if [ -n "$mp" ] && [ "$mp" != / ]; then echo "U $(systemd-escape --path --suffix=mount "$mp")"; fi
    else
      warn "La carpeta de búsqueda $p no existe (¿disco sin montar?): se indexará cuando aparezca"
    fi
    echo "P $p"
  done
}
SEARCH_OUT="$(search_paths)"
SEARCH_RO="$(sed -n 's/^P /-/p' <<<"$SEARCH_OUT" | paste -sd' ' -)"
AFTER_UNITS="$(
  { printf '%s\n' "$AFTER_UNITS"; sed -n 's/^U //p' <<<"$SEARCH_OUT"; } | sed '/^$/d' | sort -u
)"

# One rendering pipeline over the template: backup dir, search folders, then a single [Unit] section.
DROPIN="$(cat "$HERE/hardening/assistant.service.d-hardening.conf")"
if [ -n "$BACKUP_DIR" ]; then
  DROPIN="${DROPIN//@BACKUP_RW@/-$BACKUP_DIR}"
else
  DROPIN="${DROPIN// @BACKUP_RW@/}"
fi
if [ -n "$SEARCH_RO" ]; then
  DROPIN="${DROPIN//ReadOnlyPaths=@SEARCH_RO@/ReadOnlyPaths=$SEARCH_RO}"
else
  DROPIN="$(grep -v '^ReadOnlyPaths=@SEARCH_RO@$' <<<"$DROPIN")"
fi
if [ -n "$AFTER_UNITS" ]; then
  DROPIN="$DROPIN"$'\n\n[Unit]\n'"$(sed 's/^/After=/' <<<"$AFTER_UNITS")"
fi
TMP="$(mktemp)"
printf '%s\n' "$DROPIN" > "$TMP"
put 644 "$HERE/assistant.service" "$R/etc/systemd/system/assistant.service"
put 644 "$TMP" "$R/etc/systemd/system/assistant.service.d/hardening.conf"
# A regular root-owned COPY, never a link into /opt/assistant (the deploy user can write there).
put 755 "$HERE/assistant-cli.sh" "$R/usr/local/bin/assistant-cli"
chown root:assistant "$ENV_FILE"
chmod 640 "$ENV_FILE"
# Validate the drop-in BEFORE it goes live: a broken file in /etc/sudoers.d breaks sudo on a headless Pi.
SUDOERS_TMP="$(mktemp)"
cat > "$SUDOERS_TMP" <<SUDOERS
# deploy.sh runs these non-interactively over SSH (sudo -n)
$DEPLOY ALL=(root) NOPASSWD: /usr/bin/systemctl stop assistant, /usr/bin/systemctl start assistant, /usr/bin/systemctl restart assistant, /usr/bin/journalctl -u assistant -n 50 --no-pager, /usr/local/bin/assistant-cli
SUDOERS
if ! cmp -s "$SUDOERS_TMP" "$R/etc/sudoers.d/assistant-deploy" 2>/dev/null; then
  if ! visudo -cf "$SUDOERS_TMP"; then
    die "El sudoers generado no es valido; /etc/sudoers.d/assistant-deploy no se ha modificado"
  fi
  install -d -m 755 "$R/etc/sudoers.d"
  install -o root -g root -m 440 "$SUDOERS_TMP" "$R/etc/sudoers.d/assistant-deploy"
  act "/etc/sudoers.d/assistant-deploy"
fi
if [ "$ACTED" = 1 ]; then systemctl daemon-reload; fi
for u in assistant ntfy; do
  if ! systemctl is-enabled --quiet "$u" 2>/dev/null; then
    systemctl enable "$u"
    act "enabled $u"
  fi
done
if [ "$ACTED" = 1 ]; then echo "  (si el servicio assistant ya estaba en marcha: sudo systemctl restart assistant)"; fi
end_step

step "8/9 tailscale serve (:8443 -> 8001, :8444 -> 8002)"
SERVE="$(tailscale serve status 2>&1 || true)"
if ! grep -q 'http://127.0.0.1:8001' <<<"$SERVE"; then
  tailscale serve --bg --https=8443 http://127.0.0.1:8001
  act "serve :8443"
fi
if ! grep -q 'http://127.0.0.1:8002' <<<"$SERVE"; then
  tailscale serve --bg --https=8444 http://127.0.0.1:8002
  act "serve :8444"
fi
end_step

step "9/9 Exposure check"
bash "$HERE/check_assistant_exposure.sh" || echo "(Hasta el primer despliegue el puerto 8001 no escucha: ejecuta deploy.sh y vuelve a comprobar.)"
echo
echo "Hecho. Siguiente: edita /etc/assistant/assistant.env /etc/assistant/email-accounts.yml (cuentas de correo), /etc/assistant/calendar.yml (calendario) y /etc/assistant/search.yml (búsqueda) si hace falta, y ejecuta deploy desde el PC (ver INSTALL.md)."
