#!/bin/bash
# sim-ui.sh - drive the iOS simulator without mobile-mcp.
# Lifecycle via `xcrun simctl`, UI observation/interaction via WebDriverAgent HTTP API
# (same backend mobile-mcp uses; the WDA runner app must be installed on the sim).
#
# Usage:
#   sim-ui.sh elements [--all] [--settled] [--grep REGEX] [--names]
#                                           # a11y element tree as compact JSON (--all: every visible element incl. unlabeled;
#                                           #  --settled: two reads $SIMUI_SETTLE_SECONDS (2) apart, exit 3 if they differ = still animating;
#                                           #  --grep: keep elements where ONE field (type, label, name or value) matches;
#                                           #  --names: one line per element instead of JSON)
#   sim-ui.sh waitid ID [--timeout S] [--exists]   # poll for ONE element by testID until it is displayed (~0.2s a poll, not a tree read)
#   sim-ui.sh tapid ID                      # tap the one displayed element with that testID (WDA picks a hittable point)
#   sim-ui.sh el ID                         # type/label/value/rect/displayed of every element with that testID
#   sim-ui.sh typeid ID TEXT [--append] [--expect VALUE]   # replace a field's text by testID, then read it back (exit 1 if it differs)
#   sim-ui.sh tap X Y                       # coordinates in pt
#                                           # (tap and tapid WARN when this repo's app in front predates a source edit = fast refresh)
#   sim-ui.sh doubletap X Y
#   sim-ui.sh longpress X Y [DURATION_MS]
#   sim-ui.sh swipe X1 Y1 X2 Y2 [DURATION_MS]
#   sim-ui.sh type "text"                   # types into the focused element, unchecked - prefer typeid when the field has a testID
#   sim-ui.sh button HOME|ENTER|VOLUME_UP|VOLUME_DOWN   # VOLUME_* only on a physical iPhone (WDA refuses them on a simulator)
#   sim-ui.sh drag X1 Y1 X2 Y2 [SECONDS]    # press, hold SECONDS (default 0.5), drag (Control Center, sliders, reordering)
#   sim-ui.sh lock | unlock | locked        # lock screen through WDA; `locked` prints true/false
#   sim-ui.sh activate BUNDLE_ID            # bring an app to the foreground WITHOUT restarting it
#   sim-ui.sh foreground                    # bundle id + pid of the app in front right now
#   sim-ui.sh orientation                   # PORTRAIT / LANDSCAPE as WDA sees the app in front
#   sim-ui.sh rotate portrait|landscape|landscape-right|upside-down
#                                           # rotate the device; exit 1 when WDA refuses or the app does not follow
#   sim-ui.sh alert                         # text of the alert on screen now (exit 1 if none)
#   sim-ui.sh alert buttons                 # labels of the front alert's buttons
#   sim-ui.sh alert wait [SECONDS]          # poll until an alert shows up (default 15s)
#   sim-ui.sh alert accept [--all]          # accept the front alert; --all drains the queue
#   sim-ui.sh alert dismiss
#   sim-ui.sh screenshot [OUT.png] [--width N]   # default: resampled to device pt width (1px == 1pt); --width N overrides, 0 = full res
#   sim-ui.sh launch  BUNDLE_ID [ARG...]    # terminate+launch = guaranteed cold start not included; plain launch/foreground
#   sim-ui.sh relaunch BUNDLE_ID [ARG...]   # terminate first -> fresh JS bundle from Metro
#                                           # ARG... goes to `simctl launch`, e.g. -RCT_jsLocation localhost:8090
#   sim-ui.sh terminate BUNDLE_ID
#   sim-ui.sh openurl URL
#   sim-ui.sh devices                       # booted simulators
#   sim-ui.sh waitfor REGEX [--timeout S] [--all]   # poll the tree until it matches (beats a fixed sleep)
#   sim-ui.sh wait [SECONDS]                # plain pause, for use inside `do`
#   sim-ui.sh record start OUT.mov | record stop   # screen video, simulator or phone (video only);
#                                           #  stop lists the files and fails when none has content
#   sim-ui.sh location still LAT LON [--jitter M] | location stop
#                                           # simulator only: hold a position (alternates M metres, default 1.1,
#                                           #  because identical fixes never arrive); stop also clears it
#   sim-ui.sh do 'STEP' 'STEP' ...          # run several of the above in ONE process and ONE round trip
#                                           # (steps read from stdin when no args; '?step' may fail; '#step' is a comment)
#
# Device selection: $SIM_UDID if set, else the only booted simulator (or, with no
# simulator booted, the only physical iPhone plugged in). With more than one candidate
# and $SIM_UDID unset the script REFUSES rather than picking one, and it checks that the
# WDA answering on $WDA_PORT really drives that device.
#
# A PHYSICAL iPhone is a first-class target: put its udid (the 0000XXXX-XXXXXXXXXXXXXXXX
# shape that `xcrun devicectl list devices` prints) in $SIM_UDID and every command above
# works unchanged. The script tells the two apart by the udid's shape and switches the
# plumbing underneath: lifecycle through `xcrun devicectl` instead of `simctl`,
# WebDriverAgent reached through an `iproxy <port> 8100 -u <udid>` tunnel (found by the
# udid in the iproxy command line when $WDA_PORT is unset; never auto-started - see
# wda-device.sh), screen geometry from WDA instead of simctl, screenshots via devicectl,
# and `type` sends ONE character per request with a pause, because a burst drops
# characters on a device (measured: "5125550199" arrived as "(519) 9").
#
# Coordinates are POINTS. Screenshots are PIXELS - divide by the device scale (3 on
# every current iPhone) before tapping what you measured on an image.

set -euo pipefail

WDA_PORT_GIVEN="${WDA_PORT:-}"
WDA_PORT="${WDA_PORT:-8100}"
WDA="http://localhost:${WDA_PORT}"
# A phone's WebDriverAgent over Wi-Fi has no tunnel: it serves on the phone's own address
# (2026-12-03: http://<phone-ip>:8100 answered with no USB cable). WDA_URL names it
# explicitly; with it unset, a phone without a tunnel uses the address wda-device.sh --wifi
# recorded from ITS OWN run's ServerURLHere line - which is also what ties it to this udid.
WDA_URL="${WDA_URL:-}"
[ -n "$WDA_URL" ] && WDA="${WDA_URL%/}"
WDA_DEVICE_HOME="${WDA_DEVICE_HOME:-$HOME/.cache/wda-device}"
WDA_RUNNER="com.facebook.WebDriverAgentRunner.xctrunner"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/../lib/sound-gate.sh"

# --- setup caches -----------------------------------------------------------
# Every command used to re-derive the same three immutable facts: the device's screen
# geometry (3 `simctl getenv` round trips), which simulator owns $WDA_PORT (lsof + ps),
# and a fresh WDA session (POST + DELETE). Measured on an idle sim that was ~1.0s of
# the 1.4s a `tap` cost. The geometry of a given UDID can never change, so it is cached
# on disk; the other two are memoised per process, which is what makes `do` (a whole
# route in one invocation) cheap without weakening a single check.
# SIMUI_NO_CACHE=1 disables the disk cache.
SIMUI_CACHE_DIR="${SIMUI_CACHE_DIR:-${TMPDIR:-/tmp}/sim-ui-cache}"
_MEMO_POINTS=""      # "<w-pt> <h-pt> <scale>" for the target device
_MEMO_WDA=""         # non-empty once WDA answered AND was confirmed to drive our sim
_MEMO_SID=""         # a WDA session reused by every interaction in this process
_MEMO_KIND=""        # "sim" or "device", decided once from the udid's shape

# A simulator udid is 8-4-4-4-12 hex; a physical iPhone's is 0000XXXX-<16 hex> (2018+
# hardware) or 40 bare hex digits (older). The shape decides which plumbing every command
# below uses, so a phone never has to be announced with a flag somebody forgets.
udid_kind() {
  if [[ "$1" =~ ^0000[0-9A-Fa-f]{4}-[0-9A-Fa-f]{16}$ || "$1" =~ ^[0-9a-f]{40}$ ]]; then
    echo device
  else
    echo sim
  fi
}

# Sound gate (lib/sound-gate.sh) before anything that starts or fronts an app on a
# simulator: its volume must read back 0 from inside it, or nothing is launched (exit 1).
# A physical iPhone's volume is the holder's. SV_ALLOW_SOUND=1 lifts it - only on the
# user's word or for a ticket about sound.
sound_gate() {
  [ "$(kind)" = device ] && return 0
  if sg_ios_sim "$(udid)"; then echo "$SG_LINE" >&2; return 0; fi
  echo "ERROR: $SG_REASON" >&2
  echo "  (SV_ALLOW_SOUND=1 only when the user said so or the ticket is about sound)" >&2
  exit 1
}
kind() {
  [ -n "$_MEMO_KIND" ] || _MEMO_KIND="$(udid_kind "$(udid)")"
  echo "$_MEMO_KIND"
}

# Physical iPhones currently plugged in (USB), one udid per line.
connected_devices() {
  xcrun devicectl list devices 2>/dev/null \
    | awk '$0 ~ /physical/ && $0 ~ /connected/' \
    | grep -oE '0000[0-9A-Fa-f]{4}-[0-9A-Fa-f]{16}|\b[0-9a-f]{40}\b'
}

# Pid of the app's main process on the phone, or nothing when it is not running.
# devicectl only terminates by pid, and the process list names executables by bundle
# path rather than by bundle id, so this resolves the path first.
device_app_pid() {
  local dev="$1" bundle="$2" apps procs
  apps="$(mktemp -t simui-apps)"; procs="$(mktemp -t simui-procs)"
  xcrun devicectl device info apps --device "$dev" --bundle-id "$bundle" --json-output "$apps" >/dev/null 2>&1
  xcrun devicectl device info processes --device "$dev" --json-output "$procs" >/dev/null 2>&1
  python3 - "$apps" "$procs" <<'PYEOF'
import json, sys, urllib.parse
try:
    apps = json.load(open(sys.argv[1]))["result"]["apps"]
    procs = json.load(open(sys.argv[2]))["result"]["runningProcesses"]
except Exception:
    sys.exit(0)
for app in apps:
    prefix = urllib.parse.unquote(app.get("url", "")).replace("file://", "").rstrip("/")
    if not prefix:
        continue
    for p in procs:
        exe = urllib.parse.unquote(p.get("executable", "")).replace("file://", "")
        if exe.startswith(prefix + "/") and "/PlugIns/" not in exe[len(prefix):]:
            print(p["processIdentifier"]); sys.exit(0)
PYEOF
  rm -f "$apps" "$procs"
}

udid() {
  if [ -n "${SIM_UDID:-}" ]; then echo "$SIM_UDID"; return; fi
  local booted count phones pcount
  booted="$(xcrun simctl list devices booted | grep -oE '[0-9A-F-]{36}')"
  count="$(printf '%s\n' "$booted" | grep -c . || true)"
  # Picking the first of several booted sims is a coin flip that looks like a
  # decision - and the wrong device answers just as confidently as the right one.
  if [ "$count" -gt 1 ]; then
    echo "ERROR: $count simulators are booted and SIM_UDID is not set - refusing to guess." >&2
    xcrun simctl list devices booted | grep -i booted | sed 's/^/  /' >&2
    echo "  Pin one: SIM_UDID=<udid> $(basename "$0") ..." >&2
    exit 2
  fi
  if [ "$count" -eq 0 ]; then
    # No simulator at all: a single plugged-in iPhone is the only thing this could
    # mean. A phone is never picked over a booted simulator implicitly - a phone
    # left on the cable to charge must not silently become the target.
    phones="$(connected_devices)"
    pcount="$(printf '%s\n' "$phones" | grep -c . || true)"
    if [ "$pcount" -eq 1 ]; then
      echo "NOTE: no simulator booted - targeting the plugged-in iPhone $phones (pin it with SIM_UDID to silence this)." >&2
      printf '%s\n' "$phones"; return
    elif [ "$pcount" -gt 1 ]; then
      echo "ERROR: no simulator booted and $pcount iPhones plugged in - refusing to guess. Pin one: SIM_UDID=<udid>" >&2
      xcrun devicectl list devices 2>/dev/null | awk '$0 ~ /physical/ && $0 ~ /connected/' | sed 's/^/  /' >&2
      exit 2
    fi
  fi
  printf '%s\n' "$booted" | head -1
}

# Which simulator does the process listening on a port belong to? CoreSimulator
# runs every simulated process out of .../Devices/<UDID>/..., so the answer is in
# the process path. Empty output = could not tell.
port_owner_udid() {
  local pid cmd
  pid="$(lsof -ti tcp:"$1" -sTCP:LISTEN 2>/dev/null | head -1)"
  [ -n "$pid" ] || return 0
  cmd="$(ps -o command= -p "$pid" 2>/dev/null)"
  case "$cmd" in
    # An iproxy tunnel to a physical iPhone names its device on the command line
    # (`iproxy <local> 8100 -u <udid>`), which is the phone-side answer to the
    # same question.
    iproxy*|*/iproxy*) printf '%s\n' "$cmd" | grep -oE -- '-u +[0-9A-Fa-f-]+' | awk '{print $2}' | head -1 ;;
    *) printf '%s\n' "$cmd" | sed -nE 's#.*/Devices/([0-9A-F-]{36})/.*#\1#p' | head -1 ;;
  esac
}

# The iproxy tunnel (local port) that leads to a given phone's WebDriverAgent, if one
# is up. Ports are scanned by listener, not guessed from a table.
device_wda_port() {
  local want="$1" pid port cmd
  for pid in $(pgrep -x iproxy 2>/dev/null); do
    cmd="$(ps -o command= -p "$pid" 2>/dev/null)"
    printf '%s\n' "$cmd" | grep -qE -- "-u +$want\b" || continue
    port="$(printf '%s\n' "$cmd" | awk '{for(i=2;i<=NF;i++) if ($i ~ /^[0-9]+$/) {print $i; exit}}')"
    [ -n "$port" ] && { echo "$port"; return 0; }
  done
  return 0
}

# A live WDA on the port proves something is listening - NOT that it drives the
# simulator you asked for. When it does not, every element tree and every tap
# silently goes to the other device (2026-08-09 and 2026-08-11: readings of one simulator
# reported as another's).
assert_wda_owner() {
  local want="$1" owner p other
  owner="$(port_owner_udid "$WDA_PORT")"
  if [ -z "$owner" ]; then
    echo "WARN: something answers on :$WDA_PORT but its owning simulator could not be" >&2
    echo "      determined (no listening process found via lsof) - continuing unverified." >&2
    return 0
  fi
  [ "$owner" = "$want" ] && return 0
  echo "ERROR: :$WDA_PORT is WebDriverAgent for simulator $owner, not $want." >&2
  echo "  Everything read or tapped through this port would land on the other device." >&2
  for p in $(seq 8100 8110); do
    [ "$p" = "$WDA_PORT" ] && continue
    other="$(port_owner_udid "$p")"
    if [ "$other" = "$want" ]; then
      echo "  WDA for $want is already up on :$p - re-run with WDA_PORT=$p." >&2
      exit 1
    fi
  done
  if [ "$(kind)" = device ]; then
    other="$(device_wda_port "$want")"
    if [ -n "$other" ]; then
      echo "  An iproxy tunnel to $want is already up on :$other - re-run with WDA_PORT=$other (or unset it)." >&2
    else
      echo "  No iproxy tunnel to $want is up. Bring WebDriverAgent up on the phone with:" >&2
      echo "    $HERE/wda-device.sh $want" >&2
    fi
    exit 1
  fi
  echo "  No WDA for $want found on :8100-8110." >&2
  wda_install_diagnostics "$want" || exit 1
  echo "  Start one on a free port:" >&2
  echo "    SIMCTL_CHILD_USE_PORT=<free-port> xcrun simctl launch $want $WDA_RUNNER" >&2
  echo "    then re-run with WDA_PORT=<free-port>." >&2
  exit 1
}

# Is the runner on the target at all? Asked FIRST, because a simulator created for a run
# has none, and the old answer to that - window advice - sent an unattended run down a
# dead end (2026-09-28). Prints what it found; returns 1 only for confirmed
# absence. An inspection that failed is reported as that, never as "missing".
wda_install_diagnostics() {
  local want="$1" st src
  st="$("$HERE/wda-sim.sh" status "$want" 2>/dev/null || true)"
  case "$st" in
    absent)
      echo "  $WDA_RUNNER is NOT installed on $want - WebDriverAgent cannot start there." >&2
      if src="$("$HERE/wda-sim.sh" source "$want" 2>/dev/null)"; then
        echo "  A usable runner bundle was found and checked. Install it, then retry:" >&2
        printf '    xcrun simctl install %q %q\n' "$want" "$src" >&2
        echo "  or install + start + prove it in one step: $HERE/wda-sim.sh ensure $want --port $WDA_PORT" >&2
      else
        "$HERE/wda-sim.sh" source "$want" 2>&1 >/dev/null | grep -v '^skipped ' >&2 || true
      fi
      return 1
      ;;
    installed)
      echo "  $WDA_RUNNER is installed on $want, so the runner exists but did not come up." >&2
      ;;
    *)
      echo "  Could not inspect whether $WDA_RUNNER is installed on $want: ${st#unknown: }" >&2
      echo "  (a failed inspection is not evidence that the runner is missing)" >&2
      ;;
  esac
  return 0
}

# Why an INSTALLED runner may refuse to start. On Xcode 26 and earlier a sim with no
# Simulator.app window failed with `XCTest 10300, failed to background test runner`
# (2026-08-11). Xcode 27 ships no Simulator.app at all, and WDA started
# on a headless sim there (2026-09-28/29), so window advice is printed only when
# Simulator.app exists on this Mac, and as a possible cause, never as the proven one.
# The booted-sim COUNT is printed as context only: three windowed sims hosted WDA fine
# on 2026-08-20, so the count alone is not a cause.
wda_start_diagnostics() {
  local want="$1" name windows booted
  name="$(xcrun simctl list devices 2>/dev/null | grep -F "($want)" | head -1 | sed -E 's/^ *//; s/ \(.*//' || true)"
  if open -Ra Simulator >/dev/null 2>&1; then
    if ! pgrep -x Simulator >/dev/null 2>&1; then
      echo "  Possible cause (not proven): Simulator.app is installed but not running, and a sim" >&2
      echo "  without a window has refused the XCTest runner before (XCTest 10300 in simctl's words" >&2
      echo "  above confirms it). To give it a window, then retry:" >&2
      echo "    open -a Simulator --args -CurrentDeviceUDID $want" >&2
    else
      windows="$(osascript -e 'tell application "System Events" to get name of every window of process "Simulator"' 2>/dev/null || true)"
      if [ -n "$name" ] && [ -n "$windows" ] && ! printf '%s\n' "$windows" | grep -qF "$name"; then
        echo "  Possible cause (not proven): Simulator.app shows no window for '$name' ($want)." >&2
        echo "  A device booted WHILE Simulator.app runs gets a window (open --args is ignored by a" >&2
        echo "  running Simulator.app), so re-boot it, then retry:" >&2
        echo "    xcrun simctl shutdown $want && xcrun simctl boot $want" >&2
      fi
    fi
  fi
  booted="$(xcrun simctl list devices booted 2>/dev/null | grep -c '(Booted)' || true)"
  if [ "${booted:-0}" -ge 2 ]; then
    echo "  booted simulators now ($booted):" >&2
    xcrun simctl list devices booted 2>/dev/null | grep '(Booted)' | sed 's/^ */    /' >&2
  fi
}

ensure_wda() {
  local want launch_out tunnel owner8100
  [ -n "$_MEMO_WDA" ] && return 0
  want="$(udid)"
  if [ "$(kind)" = device ]; then
    # WDA on a phone is an XCTest run that only `xcodebuild test` can start (an
    # already-installed runner cannot be launched with devicectl), so it is never
    # auto-started here. What can be derived is the tunnel: with WDA_PORT unset the
    # iproxy whose command line names this udid is the port.
    if [ -n "$WDA_URL" ]; then
      if curl -s -m 5 "$WDA/status" >/dev/null 2>&1; then
        if [ "$(cat "$WDA_DEVICE_HOME/wda-$want.url" 2>/dev/null)" != "$WDA" ]; then
          echo "WARN: WDA_URL=$WDA answers, but wda-device.sh --wifi did not record it for $want - which phone it drives is unverified." >&2
        fi
        export WDA_URL="$WDA"; _MEMO_WDA=1; return
      fi
      echo "ERROR: nothing answers at WDA_URL=$WDA for iPhone $want." >&2
      echo "  Over Wi-Fi WebDriverAgent lives only while its xcodebuild test run does: $HERE/wda-device.sh $want --wifi" >&2
      exit 1
    fi
    if [ -z "$WDA_PORT_GIVEN" ]; then
      tunnel="$(device_wda_port "$want")"
      if [ -z "$tunnel" ]; then
        _wifi="$(cat "$WDA_DEVICE_HOME/wda-$want.url" 2>/dev/null || true)"
        if [ -n "$_wifi" ] && curl -s -m 5 "$_wifi/status" >/dev/null 2>&1; then
          echo "NOTE: no USB tunnel to iPhone $want - driving its WebDriverAgent over Wi-Fi at $_wifi (recorded by wda-device.sh --wifi)." >&2
          WDA="$_wifi"; export WDA_URL="$_wifi"; _MEMO_WDA=1; return
        fi
        echo "ERROR: no iproxy tunnel to iPhone $want is up${_wifi:+, and the Wi-Fi address $_wifi does not answer}, so its WebDriverAgent is unreachable." >&2
        echo "  Bring it up, then retry:  $HERE/wda-device.sh $want   (USB)   or   $HERE/wda-device.sh $want --wifi" >&2
        exit 1
      fi
      WDA_PORT="$tunnel"; WDA="http://localhost:${WDA_PORT}"
    fi
    if curl -s -m 3 "$WDA/status" >/dev/null 2>&1; then assert_wda_owner "$want"; _MEMO_WDA=1; return; fi
    echo "ERROR: nothing answers on :$WDA_PORT for iPhone $want." >&2
    if [ -n "$(port_owner_udid "$WDA_PORT")" ]; then
      echo "  The iproxy tunnel is up but WebDriverAgent on the phone is not answering through it:" >&2
      echo "  the xcodebuild test run has ended or is still starting (its log ends in ServerURLHere when ready)." >&2
    fi
    echo "  Restart it with: $HERE/wda-device.sh $want" >&2
    exit 1
  fi
  if curl -s -m 2 "$WDA/status" >/dev/null 2>&1; then assert_wda_owner "$want"; _MEMO_WDA=1; return; fi
  # SIMCTL_CHILD_ is load-bearing: WDA reads USE_PORT from the ENVIRONMENT, and
  # anything after the bundle id is a launch argument simctl never turns into one.
  # Without the prefix this relaunch lands on WDA's default 8100 whatever WDA_PORT says.
  # `|| true`: under set -e a refused launch would end the script here, before the
  # diagnostics below get to say why it was refused.
  launch_out="$(SIMCTL_CHILD_USE_PORT="$WDA_PORT" xcrun simctl launch "$want" "$WDA_RUNNER" 2>&1 || true)"
  for _ in $(seq 1 20); do
    sleep 1
    if curl -s -m 2 "$WDA/status" >/dev/null 2>&1; then assert_wda_owner "$want"; _MEMO_WDA=1; return; fi
  done
  echo "ERROR: WebDriverAgent did not come up on :$WDA_PORT" >&2
  # simctl's own words first - a refused launch says why here and nowhere else.
  case "$launch_out" in
    "$WDA_RUNNER: "[0-9]*) ;;   # "<bundle>: <pid>" = launched normally, nothing to add
    "") ;;
    *) printf '%s\n' "$launch_out" | sed 's/^/  simctl: /' >&2 ;;
  esac
  wda_install_diagnostics "$want" || exit 1
  wda_start_diagnostics "$want"
  # A runner answering on the default :8100 only explains this failure when it is the
  # TARGET's runner (launched without the port prefix). Any other simulator's WDA there
  # says nothing about this one, and driving it would drive the wrong device.
  if [ "$WDA_PORT" != "8100" ] && curl -s -m 2 "http://localhost:8100/status" >/dev/null 2>&1; then
    owner8100="$(port_owner_udid 8100)"
    if [ "$owner8100" = "$want" ]; then
      echo "  This simulator's WDA IS answering on the default :8100: it was launched without the" >&2
      echo "  SIMCTL_CHILD_USE_PORT=$WDA_PORT prefix (a bare 'simctl launch <udid> $WDA_RUNNER" >&2
      echo "  USE_PORT=$WDA_PORT' is silently ignored). Re-run with WDA_PORT=8100." >&2
    elif [ -n "$owner8100" ]; then
      echo "  The WDA answering on :8100 belongs to simulator $owner8100 - it says nothing about $want." >&2
    else
      echo "  Something answers on :8100 but could not be attributed to a simulator - no evidence about $want." >&2
    fi
  fi
  exit 1
}

# "<width-pt> <height-pt> <scale>" for the target device, or nothing if unreadable.
device_points() {
  local w h s f
  if [ -n "$_MEMO_POINTS" ]; then echo "$_MEMO_POINTS"; return 0; fi
  f="$SIMUI_CACHE_DIR/points-$1"
  if [ -z "${SIMUI_NO_CACHE:-}" ] && [ -s "$f" ]; then
    _MEMO_POINTS="$(cat "$f")"; echo "$_MEMO_POINTS"; return 0
  fi
  if [ "$(udid_kind "$1")" = device ]; then
    # A phone has no simctl environment; WebDriverAgent reports the geometry
    # (/wda/screen: screenSize in points + scale). Screenshots work without WDA,
    # so a phone without a tunnel just loses the range check and the pt resampling.
    if [ -z "$_MEMO_WDA" ]; then
      _p="$WDA_PORT"; [ -z "$WDA_PORT_GIVEN" ] && _p="$(device_wda_port "$1")"
      if [ -n "$_p" ] && curl -s -m 2 "http://localhost:$_p/status" >/dev/null 2>&1; then ensure_wda
      elif [ -z "$_p" ]; then
        _w="${WDA_URL:-$(cat "$WDA_DEVICE_HOME/wda-$1.url" 2>/dev/null || true)}"
        if [ -n "$_w" ] && curl -s -m 3 "$_w/status" >/dev/null 2>&1; then ensure_wda; fi
      fi
    fi
    if [ -n "$_MEMO_WDA" ]; then
      session
      read -r w h s < <(wda_get "/session/$_MEMO_SID/wda/screen" | python3 -c '
import sys, json
try:
    v = json.load(sys.stdin)["value"]; ss = v["screenSize"]
    print(int(ss["width"]), int(ss["height"]), int(v["scale"]))
except Exception:
    pass')
    fi
  else
    w="$(xcrun simctl getenv "$1" SIMULATOR_MAINSCREEN_WIDTH 2>/dev/null || true)"
    h="$(xcrun simctl getenv "$1" SIMULATOR_MAINSCREEN_HEIGHT 2>/dev/null || true)"
    s="$(xcrun simctl getenv "$1" SIMULATOR_MAINSCREEN_SCALE 2>/dev/null | cut -d. -f1 || true)"
    [ -n "$w" ] && [ -n "$h" ] && [ -n "$s" ] && [ "$s" -gt 0 ] 2>/dev/null || return 0
    w=$((w / s)); h=$((h / s))
  fi
  [ -n "${w:-}" ] && [ -n "${h:-}" ] && [ -n "${s:-}" ] && [ "$s" -gt 0 ] 2>/dev/null || return 0
  _MEMO_POINTS="$w $h $s"
  if [ -z "${SIMUI_NO_CACHE:-}" ]; then
    mkdir -p "$SIMUI_CACHE_DIR" 2>/dev/null || true
    printf '%s\n' "$_MEMO_POINTS" > "$f" 2>/dev/null || true
  fi
  echo "$_MEMO_POINTS"
}

# WDA accepts an out-of-screen tap without complaining and nothing happens, which
# reads exactly like a frozen app (2026-08-03: taps in pixels read as a stale screenshot). The usual source
# is a coordinate measured on a screenshot, which is in pixels.
assert_in_bounds() {
  local dims w h s x y
  dims="$(device_points "$(udid)")"
  if [ -z "$dims" ]; then
    echo "WARN: could not read the screen size - coordinates not range-checked." >&2
    return 0
  fi
  read -r w h s <<<"$dims"
  # The cached geometry is the PORTRAIT one. With the app in front rotated (a video
  # player), WDA's coordinate space is the rotated frame, and checking against the
  # portrait size refused every tap right of the portrait width - which pushed whole
  # sessions onto raw curl. Ask WDA (10 ms) and swap; anything unreadable = portrait.
  local orient="" land=""
  if [ -n "$_MEMO_WDA" ]; then
    session
    orient="$(wda_get "/session/$_MEMO_SID/orientation" 2>/dev/null \
      | python3 -c 'import sys,json
try: print(json.load(sys.stdin)["value"])
except Exception: pass' 2>/dev/null || true)"
    case "$orient" in LANDSCAPE|UIA_DEVICE_ORIENTATION_LANDSCAPERIGHT) land=1; local t="$w"; w="$h"; h="$t" ;; esac
  fi
  while [ "$#" -ge 2 ]; do
    x="$1"; y="$2"; shift 2
    case "$x,$y" in
      ,*|*,|*[!0-9,]*) echo "ERROR: coordinates must be non-negative integers, got '$x','$y'" >&2; exit 2 ;;
    esac
    if [ "$x" -ge "$w" ] || [ "$y" -ge "$h" ]; then
      echo "ERROR: $x,$y is off-screen - this device is ${w}x${h} POINTS${land:+ in LANDSCAPE, as the app in front is now}." >&2
      echo "  Screenshots of it are $((w * s))x$((h * s)) PIXELS: divide by $s to get points." >&2
      exit 2
    fi
  done
}

# One session per PROCESS, not per command: a batch of taps through `do` pays the
# create/delete round trip once.
#
# It sets the global $_MEMO_SID instead of printing the id, and it must NOT be called
# as `sid=$(session)`: a command substitution is a subshell, so both the assignment and
# any trap installed inside it would die with that subshell - measured 2026-08-27 as a
# tap that reported "tapped 220,904" while the session had already been torn down and
# nothing happened on screen. Teardown is the one EXIT trap installed below.
#
# WebDriverAgent holds ONE session per device: a POST /session voids the one before it.
# So a process JOINS the session WDA has now (GET /status names it) and creates one only
# when there is none, the way wda_el.py does. Two sim-ui processes on one device used to
# void each other's session at every start and every exit (2026-12-03: an orientation
# script in the background and a tap 150 ms apart; the tap never landed and the run read
# as the hang under test). And no process deletes the session on exit any more: a delete
# voided every process that had joined it (measured 2026-12-04, three parallel loops of
# `orientation` on one simulator: 28 of 45 calls "invalid session id" with join-and-delete,
# 21 of 45 with the old create-and-delete). The session stays for the next command; a
# session without a bundle id follows whatever app is in front, as one `do` batch always did.
session() {
  [ -n "$_MEMO_SID" ] && return 0
  _MEMO_SID="$(curl -s -m 10 "$WDA/status" | python3 -c '
import sys, json
try:
    print(json.load(sys.stdin).get("sessionId") or "")
except Exception:
    pass' 2>/dev/null || true)"
  [ -n "$_MEMO_SID" ] && return 0
  new_session
}
new_session() {
  _MEMO_SID="$(curl -s -X POST "$WDA/session" -H 'Content-Type: application/json' \
    -d '{"capabilities":{"alwaysMatch":{"platformName":"iOS"}}}' \
    | python3 -c "import sys,json;print(json.load(sys.stdin)['value']['sessionId'])")"
}
# The trap keeps the script's own exit status, and refuses to call an unfinished run a
# success. macOS's /bin/bash (3.2) hands an EXIT trap $?=0 after a shell error such as a
# missing argument under `set -u` ("$1: unbound variable"), so such a run ended a whole
# `do` batch with exit 0 (2026-11-14: `do 'waitid x --timeout' 'foreground'` stopped after
# the first step and reported success). _DONE is set only where the script finishes on
# purpose; a 0 without it is that shell error and becomes 1.
_DONE=""
# A `do` batch that stops on a failed step used to leave the reader blind: the next call was
# almost always "what is on the screen now?", one more round trip at ~8s of model time each
# (11 sessions, 2026-11-05..13: 76 of ~200 minutes were gaps between calls). So the screen
# as it was at the failure is printed right here. Not for usage errors (2), signals (130,
# 143), a tolerated step (it runs in a subshell, which does not inherit this trap) or a
# WDA that never answered. SIMUI_FAIL_SUMMARY=0 turns it off.
_IN_DO=""; _DO_STEP=""
fail_summary() {
  [ -n "$_IN_DO" ] && [ -n "$_MEMO_WDA" ] && [ "${SIMUI_FAIL_SUMMARY:-1}" != 0 ] || return 0
  case "$1" in 0|2|130|143) return 0 ;; esac
  {
    echo "--- the batch stopped at: $_DO_STEP - the screen now (front app, then visible labelled elements):"
    curl -s -m 10 "$WDA/wda/activeAppInfo" | python3 -c '
import sys, json
try:
    v = json.load(sys.stdin).get("value") or {}
    print("front app: %s pid %s" % (v.get("bundleId"), v.get("pid")))
except Exception:
    print("front app: (WebDriverAgent did not say)")' || true
    curl -s -m 20 "$WDA/source?format=json" | python3 "$HERE/wda_tree.py" --names 2>/dev/null \
      | awk 'NR <= 40 { print } END { if (NR > 40) print "... and " NR - 40 " more line(s), the bottom of the screen - `elements --names` lists them all" }' || true
    echo "---"
  } >&2
}
trap '_rc=$?; [ "$_rc" = 0 ] && [ -z "$_DONE" ] && _rc=1; fail_summary "$_rc"; [ -n "$_WDA_OUT" ] && rm -f "$_WDA_OUT"; exit $_rc' EXIT

# A polling helper (wda_el.py, wda_tree.py --match) runs as a CHILD that this shell waits
# for, so a TERM or INT sent to the script alone (`timeout`, a killed batch) takes the
# child down too. Bash defers a trap until the foreground command finishes, so a poll run
# in the foreground kept hitting WebDriverAgent until its own timeout after the script died.
# The traps are installed per call because a tolerated `do` step ('?step') runs in a
# ( subshell ), and a subshell resets the traps it inherited.
_CHILD=""
run_child() {
  local rc=0
  trap '[ -n "$_CHILD" ] && kill "$_CHILD" 2>/dev/null; exit 143' TERM
  trap '[ -n "$_CHILD" ] && kill "$_CHILD" 2>/dev/null; exit 130' INT
  "$@" & _CHILD=$!
  wait "$_CHILD" || rc=$?
  _CHILD=""
  return "$rc"
}

# Validates a number of seconds (or ms) given on the command line before it goes into a
# JSON body or a poll loop: "abc" used to reach WebDriverAgent, which accepted some of it
# (`drag ... abc` reported "dragged"), and a missing value ended a batch silently.
#   need_num NAME VALUE [int]
need_num() {
  local re='^[0-9]+([.][0-9]+)?$'
  [ "${3:-}" = int ] && re='^[0-9]+$'
  if [[ ! "${2:-}" =~ $re ]]; then
    echo "ERROR: $1 must be a non-negative ${3:+whole }number, got '${2:-}'" >&2
    exit 2
  fi
}

# Prints the front alert's text, or nothing and returns 1 when there is no alert.
alert_text() {
  wda_get "/session/$1/alert/text" | python3 -c '
import sys, json
try:
    v = json.load(sys.stdin).get("value")
except Exception:
    sys.exit(1)
if v is None or isinstance(v, dict):   # {"error": "no such alert"} arrives as a dict
    sys.exit(1)
print(v)
'
}

# Every write to WebDriverAgent goes through here, and a refusal ENDS the command with a
# non-zero exit. It used to be a WARN followed by "tapped X,Y": a batch then walked on over
# a gesture that never happened, and a hand-rolled curl with its output thrown away turned
# an "unknown command" into a whole scenario run that tested nothing (2026-11-13).
#   wda_post PATH JSON-BODY     PATH is relative to the WDA root, e.g. /session/$sid/actions
#
# A request answered "invalid session id" was not executed: the session it named is gone
# (another client opened a new one, or WDA restarted). It is sent once more on the session
# WDA has now, with a NOTE; a second refusal is an error that names the cause.
#   wda_req METHOD PATH [JSON-BODY]   prints the reply; exit 1 when WDA does not answer
wda_req() {
  local m="$1" path="$2" body="${3:-}" resp old
  _wda_curl() {
    if [ "$m" = POST ]; then curl -s -m 60 -X POST "$WDA$path" -H 'Content-Type: application/json' -d "$body"
    else curl -s -m 30 "$WDA$path"; fi
  }
  resp="$(_wda_curl)" || { echo "ERROR: no answer from WebDriverAgent on :$WDA_PORT for $m $path" >&2; exit 1; }
  case "$resp" in
    *'"invalid session id"'*)
      old="$(printf '%s' "$path" | sed -nE 's#^/session/([^/]+)/.*#\1#p')"
      if [ -n "$old" ]; then
        [ "$_MEMO_SID" = "$old" ] && _MEMO_SID=""
        session
        # WDA can still name the session that just refused (it was deleted, not replaced).
        [ "$_MEMO_SID" = "$old" ] && new_session
        if [ "$_MEMO_SID" != "$old" ]; then
          echo "NOTE: another WebDriverAgent client replaced the session - re-sent $m ${path#/session/$old} on $_MEMO_SID" >&2
          path="/session/$_MEMO_SID/${path#/session/$old/}"
          resp="$(_wda_curl)" || { echo "ERROR: no answer from WebDriverAgent on :$WDA_PORT for $m $path" >&2; exit 1; }
        fi
      fi
      case "$resp" in *'"invalid session id"'*)
        echo "ERROR: WebDriverAgent refused $m $path with \"invalid session id\" - nothing happened on the device." >&2
        echo "  Another client keeps replacing the one session WDA holds (a hand-written curl or script, Appium," >&2
        echo "  a second driver). Run device commands one after another - one \`do\` batch - not side by side." >&2
        exit 1 ;;
      esac ;;
  esac
  _WDA_PATH="$path"
  printf '%s\n' "$resp"
}

# A GET is read through a pipe, so a re-attach it makes lives only in that subshell; the
# next request of this process then re-attaches once more, which costs one round trip.
wda_get() { wda_req GET "$1"; }

_WDA_OUT=""
wda_post() {
  local resp path
  # Not resp="$(wda_req ...)": wda_req re-attaches by setting $_MEMO_SID, which a
  # command substitution would lose. A file keeps the reply and the shell's state.
  [ -n "$_WDA_OUT" ] || _WDA_OUT="$(mktemp -t simui-wda)"
  wda_req POST "$1" "$2" > "$_WDA_OUT"
  resp="$(cat "$_WDA_OUT")"; path="$_WDA_PATH"
  case "$resp" in
    *'"error"'*)
      echo "ERROR: WebDriverAgent refused POST $path - nothing happened on the device:" >&2
      printf '%s\n' "$resp" | python3 -c '
import sys, json
raw = sys.stdin.read()
try:
    v = json.loads(raw)["value"]; print("  %s: %s" % (v.get("error"), str(v.get("message", ""))[:400]))
except Exception:
    print("  " + raw[:400])' >&2
      exit 1 ;;
  esac
  _WDA_RESP="$resp"
}

# A tap on an app that fast refresh changed under it. 2026-11-21: a run screen's pause
# button "stopped working" three times, each right after a JS file was edited (or restored
# with `git checkout --`) while the run was on screen; after a cold relaunch the same code
# paused every time. State from before the refresh (a listener holding its old closure)
# ignored the tap, and the change under test got the blame. So before the first tap of a
# call: when the app in front is THIS repo's app (bundle id from .simulator-verify/config.md
# of the repo at $SIMUI_REPO, else of the current directory; a worktree reads the main
# checkout's, like rig-check.sh) and a source file there is newer than the app's process,
# say so - once per call, so a `do` batch pays it once. Simulator only: a phone's process
# start is not readable from the Mac. ~0.1 s (measured 2026-11-26). SIMUI_HOT_CHECK=0 = off.
# Callers run it as `warn_if_hot_reloaded || true`, which also turns off errexit inside it:
# a check that cannot answer must never end the tap it only comments on.
_HOT_CHECKED=""
warn_if_hot_reloaded() {
  [ -z "$_HOT_CHECKED" ] && [ "${SIMUI_HOT_CHECK:-1}" != 0 ] || return 0
  _HOT_CHECKED=1
  [ "$(kind)" = sim ] || return 0
  local repo cfg bundle front pid lstart started ref changed n
  repo="$(git -C "${SIMUI_REPO:-$PWD}" rev-parse --show-toplevel 2>/dev/null)" || return 0
  cfg="$repo/.simulator-verify/config.md"
  [ -f "$cfg" ] || cfg="$(cd "$repo" && cd "$(git rev-parse --git-common-dir 2>/dev/null)/.." 2>/dev/null && pwd)/.simulator-verify/config.md"
  [ -f "$cfg" ] || return 0
  # The same parse as rig-check.sh: any line naming the bundle id, bold or not. The
  # bold-only grep found nothing in a config written "- bundle id: `...`", and under
  # pipefail that empty grep ended every tap with exit 1 and no message (2026-12-03).
  bundle="$(grep -m1 -i 'bundle id' "$cfg" 2>/dev/null | grep -oE '`[A-Za-z0-9._-]+`' | head -1 | tr -d '`')"
  if [ -z "$bundle" ]; then
    echo "WARN: no bundle id in $cfg - the fast-refresh check is skipped for this call." >&2
    return 0
  fi
  front="$(curl -s -m 5 "$WDA/wda/activeAppInfo" | python3 -c '
import sys, json
try:
    v = json.load(sys.stdin).get("value") or {}
    print(v.get("bundleId") or "", v.get("pid") or "")
except Exception:
    pass' 2>/dev/null)"
  pid="${front#* }"
  [ "${front%% *}" = "$bundle" ] && [ -n "$pid" ] || return 0
  lstart="$(LC_ALL=C ps -o lstart= -p "$pid" 2>/dev/null)"
  started="$(LC_ALL=C date -j -f '%a %b %e %T %Y' "$(echo $lstart)" +%s 2>/dev/null)" || return 0
  [ -n "$started" ] || return 0
  ref="$(mktemp -t simui-hot)" || return 0
  touch -t "$(date -r "$started" +%Y%m%d%H%M.%S)" "$ref"
  changed="$(cd "$repo" && find . \( -name node_modules -o -name .git -o -name ios -o -name android \
      -o -name build -o -name dist -o -name coverage -o -name '.*' ! -name . \) -prune -o -type f \
      \( -name '*.ts' -o -name '*.tsx' -o -name '*.js' -o -name '*.jsx' -o -name '*.mjs' -o -name '*.cjs' -o -name '*.json' \) \
      -newer "$ref" -print 2>/dev/null | sed 's#^\./##')"
  rm -f "$ref"
  [ -n "$changed" ] || return 0
  n="$(printf '%s\n' "$changed" | grep -c .)"
  echo "WARN: $n source file(s) in $repo changed after $bundle (pid $pid) started at $(date -r "$started" +%H:%M:%S), e.g. $(printf '%s\n' "$changed" | head -2 | paste -sd, - | sed 's/,/, /g')." >&2
  echo "      The app runs them through fast refresh, and state from before it can ignore this tap - judge a" >&2
  echo "      result only after a cold start (relaunch $bundle)." >&2
}

pointer_actions() {
  session
  wda_post "/session/$_MEMO_SID/actions" \
    "{\"actions\":[{\"type\":\"pointer\",\"id\":\"f1\",\"parameters\":{\"pointerType\":\"touch\"},\"actions\":$1}]}"
}

# Every command lives in this function so `do` can run a whole route inside ONE
# process - one WDA session, one geometry lookup, one ownership check - and, far more
# importantly, inside ONE Claude round trip.
dispatch() {
cmd="${1:-}"; shift || true
case "$cmd" in
  devices)
    xcrun simctl list devices booted | grep -i booted
    # Physical iPhones on the cable, in the same "name (udid) (state)" shape.
    xcrun devicectl list devices 2>/dev/null | awk '$0 ~ /physical/ && $0 ~ /connected/' \
      | sed -E 's/^ *(.*[^ ]) +([0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}) \(UDID\).*$/    \1 (\2) (Connected iPhone)/' || true
    ;;

  elements)
    ensure_wda
    # The tree read, or a named failure. `curl -m` used to hand an empty body to wda_tree.py,
    # which died in a JSON traceback, and wda-sim.sh's gate printed only "elements --all
    # failed" (2026-12-04, again 2026-12-09: /source took 16-26 s at load average 25-50).
    _source() {
      local _t="${SIMUI_SOURCE_TIMEOUT:-20}" _o _rc=0
      _o="$(curl -s -m "$_t" "$WDA/source?format=json")" || _rc=$?
      if [ -z "$_o" ]; then
        echo "ERROR: WDA $WDA/source gave no answer within ${_t}s (curl exit $_rc; Mac load average $(sysctl -n vm.loadavg 2>/dev/null | tr -d '{}' | awk '{print $1}')). On a loaded Mac one tree read took 16-26 s (2026-12-09): retry when the load drops, or raise SIMUI_SOURCE_TIMEOUT." >&2
        exit 1
      fi
      printf '%s\n' "$_o"
    }
    ALL=""
    SETTLED=0
    _fmt=()
    while [ "$#" -gt 0 ]; do
      case "$1" in
        --all) ALL="--all" ;;
        --settled) SETTLED=1 ;;
        --names) _fmt+=(--names) ;;
        --grep)
          if [ -z "${2:-}" ]; then echo "usage: elements [--all] [--settled] [--grep REGEX] [--names]" >&2; exit 2; fi
          _fmt+=(--grep "$2"); shift ;;
        *) echo "unknown flag for elements: $1" >&2; exit 2 ;;
      esac
      shift
    done
    # Answering this query makes UITabBarController instantiate EVERY child controller,
    # so a screen you never navigated to can mount just because you measured
    # (2026-07-30: a lazy tab mounted by the read itself). Never use it to prove a screen was not mounted.
    echo "NOTE: reading the a11y tree mounts every tab's controller - it is not a passive read." >&2
    if [ "$SETTLED" -eq 0 ]; then
      _src="$(_source)" || exit 1
      printf '%s\n' "$_src" | python3 "$HERE/wda_tree.py" $ALL "${_fmt[@]+"${_fmt[@]}"}"
    else
      # One read right after a tap is a FRAME of an animation, not the state: a
      # dismissing keyboard or a sheet mid-transition reads as "gone" and is back
      # in the next frame (2026-08-29: "no keyboard, grabber Expanded" read once,
      # keyboard present 4 s later - a false CONFIRMED for tap-to-dismiss). Two
      # reads that agree are the state; two that differ are refused, with the diff.
      # The status-bar clock is in the tree, so a minute boundary inside the gap
      # would read as motion - compare with every HH:MM label normalised.
      _gap="${SIMUI_SETTLE_SECONDS:-2}"
      _src="$(_source)" || exit 1
      _first="$(printf '%s\n' "$_src" | python3 "$HERE/wda_tree.py" $ALL)"
      sleep "$_gap"
      _src="$(_source)" || exit 1
      _second="$(printf '%s\n' "$_src" | python3 "$HERE/wda_tree.py" $ALL)"
      _norm() { sed -E 's/"label":"[0-9]{1,2}:[0-9]{2}"/"label":"HH:MM"/g'; }
      if [ "$(printf '%s' "$_first" | _norm)" != "$(printf '%s' "$_second" | _norm)" ]; then
        echo "ERROR: the a11y tree changed between two reads ${_gap}s apart - the screen is still moving (keyboard, sheet, transition), so neither read is its state. Wait and read again; what changed:" >&2
        diff <(printf '%s\n' "$_first") <(printf '%s\n' "$_second") | head -20 >&2 || true
        exit 3
      fi
      # --grep / --names only change what is PRINTED: the comparison above ran on the
      # whole tree, so a filter can never hide the motion that makes a read unusable.
      if [ "${#_fmt[@]}" -gt 0 ]; then
        printf '%s\n' "$_second" | python3 "$HERE/wda_tree.py" --refilter "${_fmt[@]}"
      else
        printf '%s\n' "$_second"
      fi
    fi
    ;;

  # --- one element by testID --------------------------------------------------
  # A tree read asks the app for the visibility of EVERY node (1.7-4.2s on a large app); a
  # lookup by accessibility id plus `displayed` on the hit is ~0.2s and evaluates the
  # same visibility function. See wda_el.py for exactly what the lookup matches.
  waitid|tapid|el)
    ensure_wda
    if [ -z "${1:-}" ]; then echo "usage: $cmd ID$([ "$cmd" = waitid ] && echo ' [--timeout S] [--exists]')" >&2; exit 2; fi
    _id="$1"; shift
    _el_args=()
    while [ "$#" -gt 0 ]; do
      case "$1" in
        --timeout) [ "$cmd" = waitid ] || { echo "unknown flag for $cmd: $1" >&2; exit 2; }
                   need_num "--timeout" "${2:-}"
                   _el_args+=(--timeout "$2"); shift 2 ;;
        --exists)  [ "$cmd" = waitid ] || { echo "unknown flag for $cmd: $1" >&2; exit 2; }
                   _el_args+=(--exists); shift ;;
        *) echo "unknown flag for $cmd: $1" >&2; exit 2 ;;
      esac
    done
    session
    if [ "$cmd" = tapid ]; then warn_if_hot_reloaded || true; fi
    case "$cmd" in waitid) _sub=wait ;; tapid) _sub=tap ;; *) _sub=info ;; esac
    run_child python3 "$HERE/wda_el.py" --port "$WDA_PORT" --sid "$_MEMO_SID" "$_sub" "$_id" "${_el_args[@]+"${_el_args[@]}"}"
    ;;

  # Types into ONE field addressed by testID and reads the field back. `type` sends keys
  # to whatever has focus and never looks at the result: in one app's search it left a cut
  # word ("yo" / "yog") in 3 of 5 runs on 2026-11-14 and 10 of 10 one morning later, and
  # full words in other runs - it depends on state, so it cannot be trusted. This goes
  # through the element itself (XCTest focuses it and types with its own synchronisation):
  # 25 of 25 exact, 1.2-2.5s for the whole command, also after the field had lost focus.
  # Replaces the field's text unless --append; exit 1 when the field does not hold what was
  # typed (--expect VALUE for a field that formats its input, e.g. a phone mask). A trailing
  # "\n" is sent as Return only AFTER the read-back matched. An element that is not a text
  # field is refused untouched. The text goes as --text=VALUE so one starting with "-" is text.
  typeid)
    ensure_wda
    if [ "$#" -lt 2 ]; then echo "usage: typeid ID TEXT [--append] [--expect VALUE]" >&2; exit 2; fi
    _id="$1"; _text="$2"; shift 2
    _ty_args=()
    while [ "$#" -gt 0 ]; do
      case "$1" in
        --append) _ty_args+=(--append); shift ;;
        --expect) if [ "$#" -lt 2 ]; then echo "usage: typeid ID TEXT [--append] [--expect VALUE]" >&2; exit 2; fi
                  _ty_args+=("--expect=$2"); shift 2 ;;
        *) echo "unknown flag for typeid: $1" >&2; exit 2 ;;
      esac
    done
    session
    run_child python3 "$HERE/wda_el.py" --port "$WDA_PORT" --sid "$_MEMO_SID" type "$_id" "--text=$_text" "${_ty_args[@]+"${_ty_args[@]}"}"
    ;;

  tap)
    ensure_wda
    assert_in_bounds "${1:-}" "${2:-}"
    warn_if_hot_reloaded || true
    pointer_actions "[{\"type\":\"pointerMove\",\"duration\":0,\"x\":$1,\"y\":$2},{\"type\":\"pointerDown\",\"button\":0},{\"type\":\"pause\",\"duration\":100},{\"type\":\"pointerUp\",\"button\":0}]"
    echo "tapped $1,$2"
    ;;

  doubletap)
    ensure_wda
    assert_in_bounds "${1:-}" "${2:-}"
    pointer_actions "[{\"type\":\"pointerMove\",\"duration\":0,\"x\":$1,\"y\":$2},{\"type\":\"pointerDown\",\"button\":0},{\"type\":\"pause\",\"duration\":50},{\"type\":\"pointerUp\",\"button\":0},{\"type\":\"pause\",\"duration\":100},{\"type\":\"pointerDown\",\"button\":0},{\"type\":\"pause\",\"duration\":50},{\"type\":\"pointerUp\",\"button\":0}]"
    echo "double-tapped $1,$2"
    ;;

  longpress)
    ensure_wda
    assert_in_bounds "${1:-}" "${2:-}"
    dur="${3:-800}"; need_num "DURATION_MS" "$dur" int
    pointer_actions "[{\"type\":\"pointerMove\",\"duration\":0,\"x\":$1,\"y\":$2},{\"type\":\"pointerDown\",\"button\":0},{\"type\":\"pause\",\"duration\":$dur},{\"type\":\"pointerUp\",\"button\":0}]"
    echo "long-pressed $1,$2 (${dur}ms)"
    ;;

  swipe)
    ensure_wda
    assert_in_bounds "${1:-}" "${2:-}" "${3:-}" "${4:-}"
    dur="${5:-300}"; need_num "DURATION_MS" "$dur" int
    pointer_actions "[{\"type\":\"pointerMove\",\"duration\":0,\"x\":$1,\"y\":$2},{\"type\":\"pointerDown\",\"button\":0},{\"type\":\"pointerMove\",\"duration\":$dur,\"x\":$3,\"y\":$4},{\"type\":\"pointerUp\",\"button\":0}]"
    echo "swiped $1,$2 -> $3,$4"
    ;;

  type)
    if [ "$#" -eq 0 ]; then echo 'usage: type "text"' >&2; exit 2; fi
    ensure_wda
    session; sid="$_MEMO_SID"
    # A device drops characters from a burst ("5125550199" landed as "(519) 9" on an
    # iPhone 12), so on a phone every character is its own request with a pause between
    # them. SIMUI_TYPE_DELAY (seconds) forces that mode on a simulator too - segmented
    # OTP boxes lose characters there the same way.
    _delay="${SIMUI_TYPE_DELAY:-}"
    if [ -z "$_delay" ] && [ "$(kind)" = device ]; then _delay=0.35; fi
    if [ -n "$_delay" ]; then
      need_num "SIMUI_TYPE_DELAY" "$_delay"
      # The bodies are built first and sent from THIS shell: inside `| while` every
      # wda_post ran in a pipeline subshell, so its `exit 1` on a refusal ended only that
      # subshell and the command still printed "typed".
      _bodies=()
      while IFS= read -r _body; do _bodies+=("$_body"); done < <(printf '%s' "$1" \
        | python3 -c 'import sys,json; [print(json.dumps({"value":[c]})) for c in sys.stdin.read()]')
      for _body in "${_bodies[@]+"${_bodies[@]}"}"; do
        wda_post "/session/$sid/wda/keys" "$_body"
        sleep "$_delay"
      done
      echo "typed (one character per request, ${_delay}s apart): $1"
    else
      wda_post "/session/$sid/wda/keys" \
        "$(printf '%s' "$1" | python3 -c 'import sys,json; print(json.dumps({"value":[sys.stdin.read()]}))')"
      echo "typed: $1"
    fi
    ;;

  button)
    if [ -z "${1:-}" ]; then echo "usage: button HOME|ENTER|VOLUME_UP|VOLUME_DOWN" >&2; exit 2; fi
    ensure_wda
    case "$1" in
      # In-process, and `return` not `exit`: this used to re-run the script and then
      # `exit`, which ended a whole `do` batch right after the keystroke - every step
      # behind it silently never ran (seen in three batches before it was noticed).
      ENTER) dispatch type $'\n'; return ;;
      HOME) name="home" ;;
      VOLUME_UP) name="volumeup" ;;
      VOLUME_DOWN) name="volumedown" ;;
      *) echo "unsupported button: $1" >&2; exit 1 ;;
    esac
    session; sid="$_MEMO_SID"
    wda_post "/session/$sid/wda/pressButton" "{\"name\":\"$name\"}"
    echo "pressed $1"
    ;;

  # --- commands sessions kept writing by hand with raw curl -------------------
  # 106 raw curl calls to WDA in ten days of transcripts, each one a chance to use a
  # stale session id, a sessionless path that does not exist, or to throw the error away.
  drag)
    ensure_wda
    assert_in_bounds "${1:-}" "${2:-}" "${3:-}" "${4:-}"
    _hold="${5:-0.5}"; need_num "SECONDS" "$_hold"
    session
    wda_post "/session/$_MEMO_SID/wda/dragfromtoforduration" \
      "{\"fromX\":$1,\"fromY\":$2,\"toX\":$3,\"toY\":$4,\"duration\":$_hold}"
    echo "dragged $1,$2 -> $3,$4 (${_hold}s hold)"
    ;;

  lock|unlock)
    ensure_wda
    wda_post "/wda/$cmd" '{}'
    echo "${cmd}ed"
    ;;

  locked)
    ensure_wda
    curl -s -m 10 "$WDA/wda/locked" | python3 -c '
import sys, json
v = json.load(sys.stdin).get("value")
if not isinstance(v, bool):
    sys.stderr.write("ERROR: WebDriverAgent did not report the lock state: %r\n" % (v,)); sys.exit(1)
print("true" if v else "false")'
    ;;

  # `launch` foregrounds too, but through simctl/devicectl and with launch arguments in
  # play; this is WDA's own activate - no arguments, no restart, same call on a phone.
  activate)
    ensure_wda
    if [ -z "${1:-}" ]; then echo "usage: activate BUNDLE_ID" >&2; exit 2; fi
    sound_gate
    session
    # json.dumps, not string pasting: a quote in the argument used to add fields to the body.
    wda_post "/session/$_MEMO_SID/wda/apps/activate" \
      "$(python3 -c 'import sys,json; print(json.dumps({"bundleId": sys.argv[1]}))' "$1")"
    echo "activated $1"
    ;;

  foreground)
    ensure_wda
    curl -s -m 10 "$WDA/wda/activeAppInfo" | python3 -c '
import sys, json
v = json.load(sys.stdin).get("value") or {}
if not v.get("bundleId"):
    sys.stderr.write("ERROR: WebDriverAgent did not name a foreground app: %r\n" % (v,)); sys.exit(1)
print("%s pid %s" % (v["bundleId"], v.get("pid")))'
    ;;

  orientation)
    ensure_wda
    session
    wda_get "/session/$_MEMO_SID/orientation" | python3 -c '
import sys, json
v = json.load(sys.stdin).get("value")
if not isinstance(v, str):
    sys.stderr.write("ERROR: WebDriverAgent did not report an orientation: %r\n" % (v,)); sys.exit(1)
print(v)'
    ;;

  # Rotating the device used to be a hand-written curl beside the driver, and twice it lied
  # (2026-12-03): the script threw the replies away, so "invalid session id" and "Unable To
  # Rotate Device" (the app's lock refused it) both read as rotations that happened, and a
  # report cited them as a negative control. Here a refusal ends the command with WDA's
  # error, and an accepted rotation counts only once the app in front reports the new
  # orientation (polled up to $SIMUI_ROTATE_TIMEOUT s, default 3; one call on a phone took 1-6 s).
  rotate)
    ensure_wda
    case "${1:-}" in
      portrait|PORTRAIT) _want=PORTRAIT ;;
      landscape|landscape-left|LANDSCAPE) _want=LANDSCAPE ;;
      landscape-right|UIA_DEVICE_ORIENTATION_LANDSCAPERIGHT) _want=UIA_DEVICE_ORIENTATION_LANDSCAPERIGHT ;;
      upside-down|UIA_DEVICE_ORIENTATION_PORTRAIT_UPSIDEDOWN) _want=UIA_DEVICE_ORIENTATION_PORTRAIT_UPSIDEDOWN ;;
      *) echo "usage: rotate portrait|landscape|landscape-right|upside-down" >&2; exit 2 ;;
    esac
    _rt="${SIMUI_ROTATE_TIMEOUT:-3}"; need_num SIMUI_ROTATE_TIMEOUT "$_rt"
    session
    _t0="$(python3 -c 'import time; print(time.time())')"
    wda_post "/session/$_MEMO_SID/orientation" "{\"orientation\":\"$_want\"}"
    _got=""
    while :; do
      _got="$(wda_get "/session/$_MEMO_SID/orientation" | python3 -c '
import sys, json
try:
    v = json.load(sys.stdin).get("value")
    print(v if isinstance(v, str) else "")
except Exception:
    pass' 2>/dev/null || true)"
      [ "$_got" = "$_want" ] && break
      _el="$(python3 -c "import time; print('%.1f' % (time.time() - $_t0))")"
      if python3 -c "import sys; sys.exit(0 if $_el >= $_rt else 1)"; then
        echo "ERROR: WebDriverAgent accepted the rotation to $_want, but after ${_el}s the app in front still reports '${_got:-nothing}'." >&2
        echo "  The rotation did not happen as far as the app is concerned - its orientation lock may not allow $_want." >&2
        exit 1
      fi
      sleep 0.2
    done
    echo "rotated to $_want (app reports it after $(python3 -c "import time; print('%.1f' % (time.time() - $_t0))")s)"
    ;;

  # Alerts arrive on their own schedule and QUEUE UP. A single read a few seconds
  # after a tap that came back "no alert" is not evidence the tap did nothing
  # (2026-08-11) - wait for one, and drain the queue afterwards.
  alert)
    ensure_wda
    sub="${1:-text}"; shift || true
    session; sid="$_MEMO_SID"
    case "$sub" in
      text)
        if txt=$(alert_text "$sid"); then echo "$txt"; else echo "no alert on screen" >&2; exit 1; fi
        ;;
      wait)
        need_num "SECONDS" "${1:-15}" int
        deadline=$(( SECONDS + ${1:-15} ))
        while [ "$SECONDS" -lt "$deadline" ]; do
          if txt=$(alert_text "$sid"); then echo "$txt"; _DONE=1; exit 0; fi
          sleep 1
        done
        echo "no alert appeared within ${1:-15}s" >&2
        exit 1
        ;;
      buttons)
        if ! alert_text "$sid" >/dev/null; then echo "no alert on screen" >&2; exit 1; fi
        wda_get "/session/$sid/wda/alert/buttons" | python3 -c '
import sys, json
v = json.load(sys.stdin).get("value")
if not isinstance(v, list):
    sys.stderr.write("ERROR: WebDriverAgent did not list the alert buttons: %r\n" % (v,)); sys.exit(1)
print(json.dumps(v, ensure_ascii=False))'
        ;;
      accept|dismiss)
        all=""; [ "${1:-}" = "--all" ] && all=1
        n=0
        while txt=$(alert_text "$sid"); do
          wda_post "/session/$sid/alert/$sub" '{}'
          n=$((n + 1))
          echo "${sub}ed: $txt"
          [ -n "$all" ] || break
          sleep 1
        done
        if [ "$n" = "0" ]; then echo "no alert on screen" >&2; exit 1; fi
        # More alerts than you ever saw on screen is the signal that the taps DID land.
        if [ -n "$all" ]; then echo "$n alert(s) drained"; fi
        ;;
      *) echo "unknown: alert $sub (text|wait|buttons|accept|dismiss)" >&2; exit 1 ;;
    esac
    ;;

  screenshot)
    out="${1:-${TMPDIR:-/tmp}/sim-ui-shot.png}"
    width=""
    if [ "${2:-}" = "--width" ]; then width="${3:-}"; fi
    dev="$(udid)"
    if [ "$(kind)" = device ]; then
      # devicectl reads the phone's display directly; WDA's /screenshot on a device was
      # seen to return a stale frame, so it is not used here.
      xcrun devicectl device capture screenshot --device "$dev" --destination "$out" >/dev/null 2>&1
    else
      xcrun simctl io "$dev" screenshot "$out" >/dev/null 2>&1
      # A locked simulator's picture of a Live Activity can lag its state: after a button
      # tap the card kept the old Pause pill until the next lock while the element tree
      # already had the new one, and a "fix" for the picture was committed and reverted
      # (2026-11-21, journal solo 20261121-f554). Asked only of a WDA that is already up.
      if [ "$(curl -s -m 1 "$WDA/wda/locked" 2>/dev/null | python3 -c 'import sys,json
try: print(json.load(sys.stdin).get("value") is True)
except Exception: print(False)' 2>/dev/null)" = True ]; then
        echo "NOTE: the simulator is LOCKED - its picture of a Live Activity can lag the card's state until the next lock; judge the card from \`elements\`, not from this picture." >&2
      fi
    fi
    if [ -z "$width" ]; then
      # default: resample to the device's point width so 1px == 1pt on any simulator.
      # The width comes from the cached geometry - reading it back with `sips -g pixelWidth`
      # plus a `simctl getenv` cost ~0.2s per screenshot for a number that IS the point width.
      dims="$(device_points "$dev")"
      if [ -n "$dims" ]; then
        read -r dpw _dph _dps <<<"$dims"; width="$dpw"
      else
        pxw=$(sips -g pixelWidth "$out" | awk '/pixelWidth/ {print $2}')
        width=$(( pxw / 3 ))
      fi
    fi
    if [ "$width" != "0" ]; then
      sips --resampleWidth "$width" "$out" >/dev/null 2>&1
    fi
    echo "$out"
    ;;

  # Everything after the bundle id is forwarded to `simctl launch` as a launch argument.
  # The one that matters in practice is `-RCT_jsLocation localhost:<port>`, which points the
  # app at another Metro than the port baked into the binary - it belongs to a single launch,
  # so a relaunch without it silently sends the app back to its baked port.
  # On a phone the same four go through devicectl. The `--` before the app's arguments is
  # load-bearing there: without it devicectl parses `-RCT_jsLocation` as its own option.
  launch)
    if [ -z "${1:-}" ]; then echo "usage: launch BUNDLE_ID [ARG...]" >&2; exit 2; fi
    bundle="$1"; shift
    sound_gate
    if [ "$(kind)" = device ]; then
      xcrun devicectl device process launch --device "$(udid)" "$bundle" -- "$@"
    else
      xcrun simctl launch "$(udid)" "$bundle" "$@"
    fi
    ;;
  relaunch)
    if [ -z "${1:-}" ]; then echo "usage: relaunch BUNDLE_ID [ARG...]" >&2; exit 2; fi
    bundle="$1"; shift
    sound_gate
    if [ "$(kind)" = device ]; then
      xcrun devicectl device process launch --terminate-existing --device "$(udid)" "$bundle" -- "$@"
    else
      xcrun simctl terminate "$(udid)" "$bundle" 2>/dev/null || true; xcrun simctl launch "$(udid)" "$bundle" "$@"
    fi
    ;;
  terminate)
    if [ -z "${1:-}" ]; then echo "usage: terminate BUNDLE_ID" >&2; exit 2; fi
    if [ "$(kind)" = device ]; then
      _pid="$(device_app_pid "$(udid)" "$1")"
      if [ -z "$_pid" ]; then echo "$1 is not running on $(udid)" >&2; exit 1; fi
      xcrun devicectl device process terminate --device "$(udid)" --pid "$_pid"
    else
      xcrun simctl terminate "$(udid)" "$1"
    fi
    ;;
  openurl)
    if [ -z "${1:-}" ]; then echo "usage: openurl URL" >&2; exit 2; fi
    sound_gate
    if [ "$(kind)" = device ]; then
      xcrun devicectl device process openURL --device "$(udid)" "$1"
    else
      xcrun simctl openurl "$(udid)" "$1"
    fi
    ;;

  # --- batching and waiting --------------------------------------------------
  # `do` is the answer to the real cost of driving a simulator: not the milliseconds
  # WDA takes, but the fact that every single step used to be its own Claude round
  # trip. A known route belongs in ONE call.
  #   sim-ui.sh do 'tap 220 904' 'waitfor Schedule' 'elements'
  # Steps are the script's own subcommands. A step prefixed with ? may fail without
  # aborting the batch; a step starting with # is a comment. With no arguments the
  # steps are read from stdin, one per line.
  do)
    if [ "$#" -eq 0 ]; then
      _steps=()
      while IFS= read -r _line; do _steps+=("$_line"); done
    else
      _steps=("$@")
    fi
    _IN_DO=1
    for _step in "${_steps[@]}"; do
      _tol=""
      case "$_step" in
        ""|\#*) continue ;;
        \?*) _tol=1; _step="${_step#\?}" ;;
      esac
      _DO_STEP="$_step"
      printf '\xc2\xbb %s\n' "$_step"
      if [ -n "$_tol" ]; then
        # A subshell, not just `|| true`: several branches report failure with `exit`,
        # which ends the whole script however the caller guards it.
        ( eval "dispatch $_step" ) || echo "  (step failed - tolerated)"
      else
        eval "dispatch $_step"
      fi
    done
    ;;

  # Screen recording, simulator or phone, with a stop that proves the file exists.
  # Simulator: `simctl io recordVideo` in the background. A recorder that dies WITHOUT its
  # SIGINT (kill -9, a killed parent) keeps the simulator's one recording slot: every later
  # recordVideo fails "A recording is already in progress" with no recorder process left,
  # and only a shutdown + boot of that simulator frees it (both verified 2026-12-04). A bash
  # `wait` meant for other background jobs also waited on a recorder (2026-12-03, a 10-minute
  # stall and a 1.6 GB file); here the recorder belongs to no batch.
  # Phone: ios-screen-record.swift over USB (video only - no audio track, so nothing plays
  # on the Mac), one file per segment because iOS ends a recording when the screen rotates.
  # Not `devicectl capture screenshot` in a loop: ~1 s a frame, and WDA taps landed 5-10 s
  # late while it ran. A static screen writes no frames, so a file's duration ends at its
  # last change, not at the stop.
  record)
    _dev="$(udid)"; mkdir -p "$SIMUI_CACHE_DIR"; _rf="$SIMUI_CACHE_DIR/record-$_dev"
    _ralive() { [ -f "$_rf.pid" ] && kill -0 "$(cat "$_rf.pid")" 2>/dev/null; }
    _rfiles() { if [ "$(cat "$_rf.kind" 2>/dev/null)" = device ]; then ls "${1%.*}"-[0-9][0-9].mov 2>/dev/null; else ls "$1" 2>/dev/null; fi; }
    case "${1:-}" in
      start)
        _out="${2:-}"
        case "$_out" in *.mov|*.mp4) ;; *) echo "usage: record start OUT.mov   |   record stop" >&2; exit 2 ;; esac
        case "$_out" in /*) ;; *) _out="$PWD/$_out" ;; esac
        if _ralive; then echo "ERROR: a recording of $_dev already runs (pid $(cat "$_rf.pid"), $(cat "$_rf.out")) - record stop first." >&2; exit 1; fi
        mkdir -p "$(dirname "$_out")"
        : > "$_rf.log"
        if [ "$(kind)" = device ]; then
          _bin="$SIMUI_CACHE_DIR/ios-screen-record"
          if [ ! -x "$_bin" ] || [ "$HERE/ios-screen-record.swift" -nt "$_bin" ]; then
            echo "building the phone recorder (once, ~1 min)..." >&2
            swiftc -O -o "$_bin" "$HERE/ios-screen-record.swift" >"$_rf.log" 2>&1 || {
              echo "ERROR: could not build $HERE/ios-screen-record.swift:" >&2; tail -5 "$_rf.log" >&2; exit 1; }
          fi
          _name="$(xcrun devicectl list devices 2>/dev/null | grep -F "$_dev" | sed -E 's/  +.*//' | head -1)"
          rm -f "${_out%.*}"-[0-9][0-9].mov
          nohup "$_bin" "$_dev" "$_out" "$_name" >"$_rf.log" 2>&1 &
          echo $! > "$_rf.pid"; echo device > "$_rf.kind"; echo "$_out" > "$_rf.out"
          for _i in $(seq 1 60); do
            grep -q '^RECORDING' "$_rf.log" && break
            _ralive || break
            sleep 0.5
          done
          if ! grep -q '^RECORDING' "$_rf.log"; then
            echo "ERROR: the phone recording did not start:" >&2; tail -3 "$_rf.log" >&2
            _ralive && kill -INT "$(cat "$_rf.pid")" 2>/dev/null; rm -f "$_rf.pid"; exit 1
          fi
          echo "recording $_dev to ${_out%.*}-00.mov (a new -NN file after each rotation; pid $(cat "$_rf.pid")). stop: sim-ui.sh record stop"
        else
          rm -f "$_out"
          nohup xcrun simctl io "$_dev" recordVideo --codec h264 --force "$_out" >"$_rf.log" 2>&1 &
          echo $! > "$_rf.pid"; echo sim > "$_rf.kind"; echo "$_out" > "$_rf.out"
          sleep 1.5
          if ! _ralive || grep -q 'already in progress' "$_rf.log"; then
            if grep -q 'already in progress' "$_rf.log"; then
              echo "ERROR: $_dev's recording slot is taken, and no recorder of this driver holds it - a recorder" >&2
              echo "  was killed without its SIGINT (kill -9, a killed parent). Only a reboot of that simulator frees it:" >&2
              echo "  xcrun simctl shutdown $_dev && xcrun simctl boot $_dev" >&2
            else
              echo "ERROR: simctl recordVideo ended at once:" >&2; tail -3 "$_rf.log" >&2
            fi
            rm -f "$_rf.pid"; exit 1
          fi
          echo "recording $_dev to $_out (pid $(cat "$_rf.pid")). stop: sim-ui.sh record stop"
        fi
        ;;
      stop)
        if ! _ralive; then
          echo "ERROR: no recording of $_dev is running${_rf:+ (last: $(cat "$_rf.out" 2>/dev/null || echo none))}." >&2
          rm -f "$_rf.pid"; exit 1
        fi
        _pid="$(cat "$_rf.pid")"; _out="$(cat "$_rf.out")"
        kill -INT "$_pid" 2>/dev/null || true
        for _i in $(seq 1 60); do kill -0 "$_pid" 2>/dev/null || break; sleep 0.5; done
        if kill -0 "$_pid" 2>/dev/null; then
          # Never SIGKILL a simulator recorder: that is what takes the slot until a reboot.
          echo "ERROR: the recorder (pid $_pid) did not finish within 30 s of its SIGINT; it was left running." >&2
          exit 1
        fi
        rm -f "$_rf.pid"
        _n=0
        while read -r _f; do
          [ -n "$_f" ] || continue
          _sz="$(stat -f %z "$_f" 2>/dev/null || echo 0)"
          [ "$_sz" -gt 0 ] || continue
          # Each step guarded: under set -e a failing last command of an && list ends the
          # script, and an unreadable file (ffprobe exit 1) did so with no message at all.
          _dur=""
          if command -v ffprobe >/dev/null; then
            _dur="$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$_f" 2>/dev/null || true)"
          fi
          if [ -n "$_dur" ]; then _dur="$(printf '%.1f' "$_dur" 2>/dev/null || true)"; fi
          echo "recorded $_f ($((_sz / 1024)) KiB${_dur:+, $_dur s of video})"
          _n=$((_n + 1))
        done < <(_rfiles "$_out")
        if [ "$_n" -eq 0 ]; then
          echo "ERROR: the recording stopped but left no non-empty file at $_out - nothing was recorded. Recorder log:" >&2
          tail -5 "$_rf.log" >&2; exit 1
        fi
        ;;
      *) echo "usage: record start OUT.mov   |   record stop" >&2; exit 2 ;;
    esac
    ;;

  # A phone lying still, on a simulator. With one point set again every second, the app's
  # run tracker got ONE fix in 15 s, and `start` with identical waypoints gave none
  # (2026-11-21); that silence read as "standing still adds nothing to the route". The drop
  # is above locationd: it logged a fix for every identical set and handed it to its client
  # (2026-12-04, 15 s: 25 simulated, 24 to the client) - so something in the app's location
  # stack (a distance filter, not established which) discards a fix that did not move. A
  # still phone outdoors still jitters by GPS noise; this imitates that by alternating the
  # position JITTER metres north and back once a second (1.1 m by default; that recipe gave
  # 59 tracker fixes in 60 s, and the route grew by the jitter). A control with truly zero
  # movement is a device check. Runs in the background until `location stop`, which also
  # clears the simulated location.
  location)
    if [ "$(kind)" != sim ]; then echo "ERROR: location is simulator-only - a phone uses its real position." >&2; exit 2; fi
    _dev="$(udid)"; mkdir -p "$SIMUI_CACHE_DIR"; _pidf="$SIMUI_CACHE_DIR/location-$_dev.pid"
    _alive() { [ -f "$_pidf" ] && kill -0 "$(cat "$_pidf")" 2>/dev/null; }
    case "${1:-}" in
      still)
        _lat="${2:-}"; _lon="${3:-}"; _jit=1.1
        if [ "${4:-}" = --jitter ]; then _jit="${5:-}"; fi
        if [[ ! "$_lat" =~ ^-?[0-9]+([.][0-9]+)?$ || ! "$_lon" =~ ^-?[0-9]+([.][0-9]+)?$ ]]; then
          echo "usage: location still LAT LON [--jitter METRES]   |   location stop" >&2; exit 2; fi
        need_num "--jitter" "$_jit"
        if _alive; then echo "ERROR: a location hold already runs for $_dev (pid $(cat "$_pidf")) - location stop first." >&2; exit 1; fi
        _lat2="$(python3 -c "print('%.7f' % ($_lat + $_jit / 111320.0))")"
        # The first set must work, or the background loop would fail where nobody reads it.
        xcrun simctl location "$_dev" set "$_lat,$_lon" || { echo "ERROR: simctl location set failed on $_dev" >&2; exit 1; }
        nohup bash -c 'while :; do xcrun simctl location "$0" set "$1" >/dev/null 2>&1 || exit 1; sleep 1
                         xcrun simctl location "$0" set "$2" >/dev/null 2>&1 || exit 1; sleep 1; done' \
          "$_dev" "$_lat2,$_lon" "$_lat,$_lon" >/dev/null 2>&1 &
        echo $! > "$_pidf"
        echo "holding $_dev still at $_lat,$_lon: alternating ${_jit} m north and back, one fix a second (pid $!)."
        echo "  Every fix moves ${_jit} m, so a route or distance grows by that much a second - zero movement is a device check."
        echo "  stop: sim-ui.sh location stop"
        ;;
      stop)
        if _alive; then kill "$(cat "$_pidf")" 2>/dev/null || true; echo "stopped the location hold (pid $(cat "$_pidf"))"
        else echo "no location hold was running for $_dev"; fi
        rm -f "$_pidf"
        xcrun simctl location "$_dev" clear || { echo "ERROR: simctl location clear failed on $_dev" >&2; exit 1; }
        echo "cleared the simulated location"
        ;;
      *) echo "usage: location still LAT LON [--jitter METRES]   |   location stop" >&2; exit 2 ;;
    esac
    ;;

  # A named pause, so a route reads as a route. Prefer `waitid` / `waitfor` - they cost
  # what the app needs rather than a constant somebody guessed. Fixed pauses were at least
  # 41 of ~200 minutes of simulator time in 11 sessions (2026-11-05..13) although the rule
  # against them was written down, so a long one now says so where it is read: in the output.
  # A pause that IS the test (stay locked for 15 s) is still a `wait N`; the note is one line.
  wait)
    need_num "SECONDS" "${1:-1}"
    if awk -v s="${1:-1}" 'BEGIN { exit !(s > 2) }'; then
      echo "NOTE: fixed pause ${1}s - if you are waiting for the app, \`waitid ID\` returns the moment it is there and fails loudly when it is not." >&2
    fi
    sleep "${1:-1}"
    ;;

  # Poll the element tree until something matches, instead of sleeping a fixed number
  # of seconds and hoping. Prints the matching elements; exit 1 on timeout.
  #   sim-ui.sh waitfor 'Sara Jogurt' --timeout 15
  waitfor)
    ensure_wda
    _pat="${1:-}"
    if [ -z "$_pat" ]; then echo "usage: waitfor REGEX [--timeout S] [--all]" >&2; exit 2; fi
    shift
    _wf_args=()
    while [ "$#" -gt 0 ]; do
      case "$1" in
        --timeout) need_num "--timeout" "${2:-}"; _wf_args+=(--timeout "$2"); shift 2 ;;
        --all)     _wf_args+=(--all); shift ;;
        *) echo "unknown flag for waitfor: $1" >&2; exit 2 ;;
      esac
    done
    run_child python3 "$HERE/wda_tree.py" --port "$WDA_PORT" --match "$_pat" "${_wf_args[@]+"${_wf_args[@]}"}"
    ;;

  *)
    grep '^#   sim-ui.sh' "$0" | sed 's/^# *//'
    exit 1
    ;;
esac
}

dispatch "$@"
_DONE=1
