#!/bin/bash
# test-wda-diagnostics.sh - the WDA failure branches of sim-ui.sh and the wda-sim.sh gate,
# run against stubbed xcrun/curl/lsof/ps/pgrep/open so that no simulator is touched and a
# failure that would need breaking a live runner is still exercised. Prints one line per
# case and exits non-zero when any expectation fails.
#
#   test-wda-diagnostics.sh            # all cases
#   test-wda-diagnostics.sh -v         # also print each case's full output
#
# The live halves (a fresh simulator without the runner, the healthy path, repeated
# ensure) cannot be faked meaningfully and are run by hand on a disposable simulator.

set -uo pipefail
# The cases set the port and device themselves; inherited values from the caller's shell
# changed what "the default port" meant and failed default_port_* (2026-11-14, 8 of 8).
unset WDA_PORT SIM_UDID SIMUI_TYPE_DELAY

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERBOSE=""; [ "${1:-}" = "-v" ] && VERBOSE=1
FX="$(mktemp -d -t wda-fixture)"
trap 'rm -rf "$FX"' EXIT

TARGET="11111111-1111-1111-1111-111111111111"
OTHER="22222222-2222-2222-2222-222222222222"
BIN="$FX/bin"; mkdir -p "$BIN"

cat > "$BIN/xcrun" <<'EOF'
#!/bin/bash
[ "$1" = devicectl ] && exit 0
shift
case "$1 ${2:-} ${3:-}" in
  "list devices booted") for u in $FX_BOOTED; do echo "    iPhone 17 Pro ($u) (Booted)"; done ;;
  "list devices -j")
    printf '{"devices":{"com.apple.CoreSimulator.SimRuntime.iOS-26-2":['
    sep=""; for u in $FX_BOOTED; do printf '%s{"udid":"%s","state":"Booted"}' "$sep" "$u"; sep=","; done
    printf ']}}\n' ;;
  "list devices "*) for u in $FX_BOOTED; do echo "    iPhone 17 Pro ($u) (Booted)"; done ;;
  get_app_container*)
    case "$FX_INSTALL" in
      installed) echo "/fx/Devices/$2/data/Containers/Bundle/Application/X/WebDriverAgentRunner-Runner.app" ;;
      absent) echo "An error was encountered processing the command (domain=NSPOSIXErrorDomain, code=2):" >&2
              echo "No such file or directory" >&2; exit 2 ;;
      *) echo "An error was encountered processing the command (domain=com.apple.CoreSimulator.SimError, code=405):" >&2
         echo "Unable to lookup in current state: Shutdown" >&2; exit 149 ;;
    esac ;;
  launch*) [ -n "${FX_LAUNCH_OUT:-}" ] && echo "$FX_LAUNCH_OUT" >&2; exit "${FX_LAUNCH_RC:-0}" ;;
  install*) exit 0 ;;
  getenv*) exit 1 ;;
  # io <udid> recordVideo ... <out>: FX_REC=busy = the slot is taken; else record until SIGINT
  io*) out="${@: -1}"
       if [ "${FX_REC:-}" = busy ]; then echo "The operation couldn't be completed. A recording is already in progress" >&2; exit 16; fi
       # python, not a bash trap: a background job of a script starts with SIGINT ignored, and
       # bash cannot trap a signal ignored on entry (simctl itself installs its own handler).
       exec python3 -c 'import signal, sys, time
def stop(*_):
    if sys.argv[2] != "empty": open(sys.argv[1], "w").write("video")
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
while True: time.sleep(0.1)' "$out" "${FX_REC:-}" ;;
  *) echo "xcrun stub: unhandled: simctl $*" >&2; exit 99 ;;
esac
EOF

cat > "$BIN/lsof" <<'EOF'
#!/bin/bash
port="$(printf '%s\n' "$*" | grep -oE 'tcp:[0-9]+' | cut -d: -f2)"
for l in $FX_LISTEN; do [ "${l%%:*}" = "$port" ] && { echo $((50000 + port)); exit 0; }; done
exit 1
EOF

cat > "$BIN/ps" <<'EOF'
#!/bin/bash
case "$*" in *lstart*) [ -n "${FX_LSTART:-}" ] && echo "$FX_LSTART"; exit 0 ;; esac
pid="${@: -1}"; port=$((pid - 50000))
for l in $FX_LISTEN; do
  [ "${l%%:*}" = "$port" ] || continue
  owner="${l#*:}"
  if [ "$owner" = "?" ]; then echo "/usr/bin/some-daemon"; else
    echo "/Users/x/Library/Developer/CoreSimulator/Devices/$owner/data/Containers/Bundle/Application/X/WebDriverAgentRunner-Runner.app/WebDriverAgentRunner-Runner"; fi
done
EOF

cat > "$BIN/curl" <<'EOF'
#!/bin/bash
url="${@: -1}"; for a in "$@"; do case "$a" in http://*) url="$a" ;; esac; done
port="$(printf '%s\n' "$url" | sed -nE 's#http://localhost:([0-9]+).*#\1#p')"
post=""; case " $* " in *" -X POST "*) post=1 ;; esac
del=""; case " $* " in *" -X DELETE "*) del=1 ;; esac
[ -n "${FX_CALLS:-}" ] && echo "${post:+POST }${del:+DELETE }$url" >> "$FX_CALLS"
for l in $FX_LISTEN; do
  [ "${l%%:*}" = "$port" ] || continue
  # FX_STATUS_SID: the session WDA holds now (a file, so a case can change it mid-run).
  # FX_VOID: a file listing session ids WDA has forgotten ("invalid session id").
  sid="$(printf '%s\n' "$url" | sed -nE 's#.*/session/([^/]+)/.*#\1#p')"
  if [ -n "$post" ] && [ -n "$sid" ] && [ -n "${FX_SWAP:-}" ] && [ -f "$FX_SWAP" ]; then
    rm -f "$FX_SWAP"; echo "$sid" >> "$FX_VOID"; echo S10 > "$FX_STATUS_SID"
  fi
  if [ -n "$sid" ] && [ -n "${FX_VOID:-}" ] && grep -qx "$sid" "$FX_VOID" 2>/dev/null; then
    echo '{"value":{"error":"invalid session id","message":"Session does not exist"},"sessionId":null}'; exit 0
  fi
  case "$url" in
    */status) cur=""; [ -n "${FX_STATUS_SID:-}" ] && cur="$(cat "$FX_STATUS_SID" 2>/dev/null)"
              if [ -n "$cur" ]; then echo "{\"value\":{\"ready\":true},\"sessionId\":\"$cur\"}"; else echo '{"value":{"ready":true},"sessionId":null}'; fi ;;
    */session) echo '{"value":{"sessionId":"S1"}}' ;;
    */orientation)
      if [ -n "$post" ]; then echo "${FX_ROTATE_RESP:-{\"value\":null\}}"
      else echo "{\"value\":\"${FX_ORIENT:-PORTRAIT}\"}"; fi ;;
    */wda/activeAppInfo) if [ -n "${FX_APPINFO:-}" ]; then echo "$FX_APPINFO"; else echo '{"value":{}}'; fi ;;
    */source*) [ -n "${FX_SOURCE_EMPTY:-}" ] && exit 28
               echo '{"value":{"type":"XCUIElementTypeApplication","label":"Home","rect":{"x":0,"y":0,"width":402,"height":874},"isVisible":"1","children":[{"type":"XCUIElementTypeIcon","label":"Maps","rect":{"x":20,"y":80,"width":64,"height":64},"isVisible":"1"}]}}' ;;
    *) echo '{"value":{}}' ;;
  esac
  exit 0
done
exit 7
EOF

cat > "$BIN/pgrep" <<'EOF'
#!/bin/bash
[ "${FX_SIMPROC:-no}" = yes ] && [ "${@: -1}" = Simulator ] && { echo 4242; exit 0; }
exit 1
EOF

cat > "$BIN/open" <<'EOF'
#!/bin/bash
[ "${FX_SIMAPP:-no}" = yes ] && exit 0
echo "Unable to find application named 'Simulator'" >&2; exit 1
EOF

printf '#!/bin/bash\nexit 0\n' > "$BIN/sleep"
printf '#!/bin/bash\necho "Simulator - iPhone 17 Pro"\n' > "$BIN/osascript"
printf '#!/bin/bash\necho arm64\n' > "$BIN/lipo"
chmod +x "$BIN"/*

# A runner copy "installed on the other simulator", in the layout CoreSimulator uses.
ROOT="$FX/devices"
APP="$ROOT/$OTHER/data/Containers/Bundle/Application/AAAA/WebDriverAgentRunner-Runner.app"
mkdir -p "$APP" "$FX/empty"
touch "$APP/WebDriverAgentRunner-Runner"
plutil -create xml1 "$APP/Info.plist"
plutil -insert CFBundleIdentifier -string com.facebook.WebDriverAgentRunner.xctrunner "$APP/Info.plist"
plutil -insert CFBundleExecutable -string WebDriverAgentRunner-Runner "$APP/Info.plist"
plutil -insert DTPlatformName -string iphonesimulator "$APP/Info.plist"
plutil -insert MinimumOSVersion -string 13.0 "$APP/Info.plist"

FAILS=0
# case NAME EXPECTED_RC 'must-match regex' 'must-not-match regex' -- command...
# (env for the case is passed in front of the call)
case_() {
  local name="$1" want_rc="$2" must="$3" mustnot="$4"; shift 5
  local out rc ok=1 why=""
  out="$(env PATH="$BIN:$PATH" WDA_SIM_SEARCH_ROOT="${FX_ROOT:-$ROOT}" WDA_SIM_DERIVED="$FX/no-build" \
         SIMUI_NO_CACHE=1 "$@" 2>&1)"; rc=$?
  [ "$rc" = "$want_rc" ] || { ok=""; why="exit $rc, wanted $want_rc"; }
  if [ -n "$must" ] && ! printf '%s\n' "$out" | grep -qE -- "$must"; then ok=""; why="${why:+$why; }missing /$must/"; fi
  if [ -n "$mustnot" ] && printf '%s\n' "$out" | grep -qE -- "$mustnot"; then ok=""; why="${why:+$why; }unexpected /$mustnot/"; fi
  if [ -n "$ok" ]; then echo "PASS $name (exit $rc)"; else echo "FAIL $name: $why"; FAILS=$((FAILS + 1)); fi
  if [ -n "$VERBOSE" ] || [ -z "$ok" ]; then printf '%s\n' "$out" | sed 's/^/    | /'; fi
}

S="$HERE/sim-ui.sh"; G="$HERE/wda-sim.sh"
export FX_BOOTED="$TARGET $OTHER"

FX_INSTALL=absent FX_LISTEN="" FX_LAUNCH_OUT="Simulator device failed to launch com.facebook.WebDriverAgentRunner.xctrunner." FX_LAUNCH_RC=4 \
case_ runner_missing 1 "com.facebook.WebDriverAgentRunner.xctrunner is NOT installed on $TARGET.*" "open -a Simulator|Possible cause" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all
FX_INSTALL=absent FX_LISTEN="" \
case_ runner_missing_install_cmd 1 "^    xcrun simctl install $TARGET $APP$" "" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all
FX_INSTALL=absent FX_LISTEN="" FX_ROOT="$FX/empty" \
case_ bundle_unavailable 1 "No usable simulator runner bundle was found" "xcrun simctl install|Bundle/Application" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all
FX_INSTALL=installed FX_LISTEN="" FX_SIMAPP=no \
case_ present_but_fails_no_simulator_app 1 "is installed on $TARGET, so the runner exists but did not come up" "open -a Simulator|NOT installed" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all
FX_INSTALL=installed FX_LISTEN="" FX_SIMAPP=yes FX_SIMPROC=no \
case_ present_but_fails_simulator_app_closed 1 "Possible cause \(not proven\)[^$]*|open -a Simulator --args -CurrentDeviceUDID $TARGET" "NOT installed" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all
FX_INSTALL=error FX_LISTEN="" \
case_ inspection_fails 1 "Could not inspect whether .* is installed on $TARGET" "NOT installed|No usable" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all
FX_INSTALL=absent FX_LISTEN="8100:$OTHER" \
case_ other_sims_wda_on_8100_runner_missing 1 "NOT installed on $TARGET" "WDA_PORT=8100|runner is installed and running|belongs to simulator" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all
FX_INSTALL=installed FX_LISTEN="8100:$OTHER" \
case_ other_sims_wda_on_8100_runner_present 1 "The WDA answering on :8100 belongs to simulator $OTHER - it says nothing about $TARGET" "Re-run with WDA_PORT=8100|runner is installed and running" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all
FX_INSTALL=installed FX_LISTEN="8100:$TARGET" \
case_ own_wda_on_8100 1 "This simulator's WDA IS answering on the default :8100.*|Re-run with WDA_PORT=8100" "" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all
FX_INSTALL=absent FX_LISTEN="8100:$OTHER" \
case_ default_port_owned_by_other_runner_missing 1 ":8100 is WebDriverAgent for simulator $OTHER, not $TARGET" "Start one on a free port|^\[" -- \
  env SIM_UDID=$TARGET "$S" elements
FX_INSTALL=absent FX_LISTEN="8100:$OTHER" \
case_ default_port_owned_by_other_names_missing_runner 1 "NOT installed on $TARGET" "" -- \
  env SIM_UDID=$TARGET "$S" elements
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" \
case_ healthy 0 '"label":"Maps"' "ERROR" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all

# A tap on this repo's app after a source edit it only got through fast refresh. The app
# "started" at FX_LSTART; one repo file is touched an hour later, one is not.
HOT="$FX/hot-repo"; mkdir -p "$HOT/.simulator-verify" "$HOT/src" "$HOT/node_modules/x"
printf -- '- **bundle id**: `com.example.app`\n' > "$HOT/.simulator-verify/config.md"
echo 'x' > "$HOT/src/old.tsx"; echo 'x' > "$HOT/src/edited.tsx"; echo 'x' > "$HOT/node_modules/x/index.js"
git -C "$HOT" init -q
START="Mon Nov  2 10:00:00 2026"
touch -t 202611020900 "$HOT/src/old.tsx"; touch -t 202611021100 "$HOT/src/edited.tsx" "$HOT/node_modules/x/index.js"
HOT_APP='{"value":{"bundleId":"com.example.app","pid":777}}'
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_APPINFO="$HOT_APP" FX_LSTART="$START" \
case_ hot_tap_warns 0 "WARN: 1 source file\(s\) in .*hot-repo changed after com\.example\.app \(pid 777\) started at 10:00:00, e\.g\. src/edited\.tsx\.$" "node_modules|old\.tsx" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 SIMUI_REPO="$HOT" "$S" tap 100 100
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_APPINFO="$HOT_APP" FX_LSTART="$START" \
case_ hot_warns_once_per_batch 0 "^tapped 100,100$" "" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 SIMUI_REPO="$HOT" "$S" do 'tap 100 100' 'tap 120 120'
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_APPINFO="$HOT_APP" FX_LSTART="Mon Nov  2 12:00:00 2026" \
case_ hot_cold_start_is_quiet 0 "^tapped 100,100$" "WARN: .*source file" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 SIMUI_REPO="$HOT" "$S" tap 100 100
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_APPINFO='{"value":{"bundleId":"com.apple.springboard","pid":55}}' FX_LSTART="$START" \
case_ hot_other_app_is_quiet 0 "^tapped 100,100$" "WARN: .*source file" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 SIMUI_REPO="$HOT" "$S" tap 100 100
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_APPINFO="$HOT_APP" FX_LSTART="$START" \
case_ hot_check_off 0 "^tapped 100,100$" "WARN: .*source file" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 SIMUI_REPO="$HOT" SIMUI_HOT_CHECK=0 "$S" tap 100 100
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_APPINFO="$HOT_APP" FX_LSTART="$START" \
case_ hot_no_repo_is_quiet 0 "^tapped 100,100$" "WARN: .*source file" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 SIMUI_REPO="$FX/empty" "$S" tap 100 100

# A config that writes the bundle id line without bold (2026-12-03: every tap ended with
# exit 1 and no message), and one with no bundle id at all.
PLAIN="$FX/plain-repo"; mkdir -p "$PLAIN/.simulator-verify" "$PLAIN/src"
printf -- '- bundle id: `com.example.app` (Debug and Release)\n' > "$PLAIN/.simulator-verify/config.md"
echo 'x' > "$PLAIN/src/edited.tsx"; touch -t 202611021100 "$PLAIN/src/edited.tsx"; git -C "$PLAIN" init -q
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_APPINFO="$HOT_APP" FX_LSTART="$START" \
case_ hot_plain_bundle_line_warns 0 "WARN: 1 source file\(s\) in .*plain-repo changed after com\.example\.app" "" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 SIMUI_REPO="$PLAIN" "$S" tap 100 100
NOID="$FX/noid-repo"; mkdir -p "$NOID/.simulator-verify"; echo '- platform: ios' > "$NOID/.simulator-verify/config.md"; git -C "$NOID" init -q
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_APPINFO="$HOT_APP" FX_LSTART="$START" \
case_ hot_no_bundle_id_says_so 0 "WARN: no bundle id in .*noid-repo/\.simulator-verify/config\.md" "" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 SIMUI_REPO="$NOID" "$S" tap 100 100
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_APPINFO="$HOT_APP" FX_LSTART="" \
case_ hot_process_gone_is_quiet 0 "^tapped 100,100$" "WARN: .*source file" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 SIMUI_REPO="$HOT" "$S" tap 100 100

# rotate: WDA's refusal and an app that does not follow both end the command with exit 1.
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_ORIENT=LANDSCAPE \
case_ rotate_ok 0 "^rotated to LANDSCAPE \(app reports it after" "ERROR" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" rotate landscape
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_ROTATE_RESP='{"value":{"error":"unknown error","message":"Unable To Rotate Device"}}' \
case_ rotate_refused 1 "refused POST /session/S1/orientation.*|Unable To Rotate Device" "^rotated" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" rotate landscape
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_ORIENT=PORTRAIT \
case_ rotate_not_followed 1 "accepted the rotation to LANDSCAPE, but after .*s the app in front still reports 'PORTRAIT'" "^rotated" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 SIMUI_ROTATE_TIMEOUT=0.3 "$S" rotate landscape
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" \
case_ rotate_bad_arg 2 "usage: rotate" "" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" rotate sideways

# Sessions: join the one WDA holds, never delete one (it voided every joiner), and re-send a
# request once when another client replaced the session under it.
echo S9 > "$FX/status-sid"; : > "$FX/calls"
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_STATUS_SID="$FX/status-sid" FX_CALLS="$FX/calls" \
case_ session_joins_existing 0 "^tapped 100,100$" "" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" tap 100 100
if grep -q 'session/S9/actions' "$FX/calls" && ! grep -qE '^POST .*/session$|^DELETE ' "$FX/calls"; then
  echo "PASS session_joined_not_created_not_deleted"; else echo "FAIL session_joined_not_created_not_deleted"; sed 's/^/    | /' "$FX/calls"; FAILS=$((FAILS + 1)); fi
: > "$FX/status-sid"; : > "$FX/calls"
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_STATUS_SID="$FX/status-sid" FX_CALLS="$FX/calls" \
case_ session_created_when_none 0 "^tapped 100,100$" "" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" tap 100 100
if grep -qE '^POST .*/session$' "$FX/calls" && ! grep -q '^DELETE ' "$FX/calls"; then
  echo "PASS session_created_and_kept_for_the_next_command"; else echo "FAIL session_created_and_kept_for_the_next_command"; sed 's/^/    | /' "$FX/calls"; FAILS=$((FAILS + 1)); fi
# Another client replaces the joined S9 with S10 right before the tap: it goes out again on S10.
printf 'S9\n' > "$FX/status-sid"; : > "$FX/void"; touch "$FX/swap"; : > "$FX/calls"
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_STATUS_SID="$FX/status-sid" FX_VOID="$FX/void" FX_SWAP="$FX/swap" FX_CALLS="$FX/calls" \
case_ session_replaced_resends 0 "NOTE: another WebDriverAgent client replaced the session - re-sent POST /actions on S10" "ERROR" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" tap 100 100
if grep -q '^POST .*/session/S10/actions' "$FX/calls"; then echo "PASS session_resent_on_new"; else echo "FAIL session_resent_on_new"; sed 's/^/    | /' "$FX/calls"; FAILS=$((FAILS + 1)); fi
# WDA still names the dead session: a fresh one is created instead of re-sending to the dead one.
printf 'S9\n' > "$FX/status-sid"; printf 'S9\n' > "$FX/void"
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_STATUS_SID="$FX/status-sid" FX_VOID="$FX/void" \
case_ session_named_but_dead_creates 0 "^tapped 100,100$" "ERROR" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" tap 100 100
# Every session keeps dying: an error that names the cause, never "tapped".
printf 'S9\n' > "$FX/status-sid"; printf 'S9\nS1\n' > "$FX/void"
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_STATUS_SID="$FX/status-sid" FX_VOID="$FX/void" \
case_ session_keeps_dying_errors 1 "Another client keeps replacing the one session WDA holds" "^tapped" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" tap 100 100

# location: simulator only, coordinates checked before anything runs.
FX_INSTALL=installed FX_LISTEN="" \
case_ location_refuses_phone 2 "location is simulator-only" "holding" -- \
  env SIM_UDID=00008101-000A1B2C3D4E5F60 "$S" location still 52.2 21.0
FX_INSTALL=installed FX_LISTEN="" \
case_ location_bad_coords 2 "usage: location still LAT LON" "holding" -- \
  env SIM_UDID=$TARGET SIMUI_CACHE_DIR="$FX/cache" "$S" location still north 21.0

# record: a stop proves the file, a taken slot is named with the reboot that frees it.
REC="env SIM_UDID=$TARGET SIMUI_CACHE_DIR=$FX/rec-cache"
cat > "$BIN/sleep" <<'EOS'
#!/bin/bash
exec /bin/sleep "$@"
EOS
chmod +x "$BIN/sleep"
FX_INSTALL=installed FX_LISTEN="" \
case_ record_stop_without_start 1 "no recording of $TARGET is running" "^recorded" -- $REC "$S" record stop
FX_INSTALL=installed FX_LISTEN="" \
case_ record_bad_out 2 "usage: record start OUT.mov" "" -- $REC "$S" record start /tmp/x.txt
FX_INSTALL=installed FX_LISTEN="" FX_REC=busy \
case_ record_slot_taken 1 "recording slot is taken.*|xcrun simctl shutdown $TARGET && xcrun simctl boot $TARGET" "^recording" -- $REC "$S" record start "$FX/r1.mov"
FX_INSTALL=installed FX_LISTEN="" \
case_ record_start 0 "^recording $TARGET to $FX/r2.mov" "" -- $REC "$S" record start "$FX/r2.mov"
FX_INSTALL=installed FX_LISTEN="" \
case_ record_second_start_refused 1 "a recording of $TARGET already runs" "" -- $REC "$S" record start "$FX/r3.mov"
FX_INSTALL=installed FX_LISTEN="" \
case_ record_stop_lists_file 0 "^recorded $FX/r2.mov \(0 KiB" "ERROR" -- $REC "$S" record stop
FX_INSTALL=installed FX_LISTEN="" FX_REC=empty \
case_ record_start_empty 0 "^recording" "" -- $REC "$S" record start "$FX/r4.mov"
FX_INSTALL=installed FX_LISTEN="" \
case_ record_stop_without_file_fails 1 "left no non-empty file at $FX/r4.mov" "^recorded" -- $REC "$S" record stop
printf '#!/bin/bash\nexit 0\n' > "$BIN/sleep"; chmod +x "$BIN/sleep"

FX_INSTALL=absent FX_LISTEN="" FX_ROOT="$FX/empty" \
case_ gate_no_source 1 "WDA NOT READY on $TARGET: no usable runner bundle to install" "WDA READY" -- \
  "$G" ensure $TARGET --port 8107
FX_INSTALL=absent FX_LISTEN="" \
case_ gate_supplied_source_unusable 1 "WDA_SIM_RUNNER=$FX/empty is not usable" "installing from|WDA READY" -- \
  env WDA_SIM_RUNNER="$FX/empty" "$G" ensure $TARGET --port 8107
FX_INSTALL=absent FX_LISTEN="8102:$OTHER" \
case_ gate_port_owned_by_other 1 ":8102 is taken by simulator $OTHER" "installing from|WDA READY" -- \
  "$G" ensure $TARGET --port 8102
FX_INSTALL=installed FX_LISTEN="8107:?" \
case_ gate_unattributed_listener 1 ":8107 is taken by an unattributed process" "WDA READY" -- \
  "$G" ensure $TARGET --port 8107
FX_INSTALL=installed FX_LISTEN="8103:$TARGET" \
case_ gate_already_on_other_port 1 "already listens on :8103 - use --port 8103" "starting WDA" -- \
  "$G" ensure $TARGET --port 8107
FX_INSTALL=absent FX_LISTEN="" \
case_ gate_check_does_not_install 1 "is not installed" "installing from" -- \
  "$G" check $TARGET --port 8107
FX_INSTALL=error FX_LISTEN="" \
case_ gate_inspection_fails 1 "could not inspect installation state" "installing from|WDA READY" -- \
  "$G" ensure $TARGET --port 8107
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" \
case_ gate_ready 0 "WDA READY on $TARGET :8107" "installing from|starting WDA" -- \
  "$G" check $TARGET --port 8107
# A tree read slower than the driver's timeout (2026-12-04, 2026-12-09): a named error with
# the timeout and the load, never a JSON traceback, and the gate repeats it.
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_SOURCE_EMPTY=1 \
case_ source_timeout_named 1 "ERROR: WDA http://localhost:8107/source gave no answer within 20s \(curl exit 28; Mac load average" "Traceback|JSONDecodeError" -- \
  env SIM_UDID=$TARGET WDA_PORT=8107 "$S" elements --all
FX_INSTALL=installed FX_LISTEN="8107:$TARGET" FX_SOURCE_EMPTY=1 \
case_ gate_names_why_the_tree_failed 1 "WDA NOT READY on $TARGET: sim-ui.sh elements --all failed .*: ERROR: WDA .*/source gave no answer within" "WDA READY" -- \
  "$G" check $TARGET --port 8107
FX_INSTALL=installed FX_LISTEN="" \
case_ gate_refuses_phone 2 "physical iPhone - use wda-device.sh" "" -- \
  "$G" ensure 00008101-000A1B2C3D4E5F60 --port 8107
FX_INSTALL=installed FX_LISTEN="" \
case_ gate_requires_port 2 "--port <number> is required" "" -- \
  "$G" ensure $TARGET

if [ "$FAILS" -gt 0 ]; then echo "$FAILS case(s) FAILED"; exit 1; fi
echo "all cases passed"
