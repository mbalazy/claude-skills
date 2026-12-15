#!/usr/bin/env bash
# wda-device.sh - bring WebDriverAgent up on a PHYSICAL iPhone and tunnel it to localhost,
# so sim-ui.sh can drive the phone exactly like a simulator.
#
# Why a script: WDA on a device is an XCTest run. The runner app that `xcodebuild test`
# leaves on the phone cannot be started with devicectl (FBSOpenApplicationServiceErrorDomain
# 1/3) - only a test run starts it - and the phone's :8100 is reachable from the Mac only
# through an `iproxy` USB tunnel. Two long-lived processes, two screens, a five-minute
# first build; forgetting any one of them looks like "WDA is broken on devices".
#
# Usage:
#   wda-device.sh [<udid>] [--port N] [--team TEAM_ID] [--bundle-id ID] [--timeout S]
#   wda-device.sh [<udid>] --status
#   wda-device.sh [<udid>] --stop
#   wda-device.sh [<udid>] --log-check   # one WARN line when this phone's live test log is too big
#   wda-device.sh [<udid>] --wifi [--team TEAM_ID] ...   # no cable: WDA on the phone's own address
#
#   <udid>        the phone (0000XXXX-XXXXXXXXXXXXXXXX from `xcrun devicectl list devices`);
#                 optional when exactly one iPhone is plugged in
#   --port N      local port of the iproxy tunnel (default $WDA_DEVICE_PORT or 8200)
#   --team ID     Apple team whose Xcode-managed profile lists this phone
#                 (default $WDA_TEAM_ID - REQUIRED, there is no sensible guess)
#   --bundle-id   PRODUCT_BUNDLE_IDENTIFIER for the runner (default $WDA_BUNDLE_ID or
#                 com.$USER.WebDriverAgentRunner); the installed runner is <id>.xctrunner
#   --timeout S   how long to wait for /status (default 420: a cold build takes ~5 min)
#   --status      report whether the tunnel and WDA answer, exit 0/1, change nothing
#   --stop        end this phone's WDA run and iproxy tunnel - the screens and, by pid, whatever
#                 survived them - and remove the test results nothing uses any more
#   --log-check   print one WARN line when this phone's live run has a test log over
#                 $WDA_LOG_CAP_MB (default 2048), else nothing; exit 0 either way
#   --wifi        the phone is paired over the network only (devicectl "Transport Type:
#                 localNetwork", nothing on USB): no iproxy, WebDriverAgent is reached at the
#                 address its run prints (ServerURLHere http://<phone-ip>:8100). The address
#                 is recorded in <home>/wda-<udid>.url, and sim-ui.sh uses it by itself when
#                 the phone has no tunnel. Verified 2026-12-03 on an iPhone 12: /status answered
#                 over Wi-Fi once the passcode prompt below had been answered.
#
# Where things live: the WDA sources are `npm pack appium-webdriveragent@$WDA_VERSION`
# (default the pin below; a checkout of another version gets a NOTE), unpacked once
# into $WDA_DEVICE_HOME (default ~/.cache/wda-device); the build goes to a DerivedData
# next to it; the xcodebuild log is <home>/wda-<udid>.log (the run is ready when it
# prints ServerURLHere). Both processes run in `screen` sessions named wda-<udid8> and
# iproxy-<udid8>, where udid8 is the first 8 characters of the udid.
#
# A human is needed at one point: on a fresh runner install, and again after the phone
# locked while a run was up, iOS shows "Enter iPhone Passcode for XCTest - Enable UI
# Automation" on the phone and the run fails with "Timed out while enabling automation
# mode" unless the passcode is typed within ~1 minute. Keep the phone unlocked while WDA
# is in use; a run that died this way is restarted with a plain re-run of this script.
#
# When a run FAILS, xcodebuild launches `devicectl diagnose --devices <udid>` to pull a
# sysdiagnose off the phone. Stop the run and that collector is orphaned, still holding the
# CoreDevice DeviceFS mount - and from then on EVERY `lsof` and `ps -o args` on the Mac
# hangs in uninterruptible wait (2026-09-25: 15 minutes of "WDA hangs", it was lsof inside
# sim-ui.sh). Both --stop and a fresh start kill that collector for this phone, and keep
# killing it for ~10 s after quitting a run, because quitting is what spawns it. A run that
# ends by itself (the runner crashed, the phone was unplugged) never passes through --stop,
# so every run also gets reap-diagnose.sh next to it: it kills the collector while the run
# lives and for ~10 s after, whatever ended it. Its kills go to <home>/wda-<udid>-reaper.log.
# Since 2026-12-04 the run passes `-collect-test-diagnostics never`, so xcodebuild should not
# start the collector at all; the reaper stays as the fallback. A run started by hand (not
# through this script) has neither - diagnose-guard.sh --install covers those Mac-wide.
#
# Signing, learned the hard way: automatic signing with an existing Xcode-managed wildcard
# profile ("iOS Team Provisioning Profile: *") that already lists the phone needs no Apple
# account in Xcode; manual signing with that profile is refused ("profile is Xcode
# managed", "WebDriverAgentLib does not support provisioning profiles"). So this passes
# CODE_SIGN_STYLE=Automatic and the team, plus -allowProvisioningUpdates: a free Personal
# Team profile lives 7 days, and without the flag xcodebuild cannot renew an expired one
# ("No profiles for '<id>.xctrunner' were found ... Automatic signing is disabled",
# 2026-12-15, iPhone 12 - the runner already on the phone kept working until it was stopped).
#
# Quitting a screen does not end what runs in it. The run is SCREEN -> login -> bash -c ->
# xcodebuild, and the hangup the quit sends does not always reach the end of that chain:
# on 2026-12-14 an xcodebuild run was found writing its test log three days after its screen
# was gone, and quitting an iproxy screen left iproxy and its login running. So --stop and a
# fresh start end this phone's xcodebuild WDA run and iproxy by pid after the screens, and
# check they are gone.
#
# Test logs: every run writes an .xcresult under <home>/DerivedData/Logs/Test (one directory
# for all phones), and its Session log grows with every request WDA serves - ~25 MB per
# minute of driving (2026-12-14); a run polled for three days reached 15 GB. Nothing rotates
# it. So --stop and a start remove a result only when BOTH hold: no process has a file open
# in it, and nothing in it changed for $WDA_RESULT_MIN_AGE minutes (default 60) - either one
# alone keeps a live run safe, another phone's included. The result of the run this script
# just ended skips the age test (it was open until now). --status, a start that finds WDA up
# and rig-check.sh warn when this phone's live run passes $WDA_LOG_CAP_MB; restarting the run
# is what starts a new, empty log.

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOME_DIR="${WDA_DEVICE_HOME:-$HOME/.cache/wda-device}"
# Pinned: an unpinned `npm pack` fetches whatever is latest (17.x needs Node 22/24/26+).
# 16.18.4+ makes findElements with many matches ~12x faster; measured 2026-11-17 in SKILL.md.
WDA_VERSION="${WDA_VERSION:-16.18.5}"
PORT="${WDA_DEVICE_PORT:-8200}"
TEAM="${WDA_TEAM_ID:-}"
BUNDLE="${WDA_BUNDLE_ID:-com.${USER}.WebDriverAgentRunner}"
TIMEOUT=420
MIN_AGE="${WDA_RESULT_MIN_AGE:-60}"
CAP_MB="${WDA_LOG_CAP_MB:-2048}"
MODE="up"
UDID=""
WIFI=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port)      PORT="$2"; shift 2 ;;
    --team)      TEAM="$2"; shift 2 ;;
    --bundle-id) BUNDLE="$2"; shift 2 ;;
    --timeout)   TIMEOUT="$2"; shift 2 ;;
    --status)    MODE="status"; shift ;;
    --stop)      MODE="stop"; shift ;;
    --log-check) MODE="logcheck"; shift ;;
    --wifi)      WIFI=1; shift ;;
    -h|--help)   sed -n '2,40p' "$0"; exit 0 ;;
    -*)          echo "unknown option: $1" >&2; exit 2 ;;
    *)           UDID="$1"; shift ;;
  esac
done

# Plugged in = on USB, which is also what iproxy needs. devicectl's State column is not
# that: a phone on the cable shows "connected" or "available (paired)" depending on the
# Xcode version and whether a developer tunnel is up (2026-11-17: wired iPhone 12,
# "available (paired)", refused here although idevice_id listed it).
connected_devices() {
  if command -v idevice_id >/dev/null 2>&1; then
    idevice_id -l 2>/dev/null | grep -oE '^(0000[0-9A-Fa-f]{4}-[0-9A-Fa-f]{16}|[0-9a-f]{40})$'
  else
    xcrun devicectl list devices 2>/dev/null \
      | awk '$0 ~ /physical/ && $0 ~ /connected/' \
      | grep -oE '0000[0-9A-Fa-f]{4}-[0-9A-Fa-f]{16}|\b[0-9a-f]{40}\b'
  fi
}

# Over Wi-Fi the phone is on no cable: devicectl listing it is all there is to ask.
paired_devices() {
  xcrun devicectl list devices 2>/dev/null | awk '$0 ~ /physical/' \
    | grep -oE '0000[0-9A-Fa-f]{4}-[0-9A-Fa-f]{16}|\b[0-9a-f]{40}\b'
}
URL_FILE=""
# --status / --stop on a phone whose last run was over Wi-Fi need no flag.
if [[ -z "$WIFI" && -n "$UDID" && "$MODE" != up && -s "$HOME_DIR/wda-$UDID.url" ]]; then WIFI=1; fi
if [[ -n "$WIFI" ]]; then
  if [[ -z "$UDID" ]]; then
    PHONES="$(paired_devices)"
    if [[ "$(printf '%s\n' "$PHONES" | grep -c . || true)" -ne 1 ]]; then
      echo "ERROR: $(printf '%s\n' "$PHONES" | grep -c . || true) paired iPhones - pass the udid (xcrun devicectl list devices)." >&2; exit 2
    fi
    UDID="$PHONES"
  elif ! paired_devices | grep -x "$UDID" >/dev/null; then
    echo "ERROR: $UDID is not a paired physical iPhone (xcrun devicectl list devices):" >&2
    xcrun devicectl list devices 2>/dev/null | sed 's/^/  /' >&2
    exit 1
  fi
elif [[ -z "$UDID" ]]; then
  PHONES="$(connected_devices)"
  N="$(printf '%s\n' "$PHONES" | grep -c . || true)"
  if [[ "$N" -ne 1 ]]; then
    echo "ERROR: $N iPhones plugged in - pass the udid (xcrun devicectl list devices)." >&2
    exit 2
  fi
  UDID="$PHONES"
# --stop asks nothing of the phone: a USB run whose cable was pulled is still two screens
# on this Mac to end (2026-12-04: --stop refused exactly then, leaving the run up).
elif [[ "$MODE" != stop && "$MODE" != logcheck ]] && ! connected_devices | grep -x "$UDID" >/dev/null; then
  echo "ERROR: $UDID is not a plugged-in physical iPhone right now:" >&2
  xcrun devicectl list devices 2>/dev/null | sed 's/^/  /' >&2
  if paired_devices | grep -x "$UDID" >/dev/null; then
    echo "  It IS paired over the network - for a phone without the cable: $0 $UDID --wifi" >&2
  fi
  exit 1
fi

U8="${UDID:0:8}"
SCREEN_WDA="wda-$U8"
SCREEN_PROXY="iproxy-$U8"
LOG="$HOME_DIR/wda-$UDID.log"
URL_FILE="$HOME_DIR/wda-$UDID.url"
PKG="$HOME_DIR/package"
DD="$HOME_DIR/DerivedData"
RESULTS="$DD/Logs/Test"

# `screen -ls` exits non-zero when every session is detached, which under pipefail
# would hide a match - so its status is dropped and grep's is the answer.
screen_up() { { screen -ls 2>/dev/null || true; } | grep -E "[0-9]+\.$1[[:space:]]" >/dev/null; }

# Processes by the program they run, never by a pattern anywhere in the command line:
# `pgrep -f` also matches a shell whose command only mentions the words (a session's own
# `zsh -c "... xcodebuild ... id=<udid>"`). $1 = the program's basename; the rest = strings
# its command line must all contain.
pids_running() {
  local prog="$1"; shift
  ps -axo pid=,args= 2>/dev/null | awk -v prog="$prog" -v words="$*" '
    { n = split($2, p, "/"); if (p[n] != prog) next
      k = split(words, w, " "); for (i = 1; i <= k; i++) if (index($0, w[i]) == 0) next
      print $1 }'
}
wda_run_pids() { pids_running xcodebuild WebDriverAgentRunner "id=$UDID"; }
tunnel_pids()  { pids_running iproxy "$UDID"; }

# What survived the screens: this phone's xcodebuild WDA run and its iproxy, ended by pid
# (TERM, then KILL after 10 s) and checked. Exit 1 when something is still alive.
end_leftovers() {
  local pids pid i left
  pids="$(wda_run_pids) $(tunnel_pids)"
  [[ -n "${pids//[[:space:]]/}" ]] || return 0
  for pid in $pids; do
    echo "stopping leftover pid $pid: $(ps -o args= -p "$pid" 2>/dev/null | cut -c1-80)"
    kill "$pid" 2>/dev/null
  done
  for ((i = 0; i < 40; i++)); do
    left=""; for pid in $pids; do kill -0 "$pid" 2>/dev/null && left="$left $pid"; done
    [[ -z "$left" ]] && return 0
    sleep 0.25
  done
  for pid in $left; do kill -9 "$pid" 2>/dev/null && echo "killed pid $pid (it ignored TERM for 10 s)"; done
  sleep 0.5
  left=""; for pid in $pids; do kill -0 "$pid" 2>/dev/null && left="$left $pid"; done
  [[ -z "$left" ]] && return 0
  echo "ERROR: still alive after KILL:$left - end them by hand (ps -o pid,args -p ${left# })" >&2
  return 1
}

# .xcresult directories under $RESULTS that a live xcodebuild has a file open in; the
# arguments narrow it like pids_running (none = every xcodebuild on the Mac).
open_results() {
  local pids
  pids="$(pids_running xcodebuild "$@" | paste -sd, -)"
  [[ -n "$pids" ]] || return 0
  # lsof prints resolved paths (/var -> /private/var), so both spellings are matched and
  # the result is given back as $RESULTS spells it.
  lsof -b -w -p "$pids" -Fn 2>/dev/null | awk -v r="$RESULTS/" -v rr="$(cd "$RESULTS" 2>/dev/null && pwd -P)/" '
    substr($0, 1, 1) == "n" { f = substr($0, 2)
      if (index(f, r) == 1) rest = substr(f, length(r) + 1)
      else if (index(f, rr) == 1) rest = substr(f, length(rr) + 1)
      else next
      i = index(rest, ".xcresult"); if (i) print r substr(rest, 1, i + 8) }' | sort -u
}

# prune_results [<newline-separated result dirs of the run just ended>] - see "Test logs"
# in the header.
prune_results() {
  [[ -d "$RESULTS" ]] || return 0
  local open d n=0 kb=0 s nl=$'\n' ended
  ended="$nl${1:-}$nl"
  open="$(open_results)"
  for d in "$RESULTS"/*.xcresult; do
    [[ -d "$d" ]] || continue
    grep -qxF -- "$d" <<< "$open" && continue
    if [[ "$ended" != *"$nl$d$nl"* ]] && [[ -n "$(find "$d" -mmin "-$MIN_AGE" -print 2>/dev/null | head -1)" ]]; then continue; fi
    s="$(du -sk "$d" 2>/dev/null | cut -f1)"
    rm -rf "$d" && { n=$((n + 1)); kb=$((kb + ${s:-0})); }
  done
  (( n == 0 )) || echo "removed $n old WDA test result(s), $((kb / 1024)) MB, from $RESULTS (no process had them open; ended by this script or unchanged for ${MIN_AGE} min)"
}

# One WARN line when this phone's live run has a test log over $CAP_MB, else nothing.
log_check() {
  local d kb
  while IFS= read -r d; do
    [[ -n "$d" ]] || continue
    kb="$(du -sk "$d" 2>/dev/null | cut -f1)"
    (( ${kb:-0} > CAP_MB * 1024 )) || continue
    echo "WARN: iPhone $UDID's WDA test log is $((kb / 1024)) MB (over WDA_LOG_CAP_MB=$CAP_MB) and grows with every request; restart the run when nothing drives it: $HERE/wda-device.sh $UDID --stop && $HERE/wda-device.sh $UDID ($d)"
  done <<< "$(open_results WebDriverAgentRunner "id=$UDID")"
}

# The tunnel that already leads to this phone, whatever port it was started on.
existing_tunnel_port() {
  local pid cmd
  for pid in $(pgrep -x iproxy 2>/dev/null); do
    cmd="$(ps -o command= -p "$pid" 2>/dev/null)"
    printf '%s\n' "$cmd" | grep -qE -- "-u +$UDID\b" || continue
    printf '%s\n' "$cmd" | awk '{for(i=2;i<=NF;i++) if ($i ~ /^[0-9]+$/) {print $i; exit}}'
    return 0
  done
}

# The sysdiagnose collector xcodebuild spawns on a failed run; orphaned, it wedges DeviceFS.
kill_orphaned_diagnose() {
  local pid
  for pid in $(pgrep -f "devicectl diagnose --devices $UDID" 2>/dev/null); do
    kill "$pid" 2>/dev/null && echo "killed orphaned 'devicectl diagnose' pid $pid (it wedges lsof/ps on the whole Mac)"
  done
}

# Quitting the run is itself a failed run: xcodebuild may spawn the collector only AFTER the
# quit, so one kill before it is not enough (2026-11-17: --stop printed no orphan, the
# collector started seconds later and wedged lsof, ps and new claude sessions overnight).
# Keep killing for a few seconds after the run is gone.
reap_diagnose_after_quit() {
  local i
  for i in 1 2 3 4 5 6 7 8 9 10; do
    kill_orphaned_diagnose
    sleep 1
  done
  kill_orphaned_diagnose
}

wda_answers() { curl -s -m 3 "http://localhost:$1/status" 2>/dev/null | grep '"ready" : true\|"ready":true' >/dev/null; }
wda_built() { curl -s -m 3 "http://localhost:$1/status" 2>/dev/null | python3 -c 'import sys,json
try: print(json.load(sys.stdin)["value"]["build"]["time"])
except Exception: print("?")'; }

# The address this phone's OWN run printed (ServerURLHere->http://<ip>:8100<-ServerURLHere).
run_url() { grep -oE 'ServerURLHere->[^<]+' "$LOG" 2>/dev/null | tail -1 | sed 's/^ServerURLHere->//; s#/$##'; }
url_answers() { curl -s -m 3 "$1/status" 2>/dev/null | grep -E '"ready" *: *true' >/dev/null; }

report_status() {
  local t u
  if [[ -n "$WIFI" ]] || { [[ -z "$(existing_tunnel_port)" ]] && [[ -s "$URL_FILE" ]]; }; then
    u="$(cat "$URL_FILE" 2>/dev/null)"
    if [[ -n "$u" ]] && url_answers "$u"; then
      echo "WDA UP for $UDID over Wi-Fi: $u (screen: $(screen_up "$SCREEN_WDA" && echo "$SCREEN_WDA" || echo "no $SCREEN_WDA"))"
      echo "  drive it: SIM_UDID=$UDID $HERE/sim-ui.sh elements   (sim-ui.sh reads the address from $URL_FILE)"
      log_check
      return 0
    fi
    echo "WDA DOWN for $UDID: ${u:+nothing answers at $u; }no Wi-Fi run is up${u:+ any more}."
    return 1
  fi
  t="$(existing_tunnel_port)"
  if [[ -n "$t" ]] && wda_answers "$t"; then
    echo "WDA UP for $UDID: http://localhost:$t (runner built $(wda_built "$t"); screens: $(screen_up "$SCREEN_WDA" && echo "$SCREEN_WDA" || echo "no $SCREEN_WDA"), $(screen_up "$SCREEN_PROXY" && echo "$SCREEN_PROXY" || echo "no $SCREEN_PROXY"))"
    echo "  drive it: SIM_UDID=$UDID $HERE/sim-ui.sh elements   (WDA_PORT derives itself from the tunnel)"
    log_check
    return 0
  fi
  if [[ -n "$t" ]]; then
    echo "WDA DOWN for $UDID: the iproxy tunnel is up on :$t but nothing answers through it."
    echo "  The test run has ended or not reached ServerURLHere yet - log: $LOG"
  else
    echo "WDA DOWN for $UDID: no iproxy tunnel to this phone."
  fi
  return 1
}

case "$MODE" in
  status) report_status; exit $? ;;
  logcheck) log_check; exit 0 ;;
  stop)
    kill_orphaned_diagnose
    ENDED="$(open_results WebDriverAgentRunner "id=$UDID")"
    for s in "$SCREEN_WDA" "$SCREEN_PROXY"; do
      if screen_up "$s"; then screen -S "$s" -X quit && echo "stopped screen $s"; fi
    done
    # A run or tunnel started by hand (not in our screen) is still ours to stop: it names the phone.
    end_leftovers; RC=$?
    rm -f "$URL_FILE"
    reap_diagnose_after_quit
    prune_results "$ENDED"
    exit $RC
    ;;
esac

# --- up ------------------------------------------------------------------------------
if report_status 2>/dev/null; then exit 0; fi

if [[ -z "$TEAM" ]]; then
  echo "ERROR: no Apple team id - pass --team or set WDA_TEAM_ID (the team whose Xcode-managed" >&2
  echo "       profile lists this phone; the project's .simulator-verify/config.md records it)." >&2
  exit 2
fi
_tools="screen npm xcodebuild"; [[ -n "$WIFI" ]] || _tools="iproxy $_tools"
for tool in $_tools; do
  command -v "$tool" >/dev/null 2>&1 || { echo "ERROR: $tool not found (iproxy: brew install libimobiledevice)" >&2; exit 1; }
done

mkdir -p "$HOME_DIR"
if [[ ! -f "$PKG/WebDriverAgent.xcodeproj/project.pbxproj" ]]; then
  echo "fetching appium-webdriveragent@$WDA_VERSION into $HOME_DIR ..."
  ( cd "$HOME_DIR" && rm -rf package && npm pack "appium-webdriveragent@$WDA_VERSION" >/dev/null 2>&1 \
      && tar xzf appium-webdriveragent-*.tgz && rm -f appium-webdriveragent-*.tgz ) \
    || { echo "ERROR: npm pack appium-webdriveragent@$WDA_VERSION failed" >&2; exit 1; }
fi
HAVE_VERSION="$(grep -m1 '"version"' "$PKG/package.json" | tr -d ' ,"' | cut -d: -f2)"
echo "WDA sources: $PKG (version:$HAVE_VERSION)"
# An older checkout keeps working; replacing it is a rebuild, so it is the user's call.
[ "$HAVE_VERSION" = "$WDA_VERSION" ] || echo "NOTE: $PKG is $HAVE_VERSION, the pin is $WDA_VERSION - to switch, stop this phone's WDA and remove $PKG and $DD; the next run fetches and builds the pin." >&2

# The phone keeps its keyboard settings. WDA's runner calls configureDefaultKeyboardPreferences
# on every start, which writes Auto-Correction and Predictive Text OFF into the phone's own
# keyboard preferences and never puts them back - on a personal phone they stayed off after
# every session. The phone is built from a copy of the sources with that one call removed;
# $PKG itself (also the simulator build's source) is left as upstream ships it.
# Cost: autocorrect can now change words typed by `type`; `typeid` reads the field back and
# fails loudly on any change. WDA_KEEP_KEYBOARD=0 builds upstream's behaviour again.
BUILD_PKG="$PKG"
if [ "${WDA_KEEP_KEYBOARD:-1}" = 1 ]; then
  BUILD_PKG="$HOME_DIR/package-device"
  if [ "$(grep -m1 '"version"' "$BUILD_PKG/package.json" 2>/dev/null)" != "$(grep -m1 '"version"' "$PKG/package.json")" ]; then
    rm -rf "$BUILD_PKG" && cp -Rp "$PKG" "$BUILD_PKG"
  fi
  RUNNER_SETUP="$BUILD_PKG/WebDriverAgentRunner/UITestingUITests.m"
  sed -i '' 's|^\( *\)\[FBConfiguration.sharedInstance configureDefaultKeyboardPreferences\];|\1// removed by wda-device.sh: keeps the phone'"'"'s Auto-Correction and Predictive Text|' "$RUNNER_SETUP"
  if grep -q 'configureDefaultKeyboardPreferences' "$RUNNER_SETUP"; then
    echo "ERROR: could not remove WDA's keyboard reset from $RUNNER_SETUP (upstream changed the line?)." >&2
    echo "       Starting would switch Auto-Correction and Predictive Text off on the phone; WDA_KEEP_KEYBOARD=0 accepts that." >&2
    exit 1
  fi
  echo "keyboard: building from $BUILD_PKG without WDA's keyboard reset (phone keeps Auto-Correction and Predictive Text)"
fi

# Stale pieces first: an iproxy on the port with no WDA behind it, an old test run - also one
# whose screen is long gone (2026-12-14: a second run would have started next to it).
kill_orphaned_diagnose   # before lsof: an orphaned collector makes it hang
ENDED="$(open_results WebDriverAgentRunner "id=$UDID")"
if screen_up "$SCREEN_WDA"; then screen -S "$SCREEN_WDA" -X quit; reap_diagnose_after_quit; else kill_orphaned_diagnose; fi
if screen_up "$SCREEN_PROXY"; then screen -S "$SCREEN_PROXY" -X quit; fi
end_leftovers || exit 1
rm -f "$URL_FILE"
prune_results "$ENDED"
if [[ -z "$WIFI" ]] && lsof -ti tcp:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "ERROR: :$PORT is taken by: $(ps -o command= -p "$(lsof -ti tcp:"$PORT" -sTCP:LISTEN | head -1)")" >&2
  echo "       pick another with --port" >&2
  exit 1
fi

: > "$LOG"
screen -dmS "$SCREEN_WDA" bash -c "cd '$BUILD_PKG' && xcodebuild -project WebDriverAgent.xcodeproj -scheme WebDriverAgentRunner \
  -destination 'id=$UDID' -derivedDataPath '$DD' CODE_SIGN_STYLE=Automatic DEVELOPMENT_TEAM='$TEAM' \
  CODE_SIGN_IDENTITY='Apple Development' PRODUCT_BUNDLE_IDENTIFIER='$BUNDLE' -allowProvisioningUpdates \
  -collect-test-diagnostics never test > '$LOG' 2>&1"
[[ -n "$WIFI" ]] || screen -dmS "$SCREEN_PROXY" bash -c "iproxy $PORT 8100 -u $UDID"
# The run's guard against the orphaned collector (see the header): it follows the screen's pid,
# so it ends with this run and never outlives it by more than its tail.
RUN_PID="$({ screen -ls 2>/dev/null || true; } | grep -oE "[0-9]+\.$SCREEN_WDA[[:space:]]" | head -1 | cut -d. -f1)"
if [[ -n "$RUN_PID" ]]; then
  nohup "$HERE/reap-diagnose.sh" "$UDID" "$RUN_PID" >> "$HOME_DIR/wda-$UDID-reaper.log" 2>&1 < /dev/null &
  disown 2>/dev/null || true
else
  echo "WARN: no pid for screen $SCREEN_WDA - this run has no diagnose reaper; after it ends: pkill -f 'devicectl diagnose --devices $UDID'" >&2
fi
if [[ -n "$WIFI" ]]; then
  echo "started screen $SCREEN_WDA (xcodebuild test over the network, log $LOG) - no iproxy"
  echo "waiting up to ${TIMEOUT}s for the run's ServerURLHere address to answer ..."
  echo "  If the phone shows 'Enter iPhone Passcode for XCTest - Enable UI Automation', a person types it now."
else
  echo "started screens $SCREEN_WDA (xcodebuild test, log $LOG) and $SCREEN_PROXY (iproxy $PORT -> phone:8100)"
  echo "waiting up to ${TIMEOUT}s for WebDriverAgent to answer on :$PORT ..."
fi

WAITED=0
while (( WAITED < TIMEOUT )); do
  sleep 5; WAITED=$((WAITED + 5))
  # Both halves: a runner left on the phone by an EARLIER test run keeps answering
  # /status for a while (measured: "UP after 5s" with the new build 80s away), so the
  # new run must have printed ServerURLHere itself before its answer counts.
  if [[ -n "$WIFI" ]]; then
    U="$(run_url)"
    if [[ -n "$U" ]] && url_answers "$U"; then
      echo "$U" > "$URL_FILE"
      echo "WDA UP for $UDID over Wi-Fi after ${WAITED}s: $U (runner built $(curl -s -m 3 "$U/status" | python3 -c 'import sys,json
try: print(json.load(sys.stdin)["value"]["build"]["time"])
except Exception: print("?")'))"
      echo "  drive it: SIM_UDID=$UDID $HERE/sim-ui.sh elements   (the address is in $URL_FILE)"
      exit 0
    fi
  elif grep -q ServerURLHere "$LOG" && wda_answers "$PORT"; then
    echo "WDA UP for $UDID after ${WAITED}s: http://localhost:$PORT (runner built $(wda_built "$PORT"))"
    echo "  drive it: SIM_UDID=$UDID $HERE/sim-ui.sh elements"
    exit 0
  fi
  if ! screen_up "$SCREEN_WDA"; then
    echo "ERROR: the xcodebuild test run ended after ${WAITED}s without WDA answering. Tail of $LOG:" >&2
    tail -n 25 "$LOG" | sed 's/^/  /' >&2
    if grep -qiE 'is locked|passcode' "$LOG"; then echo "  => unlock the phone and retry" >&2; fi
    if grep -qiE 'enabling automation mode' "$LOG"; then
      echo "  => iOS showed 'Enter iPhone Passcode for XCTest - Enable UI Automation' on the phone and nobody" >&2
      echo "     typed the passcode in time. A human must enter it (the prompt returns after a screen lock" >&2
      echo "     or a fresh runner install); keep the phone unlocked and retry." >&2
    fi
    if grep -qiE 'not been trusted|Developer Mode' "$LOG"; then echo "  => trust the Mac on the phone / enable Developer Mode (Settings > Privacy & Security) and retry" >&2; fi
    if grep -qiE 'No profiles|provisioning|Signing for' "$LOG"; then echo "  => signing: the team's Xcode-managed profile must list this phone (--team); renewing an expired one needs that team's Apple ID signed in to Xcode (Settings > Accounts)" >&2; fi
    [[ -n "$WIFI" ]] && grep -q ServerURLHere "$LOG" && echo "  => the run printed $(run_url) but it never answered from this Mac - is the Mac on the phone's network?" >&2
    screen -S "$SCREEN_PROXY" -X quit 2>/dev/null
    exit 1
  fi
done
echo "ERROR: WebDriverAgent did not answer within ${TIMEOUT}s; the test run is still going. Tail of $LOG:" >&2
tail -n 15 "$LOG" | sed 's/^/  /' >&2
echo "  leave it and re-run with --status in a minute, or --stop to give up." >&2
exit 1
