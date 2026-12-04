#!/usr/bin/env bash
# test-reap-diagnose.sh - the orphaned `devicectl diagnose` collector is reaped however a
# phone's WDA run ends. No phone, no xcodebuild, no iproxy: the collectors are `sleep`
# processes renamed to `devicectl diagnose --devices <fake udid>`, and the run is either a
# throwaway screen session or wda-device.sh driving stubbed xcodebuild / iproxy / idevice_id.
# Only processes carrying this test's fake udids are ever killed.
#
# Usage: test-reap-diagnose.sh [-v]
# Exit:  0 all cases pass, 1 a case failed.

set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERBOSE=""; [[ "${1:-}" == "-v" ]] && VERBOSE=1
T="$(mktemp -d -t test-reap-diagnose)"
FAKE="0000FFFF-$(printf '%016X' $$)"        # never a real phone: 0000FFFF is no Apple chip id
OTHER="0000FFFE-$(printf '%016X' $$)"
cleanup() {
  pkill -f "devicectl diagnose --devices $FAKE" 2>/dev/null
  pkill -f "devicectl diagnose --devices $OTHER" 2>/dev/null
  pkill -f "reap-diagnose.sh $FAKE" 2>/dev/null
  pkill -f "devicectl list devices --devices $FAKE" 2>/dev/null
  pkill -f "bash -c pkill -f devicectl diagnose --devices $FAKE" 2>/dev/null
  screen -S "reaptest-$$" -X quit >/dev/null 2>&1
  screen -S "wda-${FAKE:0:8}" -X quit >/dev/null 2>&1
  screen -S "iproxy-${FAKE:0:8}" -X quit >/dev/null 2>&1
  rm -rf "$T"
}
trap cleanup EXIT

PASS=0; FAIL=0
ok()  { PASS=$((PASS + 1)); echo "PASS  $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL  $1"; }
# collector <udid> - a stand-in collector; prints its pid
collector() { ( exec -a "devicectl diagnose --devices $1" sleep 120 ) >/dev/null 2>&1 & echo $!; }
alive() { kill -0 "$1" 2>/dev/null; }
# gone_within <pid> <seconds>
gone_within() { local i; for ((i = 0; i < $2 * 4; i++)); do alive "$1" || return 0; sleep 0.25; done; return 1; }

# --- reap-diagnose.sh on its own ---------------------------------------------------------
screen -dmS "reaptest-$$" sleep 5
RUN="$(screen -ls | grep -oE "[0-9]+\.reaptest-$$" | cut -d. -f1)"
REAP_INTERVAL=1 REAP_TAIL=4 "$HERE/reap-diagnose.sh" "$FAKE" "$RUN" > "$T/reaper.log" 2>&1 &
REAPER=$!
sleep 1
C1="$(collector "$FAKE")"; C2="$(collector "$OTHER")"
gone_within "$C1" 3 && ok "a collector for the phone dies while the run lives" || bad "collector $C1 survived during the run"
alive "$C2" && ok "a collector for another phone is left alone" || bad "collector $C2 for $OTHER was killed"
kill "$C2" 2>/dev/null
while alive "$RUN"; do sleep 0.25; done
sleep 1
C3="$(collector "$FAKE")"
gone_within "$C3" 3 && ok "a collector spawned after the run ended dies in the tail" || bad "collector $C3 survived the tail"
gone_within "$REAPER" 8 && ok "the reaper exits after its tail" || bad "the reaper $REAPER is still running after its tail"
C4="$(collector "$FAKE")"; sleep 1.5
alive "$C4" && ok "nothing reaps once the reaper is gone (it does not linger)" || bad "collector $C4 died with no reaper running"
kill "$C4" 2>/dev/null
grep -q "killed 'devicectl diagnose --devices $FAKE' pid $C1" "$T/reaper.log" && ok "kills are logged" || bad "no log line for $C1: $(cat "$T/reaper.log")"
[[ -n "$VERBOSE" ]] && sed 's/^/      | /' "$T/reaper.log"

# --- wda-device.sh: a run that ends by itself -------------------------------------------
# The 2026-11-20 path: the test run fails on its own, xcodebuild leaves a collector behind
# and exits; nobody calls --stop.
mkdir -p "$T/bin" "$T/home/package/WebDriverAgent.xcodeproj" "$T/home/package/WebDriverAgentRunner"
VERSION="$(grep -m1 '^WDA_VERSION=' "$HERE/wda-device.sh" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+')"
printf '{\n  "version": "%s",\n}\n' "$VERSION" > "$T/home/package/package.json"
touch "$T/home/package/WebDriverAgent.xcodeproj/project.pbxproj"
echo "    [FBConfiguration.sharedInstance configureDefaultKeyboardPreferences];" > "$T/home/package/WebDriverAgentRunner/UITestingUITests.m"
cat > "$T/bin/idevice_id" <<EOF
#!/bin/bash
echo "$FAKE"
EOF
cat > "$T/bin/iproxy" <<'EOF'
#!/bin/bash
exec sleep 60
EOF
cat > "$T/bin/xcodebuild" <<EOF
#!/bin/bash
# a run that fails by itself and leaves its collector behind; the real collector outlives the
# screen's hangup (2026-11-20: found with parent 1), so this one ignores SIGHUP too
echo "\$*" > "$T/xcodebuild.args"
( trap '' HUP; exec -a "devicectl diagnose --devices $FAKE" sleep 120 ) >/dev/null 2>&1 &
echo "\$!" > "$T/collector.pid"
sleep 2
echo "** TEST FAILED **"
exit 65
EOF
chmod +x "$T/bin/"*
PORT=""
for p in $(seq 8299 -1 8280); do lsof -nP -iTCP:"$p" -sTCP:LISTEN >/dev/null 2>&1 || { PORT="$p"; break; }; done
OUT="$(PATH="$T/bin:$PATH" WDA_DEVICE_HOME="$T/home" "$HERE/wda-device.sh" "$FAKE" --team TESTTEAM --port "$PORT" --timeout 20 2>&1)"
RC=$?
[[ -n "$VERBOSE" ]] && printf '%s\n' "$OUT" | sed 's/^/      | /'
[[ "$RC" == 1 ]] && grep -q "the xcodebuild test run ended" <<< "$OUT" \
  && ok "wda-device.sh reports the run that ended by itself" || bad "wda-device.sh exit $RC: $OUT"
COLL="$(cat "$T/collector.pid" 2>/dev/null)"
if [[ -z "$COLL" ]]; then
  bad "the stub xcodebuild never ran"
else
  gone_within "$COLL" 12 && ok "its leftover collector is reaped without --stop" || bad "collector $COLL is still alive"
fi
grep -q "killed 'devicectl diagnose --devices $FAKE'" "$T/home/wda-$FAKE-reaper.log" 2>/dev/null \
  && ok "the reaper logged to <home>/wda-<udid>-reaper.log" || bad "no kill in $T/home/wda-$FAKE-reaper.log"
for ((i = 0; i < 60; i++)); do pgrep -f "reap-diagnose.sh $FAKE" >/dev/null || break; sleep 0.25; done
pgrep -f "reap-diagnose.sh $FAKE" >/dev/null && bad "the run's reaper is still running" || ok "the run's reaper has exited"
grep -q -- "-collect-test-diagnostics never" "$T/xcodebuild.args" 2>/dev/null \
  && ok "the run asks xcodebuild for no test diagnostics" || bad "xcodebuild args: $(cat "$T/xcodebuild.args" 2>/dev/null)"

# --- diagnose-guard.sh: the Mac-wide sweep for runs that bypassed wda-device.sh ----------
G1="$(collector "$FAKE")"
G2="$( ( exec -a "devicectl list devices --devices $FAKE" sleep 120 ) >/dev/null 2>&1 & echo $! )"
G3="$( ( exec -a "bash -c pkill -f devicectl diagnose --devices $FAKE" sleep 120 ) >/dev/null 2>&1 & echo $! )"
sleep 1
OUT="$("$HERE/diagnose-guard.sh" 2>&1)"
alive "$G1" && ok "the guard leaves a collector younger than its minimum age" || bad "the guard killed a young collector $G1"
OUT="$(DIAGNOSE_GUARD_MIN_AGE=0 "$HERE/diagnose-guard.sh" 2>&1)"
gone_within "$G1" 4 && ok "the guard kills a collector past its minimum age" || bad "collector $G1 survived the guard: $OUT"
grep -q "killed devicectl diagnose pid $G1" <<< "$OUT" && ok "the guard logs its kill" || bad "guard output: $OUT"
alive "$G2" && ok "the guard leaves other devicectl commands alone" || bad "the guard killed devicectl list $G2"
alive "$G3" && ok "the guard leaves a shell that only mentions the words" || bad "the guard killed shell stand-in $G3"
kill "$G2" "$G3" 2>/dev/null

# --- wda-device.sh --wifi: no cable, WDA on the address the run prints --------------------
# The phone is paired only over the network (devicectl lists it, idevice_id does not), and the
# stub run serves /status on a local port it announces as ServerURLHere - as the real one
# announces http://<phone-ip>:8100.
WPORT=""
for p in $(seq 8279 -1 8260); do lsof -nP -iTCP:"$p" -sTCP:LISTEN >/dev/null 2>&1 || { WPORT="$p"; break; }; done
mkdir -p "$T/wbin"
printf '#!/bin/bash\nexit 0\n' > "$T/wbin/idevice_id"
cat > "$T/wbin/xcrun" <<EOS
#!/bin/bash
[ "\$1 \$2 \$3" = "devicectl list devices" ] && { echo "Test Phone   $FAKE (UDID)   available (paired)   iPhone 12   physical"; exit 0; }
exit 0
EOS
cat > "$T/wbin/xcodebuild" <<EOS
#!/bin/bash
echo "ServerURLHere->http://127.0.0.1:$WPORT<-ServerURLHere"
exec python3 -c 'import http.server, json
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        v = {"ready": True, "build": {"time": "stub"}} if self.path == "/status" else {"bundleId": "com.example.app", "pid": 7}
        b = json.dumps({"value": v, "sessionId": "W1"}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)
http.server.HTTPServer(("127.0.0.1", $WPORT), H).serve_forever()'
EOS
chmod +x "$T/wbin/"*
OUT="$(PATH="$T/wbin:$T/bin:$PATH" WDA_DEVICE_HOME="$T/home" "$HERE/wda-device.sh" "$FAKE" --wifi --team TESTTEAM --timeout 20 2>&1)"; RC=$?
[[ -n "$VERBOSE" ]] && printf '%s\n' "$OUT" | sed 's/^/      | /'
[[ "$RC" == 0 ]] && grep -q "WDA UP for $FAKE over Wi-Fi after [0-9]*s: http://127.0.0.1:$WPORT" <<< "$OUT" \
  && ok "--wifi: up on the run's own ServerURLHere address, no iproxy" || bad "--wifi exit $RC: $OUT"
[[ "$(cat "$T/home/wda-$FAKE.url" 2>/dev/null)" == "http://127.0.0.1:$WPORT" ]] && ok "--wifi: the address is recorded" || bad "--wifi: no url file"
screen -ls 2>/dev/null | grep -q "iproxy-${FAKE:0:8}" && bad "--wifi started an iproxy screen" || ok "--wifi: no iproxy screen"
OUT="$(PATH="$T/wbin:$T/bin:$PATH" WDA_DEVICE_HOME="$T/home" SIM_UDID="$FAKE" "$HERE/sim-ui.sh" foreground 2>&1)"; RC=$?
[[ "$RC" == 0 ]] && grep -q "over Wi-Fi at http://127.0.0.1:$WPORT" <<< "$OUT" && grep -q "^com.example.app pid 7" <<< "$OUT" \
  && ok "sim-ui.sh drives the phone at the recorded address" || bad "sim-ui.sh exit $RC: $OUT"
OUT="$(PATH="$T/wbin:$T/bin:$PATH" WDA_DEVICE_HOME="$T/home" "$HERE/wda-device.sh" "$FAKE" --status 2>&1)"; RC=$?
[[ "$RC" == 0 ]] && grep -q "WDA UP for $FAKE over Wi-Fi" <<< "$OUT" && ok "--status names the Wi-Fi run" || bad "--status exit $RC: $OUT"
OUT="$(PATH="$T/wbin:$T/bin:$PATH" WDA_DEVICE_HOME="$T/home" "$HERE/wda-device.sh" "$FAKE" --team TESTTEAM 2>&1)"; RC=$?
grep -q "It IS paired over the network.*--wifi" <<< "$OUT" && ok "a USB start on a Wi-Fi-only phone points at --wifi" || bad "USB start: $OUT"
PATH="$T/wbin:$T/bin:$PATH" WDA_DEVICE_HOME="$T/home" "$HERE/wda-device.sh" "$FAKE" --wifi --stop >/dev/null 2>&1
[[ ! -e "$T/home/wda-$FAKE.url" ]] && ok "--stop removes the recorded address" || bad "--stop left $T/home/wda-$FAKE.url"
pkill -f "127.0.0.1\", $WPORT" 2>/dev/null
# A USB run whose cable was pulled: the phone is only paired now, and --stop must still end
# the two screens on this Mac (2026-12-04 it refused with "not a plugged-in physical iPhone").
screen -dmS "iproxy-${FAKE:0:8}" sleep 120
OUT="$(PATH="$T/wbin:$T/bin:$PATH" WDA_DEVICE_HOME="$T/home" "$HERE/wda-device.sh" "$FAKE" --stop 2>&1)"; RC=$?
[[ "$RC" == 0 ]] && grep -q "stopped screen iproxy-${FAKE:0:8}" <<< "$OUT" && ! screen -ls 2>/dev/null | grep -q "iproxy-${FAKE:0:8}" \
  && ok "--stop ends a USB run after the cable is pulled" || bad "--stop with the cable out: exit $RC: $OUT"
screen -S "iproxy-${FAKE:0:8}" -X quit >/dev/null 2>&1

echo
echo "$PASS passed, $FAIL failed"
(( FAIL == 0 ))
