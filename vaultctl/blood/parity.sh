#!/usr/bin/env bash
# Parity test: Python store vs Blood store on throwaway data dirs.
# Never touches the live vault. Prints PASS/FAIL per check.
set -u
PY_PY=/home/admin/.local/share/vaultctl/venv/bin/python
APP=/home/admin/.local/share/vaultctl/app.py
BLBIN=/home/admin/projects/vaultblood/vaultblood-dev
PY_PORT=18787 BL_PORT=18788
PY=http://127.0.0.1:$PY_PORT BL=http://127.0.0.1:$BL_PORT
PW='parity-test-password-42'
rm -rf /home/admin/projects/vaultblood/.parity/vbp-py /home/admin/projects/vaultblood/.parity/vbp-bl; mkdir -p /home/admin/projects/vaultblood/.parity/vbp-py /home/admin/projects/vaultblood/.parity/vbp-bl

VAULT_PORT=$PY_PORT VAULT_DATA_DIR=/home/admin/projects/vaultblood/.parity/vbp-py "$PY_PY" "$APP" >/home/admin/projects/vaultblood/.parity/vbp-py.log 2>&1 & PY_PID=$!
VAULT_PORT=$BL_PORT VAULT_DATA_DIR=/home/admin/projects/vaultblood/.parity/vbp-bl "${BLBIN}" >/home/admin/projects/vaultblood/.parity/vbp-bl.log 2>&1 & BL_PID=$!
trap 'kill $PY_PID $BL_PID 2>/dev/null' EXIT
sleep 1.5

pass=0; fail=0
check() { # name expected actual
  if [ "$2" == "$3" ]; then pass=$((pass+1)); echo "PASS $1";
  else fail=$((fail+1)); echo "FAIL $1"; echo "   want: $2"; echo "   got : $3"; fi
}

for side in py bl; do
  base=$([ $side = py ] && echo $PY || echo $BL)
  j=/home/admin/projects/vaultblood/.parity/vbp-$side.jar
  # setup
  r=$(curl -s -c $j -o /home/admin/projects/vaultblood/.parity/vbp-$side.out -w '%{http_code}' -X POST $base/api/setup -H 'Content-Type: application/json' -d "{\"password\":\"$PW\",\"confirm\":\"$PW\"}")
  csrf=$(python3 -c "import json;print(json.load(open('/home/admin/projects/vaultblood/.parity/vbp-$side.out'))['csrf'])")
  check "$side setup 200" 200 "$r"
  # status unlocked
  r=$(curl -s -b $j $base/api/status | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['initialized'],d['unlocked'])")
  check "$side status unlocked" "True True" "$r"
  # wrong csrf -> 403
  r=$(curl -s -b $j -o /dev/null -w '%{http_code}' -X POST $base/api/entries -H "X-CSRF-Token: bad" -H 'Content-Type: application/json' -d '{"name":"X1","value":"v"}')
  check "$side bad csrf 403" 403 "$r"
  # set entry
  r=$(curl -s -b $j -o /dev/null -w '%{http_code}' -X POST $base/api/entries -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' -d '{"name":"X1","value":"hello parity","host":"api.example.com"}')
  check "$side set 200" 200 "$r"
  # get entry
  r=$(curl -s -b $j $base/api/entries/X1)
  check "$side get value" '{"name":"X1","value":"hello parity"}' "$r"
  # list
  r=$(curl -s -b $j $base/api/entries)
  check "$side list" '{"entries":["X1"],"meta":{"X1":{"host":"api.example.com","needs_approval":false,"tier_min":null}}}' "$r"
  # patch meta
  r=$(curl -s -b $j -o /dev/null -w '%{http_code}' -X PATCH $base/api/entries/X1 -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' -d '{"tier_min":"agent","needs_approval":true}')
  check "$side patch 200" 200 "$r"
  r=$(curl -s -b $j $base/api/entries)
  check "$side list after patch" '{"entries":["X1"],"meta":{"X1":{"host":"api.example.com","needs_approval":true,"tier_min":"agent"}}}' "$r"
  # invalid name
  r=$(curl -s -b $j -o /dev/null -w '%{http_code}' -X POST $base/api/entries -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' -d '{"name":"bad name","value":"v"}')
  check "$side invalid name 400" 400 "$r"
  # delete
  r=$(curl -s -b $j -o /dev/null -w '%{http_code}' -X DELETE $base/api/entries/X1 -H "X-CSRF-Token: $csrf")
  check "$side delete 200" 200 "$r"
  r=$(curl -s -b $j -o /dev/null -w '%{http_code}' $base/api/entries/X1)
  check "$side get after delete 404" 404 "$r"
  # lock
  r=$(curl -s -b $j -o /dev/null -w '%{http_code}' -X POST $base/api/lock -H "X-CSRF-Token: $csrf")
  check "$side lock 200" 200 "$r"
  r=$(curl -s -o /dev/null -w '%{http_code}' $base/api/entries)
  check "$side locked 401" 401 "$r"
  # unlock wrong -> 401
  r=$(curl -s -o /dev/null -w '%{http_code}' -X POST $base/api/unlock -H 'Content-Type: application/json' -d '{"password":"nope-nope"}')
  check "$side wrong pw 401" 401 "$r"
  # unlock right
  r=$(curl -s -c $j -o /home/admin/projects/vaultblood/.parity/vbp-$side.out -w '%{http_code}' -X POST $base/api/unlock -H 'Content-Type: application/json' -d "{\"password\":\"$PW\"}")
  check "$side unlock 200" 200 "$r"
  csrf=$(python3 -c "import json;print(json.load(open('/home/admin/projects/vaultblood/.parity/vbp-$side.out'))['csrf'])")
  # change password
  r=$(curl -s -b $j -o /dev/null -w '%{http_code}' -X POST $base/api/change-password -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' -d "{\"current\":\"$PW\",\"new\":\"${PW}9\",\"confirm\":\"${PW}9\"}")
  check "$side change-pw 200" 200 "$r"
  # old pw fails, new pw works
  r=$(curl -s -o /dev/null -w '%{http_code}' -X POST $base/api/unlock -H 'Content-Type: application/json' -d "{\"password\":\"$PW\"}")
  check "$side old pw rejected" 401 "$r"
  r=$(curl -s -o /dev/null -w '%{http_code}' -X POST $base/api/unlock -H 'Content-Type: application/json' -d "{\"password\":\"${PW}9\"}")
  check "$side new pw accepted" 200 "$r"
  # audit has records, no values
  r=$(curl -s -c $j -X POST $base/api/unlock -H 'Content-Type: application/json' -d "{\"password\":\"${PW}9\"}" >/dev/null; curl -s -b $j $base/api/audit | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['total']>0, all('value' not in e for e in d['entries']))")
  check "$side audit ok" "True True" "$r"
done

# Cross-compat: Blood reads the vault Python wrote (same PW lineage: both now use PW9)
r=$(VAULT_PORT=18789 VAULT_DATA_DIR=/home/admin/projects/vaultblood/.parity/vbp-py "${BLBIN}" >/home/admin/projects/vaultblood/.parity/vbp-bl2.log 2>&1 & sleep 1; curl -s -c /home/admin/projects/vaultblood/.parity/vbp-x.jar -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:18789/api/unlock -H 'Content-Type: application/json' -d "{\"password\":\"${PW}9\"}"; pkill -f "vbp-py" >/dev/null 2>&1; kill %2 2>/dev/null)
check "cross: Blood opens Python vault" 200 "$r"
# Cross-compat: Python reads the vault Blood wrote
r=$(VAULT_PORT=18790 VAULT_DATA_DIR=/home/admin/projects/vaultblood/.parity/vbp-bl "$PY_PY" "$APP" >/home/admin/projects/vaultblood/.parity/vbp-py2.log 2>&1 & sleep 1.5; curl -s -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:18790/api/unlock -H 'Content-Type: application/json' -d "{\"password\":\"${PW}9\"}"; kill %2 2>/dev/null)
check "cross: Python opens Blood vault" 200 "$r"

echo "---"; echo "pass=$pass fail=$fail"
[ $fail -eq 0 ]
