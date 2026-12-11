#!/usr/bin/env bash
# Tests for deploy/check_assistant_exposure.sh with canned `ss` and `tailscale` output.
#   bash deploy/tests/test_check_exposure.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$HERE/../check_assistant_exposure.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
FAKEBIN="$WORK/bin"
mkdir -p "$FAKEBIN"

# ss prints $SS_OUT; tailscale prints $TS_SERVE or $TS_FUNNEL; the bank check is $WORK/bank_check.sh.
printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$SS_OUT"\n' > "$FAKEBIN/ss"
printf '#!/usr/bin/env bash\ncase "$1" in serve) printf "%%s\\n" "$TS_SERVE" ;; funnel) printf "%%s\\n" "$TS_FUNNEL" ;; esac\n' > "$FAKEBIN/tailscale"
chmod +x "$FAKEBIN/ss" "$FAKEBIN/tailscale"

GOOD_SS=$'LISTEN 0 100 127.0.0.1:8001 0.0.0.0:*\nLISTEN 0 100 127.0.0.1:8002 0.0.0.0:*'
GOOD_SERVE=$'https://pi.ts.net:8443 (tailnet only)\n|-- / proxy http://127.0.0.1:8001\nhttps://pi.ts.net:8444 (tailnet only)\n|-- / proxy http://127.0.0.1:8002'
GOOD_FUNNEL="No serve config"

PASS=0
FAIL=0
NAME=""
OUT=""
RC=0

bank_script() {   # bank_script <exit code>|missing
  rm -f "$WORK/bank_check.sh"
  [ "$1" = missing ] && return
  printf '#!/usr/bin/env bash\necho "bank check ran"\nexit %s\n' "$1" > "$WORK/bank_check.sh"
  chmod +x "$WORK/bank_check.sh"
}
run() {
  OUT="$(PATH="$FAKEBIN:/usr/bin:/bin" SS_OUT="$SS_OUT" TS_SERVE="$TS_SERVE" TS_FUNNEL="$TS_FUNNEL" \
    BANK_CHECK="$WORK/bank_check.sh" bash "$SCRIPT" 2>&1)"
  RC=$?
}
failed() { echo "FAIL  $NAME: $*"; echo "$OUT" | sed 's/^/      /'; FAIL=$((FAIL + 1)); }
check() { if ! eval "$1"; then failed "$1"; return 1; fi; }
t() { NAME="$1"; SS_OUT="$GOOD_SS"; TS_SERVE="$GOOD_SERVE"; TS_FUNNEL="$GOOD_FUNNEL"; bank_script 0; }
done_t() { echo "ok    $NAME"; PASS=$((PASS + 1)); }

t "everything fine: PASS lines, bank check propagated, exit 0"
run
check '[ "$RC" = 0 ]' && check '[ "$(grep -c "^PASS" <<<"$OUT")" -ge 4 ]' && check '! grep -q "^FAIL" <<<"$OUT"' &&
check 'grep -q "bank check ran" <<<"$OUT"' && done_t

t "check 1: nothing on 8001 is FAIL (assistant stopped)"
SS_OUT="LISTEN 0 100 127.0.0.1:8002 0.0.0.0:*"
run
check '[ "$RC" = 1 ]' && check 'grep -q "^FAIL.*8001" <<<"$OUT"' && done_t

t "check 1: 8001 on 0.0.0.0 is FAIL"
SS_OUT=$'LISTEN 0 100 0.0.0.0:8001 0.0.0.0:*\nLISTEN 0 100 127.0.0.1:8002 0.0.0.0:*'
run
check '[ "$RC" = 1 ]' && check 'grep -q "^FAIL.*8001" <<<"$OUT"' && done_t

t "check 2: 8002 on [::] is FAIL"
SS_OUT=$'LISTEN 0 100 127.0.0.1:8001 0.0.0.0:*\nLISTEN 0 100 [::]:8002 [::]:*'
run
check '[ "$RC" = 1 ]' && check 'grep -q "^FAIL.*8002" <<<"$OUT"' && done_t

t "check 2: nothing on 8002 is FAIL"
SS_OUT="LISTEN 0 100 127.0.0.1:8001 0.0.0.0:*"
run
check '[ "$RC" = 1 ]' && check 'grep -q "^FAIL.*8002" <<<"$OUT"' && done_t

t "check 3: serve status without the 8002 proxy is FAIL"
TS_SERVE=$'https://pi.ts.net:8443 (tailnet only)\n|-- / proxy http://127.0.0.1:8001'
run
check '[ "$RC" = 1 ]' && check 'grep -q "^FAIL.*serve" <<<"$OUT"' && done_t

t "check 3: swapped :8443 / :8444 targets are FAIL"
TS_SERVE=$'https://pi.ts.net:8443 (tailnet only)\n|-- / proxy http://127.0.0.1:8002\nhttps://pi.ts.net:8444 (tailnet only)\n|-- / proxy http://127.0.0.1:8001'
run
check '[ "$RC" = 1 ]' && check 'grep -q "^FAIL.*serve" <<<"$OUT"' && done_t

t "check 3: Funnel on is FAIL"
TS_FUNNEL="https://pi.ts.net:8443 (Funnel on)"
run
check '[ "$RC" = 1 ]' && check 'grep -q "^FAIL.*Funnel" <<<"$OUT"' && done_t

t "check 4: a failing finance-app check makes this one exit 1"
bank_script 1
run
check '[ "$RC" = 1 ]' && check 'grep -q "^FAIL.*finanzas" <<<"$OUT"' && done_t

t "check 4: a missing finance-app check is FAIL, never skipped"
bank_script missing
run
check '[ "$RC" = 1 ]' && check 'grep -q "^FAIL.*No se encuentra check_exposure.sh de la app de finanzas: no se puede verificar que sigue intacta." <<<"$OUT"' && done_t

echo "----"
echo "$PASS passed, $FAIL failed"
[ "$FAIL" = 0 ]
