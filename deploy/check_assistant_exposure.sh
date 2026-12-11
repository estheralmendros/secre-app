#!/usr/bin/env bash
# Read-only exposure check of the assistant, plus the finance app's own check.
#   sudo bash /opt/assistant/deploy/check_assistant_exposure.sh
# Prints PASS / FAIL per line; exits 1 on any FAIL.
set -uo pipefail   # no -e: every check runs and reports

BANK_CHECK="${BANK_CHECK:-/opt/bank/deploy/hardening/check_exposure.sh}"
FAILS=0
pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; FAILS=$((FAILS + 1)); }

LISTEN="$(ss -ltnH 2>/dev/null || true)"

# 1 and 2. Ports 8001 (API) and 8002 (ntfy) listen on 127.0.0.1 only (nothing listening is a FAIL).
check_port() {   # check_port <n> <port> <what>
  local addrs
  addrs="$(awk -v p=":$2\$" '$4 ~ p {print $4}' <<<"$LISTEN" | sort -u)"
  if [ -z "$addrs" ]; then
    fail "$1 nada escucha en el puerto $2 ($3 parado?)"
  elif [ "$addrs" = "127.0.0.1:$2" ]; then
    pass "$1 puerto $2 solo en 127.0.0.1"
  else
    fail "$1 puerto $2 en: $(tr '\n' ' ' <<<"$addrs")"
  fi
}
check_port 1 8001 "assistant"
check_port 2 8002 "ntfy"

# serve_target <https-port>: the proxy target listed under that port's block of `tailscale serve status`.
serve_target() {
  awk -v p=":$1\$" '/^https?:\/\// { inblock = ($1 ~ p) } inblock && /proxy/ { print $NF; exit }'
}

# 3. tailscale serve proxies to both, and there is no Funnel.
serve="$(tailscale serve status 2>&1 || true)"
funnel="$(tailscale funnel status 2>&1 || true)"
if grep -qi 'funnel on' <<<"$funnel"; then
  fail "3 tailscale Funnel activo"
elif [ "$(serve_target 8443 <<<"$serve")" != "http://127.0.0.1:8001" ] ||
  [ "$(serve_target 8444 <<<"$serve")" != "http://127.0.0.1:8002" ]; then
  fail "3 tailscale serve debe enviar :8443 a http://127.0.0.1:8001 y :8444 a http://127.0.0.1:8002"
else
  pass "3 sin Funnel; tailscale serve apunta a 127.0.0.1:8001 y 127.0.0.1:8002"
fi

# 4. The finance app's check must pass too: never skipped silently.
if [ ! -x "$BANK_CHECK" ]; then
  fail "4 No se encuentra check_exposure.sh de la app de finanzas: no se puede verificar que sigue intacta."
elif "$BANK_CHECK"; then
  pass "4 la comprobacion de la app de finanzas pasa"
else
  fail "4 la comprobacion de la app de finanzas (check_exposure.sh) ha fallado"
fi

if [ "$FAILS" -gt 0 ]; then
  echo "$FAILS comprobacion(es) FAIL"
  exit 1
fi
echo "Todo PASS"
