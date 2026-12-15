#!/usr/bin/env bash
# rig-check.sh - prove the simulator is running YOUR code before you trust any reading.
#
# The failure it exists for: the app on the simulator quietly runs *different code or
# state* than the tree under test (a Release build with an embedded main.jsbundle, a
# Metro serving another worktree, a stale binary, a persisted store). Every one of those
# produces a normal-looking, entirely false result - most often SILENCE from
# instrumentation, which reads as "the feature never runs".
#
# So this does not check causes, it checks the EFFECT: it injects a unique marker as the
# first line of the entry file, makes the app pick up JS again, and reads the marker back
# out of the simulator's log. Marker seen = your tree reaches the app. No marker = the rig
# is dead and NO observation from this session is valid, including "the screen looks right".
#
# Usage:
#   rig-check.sh [options]
#     --repo PATH        tree that must reach the app (default: git root of cwd)
#     --bundle-id ID     app under test (default: parsed from <repo>/.simulator-verify/config.md)
#     --entry FILE       entry file to mark, relative to repo (default: the config's
#                        `entry` line, else index.js, else the file package.json `main`
#                        names - an Expo app's index.ts. An Expo Router app has no entry
#                        file; the error says to mark its root layout)
#     --udid UDID        simulator (default: $SIM_UDID; else the only booted one, or - with
#                        several booted - the one connected to this repo's Metro. Never a guess.)
#                        A PHYSICAL iPhone's udid (0000XXXX-<16 hex>, from `xcrun devicectl
#                        list devices`) switches the whole check to the phone - see below.
#     --host ADDR        physical iPhone only: the Mac's address on the USB link that the
#                        phone must fetch JS from (default: the address the phone already
#                        talks to Metro on, else the only 169.254.* interface)
#     --port N           Metro port (default: the Metro whose cwd is <repo>, else 8081)
#     --reload           trigger with `curl /reload` instead of terminate+launch (faster,
#                        keeps navigation state, but only works if --port is right)
#     --launch-arg ARG   extra argument passed to `simctl launch` (repeatable). Anything a
#                        launch of the app under test normally needs - the app never sees it
#                        otherwise, because this script starts the app itself.
#     --no-jslocation    do not add -RCT_jsLocation automatically (see below)
#     --timeout N        seconds to wait for the marker (default 30)
#     --settle N         after the marker: seconds the app, launched clean once more, must
#                        stay alive before RIG OK (default 10; 0 = skip). 2026-11-20: twice
#                        RIG OK, and the app was dead 4-15 s after the launch.
#     --allow-sound      skip the sound gate (same as SV_ALLOW_SOUND=1) - only when the user
#                        said so in this session or the ticket under test is about sound
#
# Sound gate: on a simulator nothing is launched until its volume reads back 0 from inside
# the simulator (lib/sound-gate.sh: it waits out the boot-time volume reset, sets 0 and
# re-reads); a simulator that cannot be made silent is RIG DEAD (sound). A physical iPhone's
# volume belongs to the person holding it and is not read.
#
# On the relaunch trigger this script starts the app with
# `-RCT_jsLocation localhost:<port>`, so the app comes back on the Metro that serves --repo
# rather than on the port baked into the binary at build time. That redirect lives for one
# launch only (it is an NSUserDefaults argument-domain value, never persisted), which is why
# a plain `simctl launch` afterwards drops it and sends the app back to its baked port.
# Suppress with --no-jslocation.
#
# On a PHYSICAL iPhone the same check runs with the phone's plumbing: the app is found and
# launched through `xcrun devicectl` (`-- -RCT_jsLocation <mac-usb-address>:<port>`, the `--`
# being what keeps devicectl from eating the flag), and the marker is read back through
# Metro's CDP inspector (read-rn-logs-cdp.py) because a phone has no simulator log. Two things
# a phone cannot answer: whether the binary carries an embedded main.jsbundle, and when it
# was built - both are said so in the notes instead of guessed. A device build whose `ip.txt`
# lists MORE than one Metro candidate ignores the launch flag (AppDelegate probes the
# candidates first); with one line or none, the flag wins.
#
# Exit: 0 = RIG OK, 1 = RIG DEAD (a Mac without full Xcode included), 2 = the check
# could not start: a bad flag, a setup gap it names (no config, no bundle id, no entry
# file), or several simulators booted and none tied to this repo - a question, not a
# dead rig.
# The marker is always removed again, including on Ctrl-C or an error mid-run.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
READ_LOGS="$SCRIPT_DIR/read-rn-logs.sh"
READ_CDP="$SCRIPT_DIR/read-rn-logs-cdp.py"
. "$SCRIPT_DIR/../lib/rig-config.sh"
. "$SCRIPT_DIR/../lib/native.sh"
. "$SCRIPT_DIR/../lib/sound-gate.sh"
. "$SCRIPT_DIR/../lib/metro-load.sh"
# A native app (config: `app type: native`) has no Metro and no entry file: the native check
# proves it by content instead, with the same verdicts and exit codes (lib/native.sh).
nv_dispatch ios "$SCRIPT_DIR/native-rig-check.sh" "$@"

REPO=""; BUNDLE_ID=""; ENTRY=""; UDID="${SIM_UDID:-}"; PORT=""; PORT_EXPLICIT=""; HOST=""
KIND="sim"
TRIGGER="relaunch"; TIMEOUT=30; AUTO_JSLOCATION=1; SETTLE=10
LAUNCH_ARGS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo)          REPO="$2"; shift 2 ;;
    --bundle-id)     BUNDLE_ID="$2"; shift 2 ;;
    --entry)         ENTRY="$2"; shift 2 ;;
    --udid)          UDID="$2"; shift 2 ;;
    --host)          HOST="$2"; shift 2 ;;
    --port)          PORT="$2"; PORT_EXPLICIT=1; shift 2 ;;
    --reload)        TRIGGER="reload"; shift ;;
    --launch-arg)    LAUNCH_ARGS+=("$2"); shift 2 ;;
    --no-jslocation) AUTO_JSLOCATION=""; shift ;;
    --timeout)       TIMEOUT="$2"; shift 2 ;;
    --settle)        SETTLE="$2"; shift 2 ;;
    --allow-sound)   export SV_ALLOW_SOUND=1; shift ;;
    -h|--help)       sed -n '2,54p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
[[ "$SETTLE" =~ ^[0-9]+$ ]] || { echo "--settle must be whole seconds, got '$SETTLE'" >&2; exit 2; }

# --- findings collected along the way, printed in the verdict block -------------------
NOTES=()
note() { NOTES+=("$1"); }

# UDIDs of simulator apps holding a connection to a given Metro port. A simulator app runs
# as a host process whose executable path contains its device UDID, so this ties sim to
# packager without touching either of them - and without believing "the booted one".
sims_on_port() {
  local pid comm
  for pid in $(lsof -nP -iTCP:"$1" -sTCP:ESTABLISHED -t 2>/dev/null | sort -u); do
    comm="$(ps -o comm= -p "$pid" 2>/dev/null)"
    case "$comm" in */CoreSimulator/Devices/*) ;; *) continue ;; esac
    printf '%s\n' "$comm" | grep -oE 'Devices/[0-9A-Fa-f-]{36}' | cut -c9-
  done | sort -u
}

# A simulator udid is 8-4-4-4-12 hex; a physical iPhone's is 0000XXXX-<16 hex> (or 40 bare
# hex digits on older hardware). The shape decides the plumbing, so a phone never needs a flag.
udid_kind() {
  if [[ "$1" =~ ^0000[0-9A-Fa-f]{4}-[0-9A-Fa-f]{16}$ || "$1" =~ ^[0-9a-f]{40}$ ]]; then echo device; else echo sim; fi
}

connected_devices() {
  xcrun devicectl list devices 2>/dev/null \
    | awk '$0 ~ /physical/ && $0 ~ /connected/' \
    | grep -oE '0000[0-9A-Fa-f]{4}-[0-9A-Fa-f]{16}|\b[0-9a-f]{40}\b'
}

# Pid of the app's main process on the phone (devicectl names processes by bundle PATH).
device_app_pid() {
  local apps procs
  apps="$(mktemp -t rigcheck-apps)"; procs="$(mktemp -t rigcheck-procs)"
  xcrun devicectl device info apps --device "$UDID" --bundle-id "$BUNDLE_ID" --json-output "$apps" >/dev/null 2>&1
  xcrun devicectl device info processes --device "$UDID" --json-output "$procs" >/dev/null 2>&1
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

# The Mac's address on the USB link to the phone: what the phone already talks to Metro
# on if it is connected, else the only link-local (169.254.*) interface address.
mac_usb_host() {
  local a n
  a="$(lsof -nP -iTCP:"$PORT" -sTCP:ESTABLISHED 2>/dev/null | awk '{print $9}' | grep -oE '^169\.254\.[0-9.]+' | sort -u | head -1)"
  [[ -n "$a" ]] && { echo "$a"; return; }
  a="$(ifconfig 2>/dev/null | awk '/inet 169\.254\./ {print $2}' | sort -u)"
  n="$(printf '%s\n' "$a" | grep -c . || true)"
  [[ "$n" -eq 1 ]] && echo "$a"
}

verdict() { # verdict OK|DEAD "reason"
  echo
  echo "----------------------------------------------------------------"
  if [[ "$1" == "OK" ]]; then
    echo "RIG OK - the app is running code from $REPO"
    # JS is live from Metro, the native layer is frozen at build time. Say when
    # that was on EVERY green verdict, not only on a detected skew: a native fix
    # merged after this date (2026-08-29: custom-scheme deep links, merged
    # 2026-08-28 into a binary built 2026-08-27) is simply absent, silently.
    if [[ "$KIND" == device ]]; then
      echo "  on a phone the build date of the installed binary is not readable from the Mac - native"
      echo "  changes merged after it was built are NOT in this app; reinstall after a native change"
    elif [[ -n "${APP:-}" ]]; then
      local built; built="$(app_built_epoch "$APP")"
      [[ -n "$built" ]] && echo "  native binary built $(fmt_epoch "$built") - native changes merged after that are NOT in this app"
    fi
  else
    echo "RIG DEAD: $2"
    echo "  => no observation from this session is valid, including screenshots."
  fi
  echo "----------------------------------------------------------------"
  printf '  %s\n' "${NOTES[@]}"
  [[ "$1" == "OK" ]] && exit 0
  exit 1
}

# --- repo ----------------------------------------------------------------------------
if [[ -z "$REPO" ]]; then
  REPO="$(git rev-parse --show-toplevel 2>/dev/null)"
  [[ -z "$REPO" ]] && { echo "not in a git repo and no --repo given" >&2; exit 2; }
fi
REPO="$(cd "$REPO" && pwd -P)"   # physical path - lsof reports cwd resolved, they must compare equal

# --- config --------------------------------------------------------------------------
# `.simulator-verify/` is per-project config, and it is normally gitignored - so a fresh
# `git worktree` of the same repo does not have it and never will. Falling back to the main
# worktree's copy is not a guess: --repo already says the two are checkouts of ONE repo, and
# the bundle id is a property of the project, not of the branch. Without this, every
# throwaway worktree forces a --bundle-id nobody remembers.
CONFIG="$REPO/.simulator-verify/config.md"
CONFIG_SOURCE="$CONFIG"
CONFIG_NOTE=""
if [[ ! -f "$CONFIG" ]]; then
  COMMON_DIR="$(git -C "$REPO" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"
  if [[ -n "$COMMON_DIR" ]]; then
    MAIN_WORKTREE="$(dirname "$COMMON_DIR")"
    if [[ "$MAIN_WORKTREE" != "$REPO" && -f "$MAIN_WORKTREE/.simulator-verify/config.md" ]]; then
      CONFIG_SOURCE="$MAIN_WORKTREE/.simulator-verify/config.md"
      CONFIG_NOTE="config:  $REPO has no .simulator-verify/ - read from main worktree $MAIN_WORKTREE"
    fi
  fi
fi

# --- entry file ------------------------------------------------------------------------
# index.js first: an RN CLI app's bundle starts there whatever package.json says. An Expo
# app starts from package.json `main` (index.ts in the TypeScript template).
if [[ -z "$ENTRY" ]]; then
  ENTRY="$(rc_config_entry "$CONFIG_SOURCE")"
  if [[ -z "$ENTRY" ]]; then
    ENTRY="index.js"
    if [[ ! -f "$REPO/$ENTRY" ]]; then
      _main="$(rc_package_main "$REPO")"
      [[ -n "$_main" && -f "$REPO/$_main" ]] && ENTRY="$_main"
    fi
  fi
fi
ENTRY_PATH="$REPO/$ENTRY"
[[ -f "$ENTRY_PATH" ]] || { rc_entry_problem "$REPO" "$ENTRY" --entry >&2; exit 2; }

note "repo:    $REPO"
note "branch:  $(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null) @ $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null)"
note "entry:   $ENTRY"

# --- bundle id -----------------------------------------------------------------------
[[ -n "$CONFIG_NOTE" ]] && note "$CONFIG_NOTE"
if [[ -z "$BUNDLE_ID" && -f "$CONFIG_SOURCE" ]]; then
  BUNDLE_ID="$(grep -m1 -i 'bundle id' "$CONFIG_SOURCE" | grep -oE '`[A-Za-z0-9._-]+`' | head -1 | tr -d '`')"
fi
[[ -z "$BUNDLE_ID" ]] && { rc_config_problem "$CONFIG_SOURCE" "bundle id" --bundle-id >&2; exit 2; }
note "bundle:  $BUNDLE_ID"

# --- Metro listeners -------------------------------------------------------------------
# Who listens where, and on which tree. A Metro serving a different worktree silently
# feeds the app someone else's code, which is exactly the failure this script catches.
# This runs BEFORE the simulator is resolved on purpose: when several sims are booted, the
# Metro serving this repo is the only thing that says which of them is ours.
METRO_FOR_REPO=""
WEDGED_METRO=""   # node from this repo that listens but does not answer as a packager
SIM_PAIRS=""   # lines "<port> <udid>": simulator apps connected to that Metro
while read -r cmd pid port; do
  [[ -z "$pid" ]] && continue
  cwd="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | grep '^n' | cut -c2-)"
  if [[ "$cwd" == "$REPO" ]]; then
    # Matching cwd is not enough: any process started from this directory lands in the port
    # range (a debug collector on :8099 was once taken for Metro, and the app was then
    # pointed at a port that serves no JS at all). Ask the port whether it is a packager.
    if [[ "$(curl -s -m 2 "http://localhost:$port/status" 2>/dev/null)" == *packager-status:running* ]]; then
      METRO_FOR_REPO="$port"
      note "listen:  :$port $cmd pid $pid  <- serves this repo"
    elif [[ "$cmd" == node ]] && ml_slow_status localhost "$port" "$pid"; then
      # Slow is not wedged: an overloaded Metro still serves this tree (lib/metro-load.sh).
      METRO_FOR_REPO="$port"
      note "listen:  :$port $cmd pid $pid  <- serves this repo, SLOWLY"
      note "$ML_NOTE"
    elif [[ "$cmd" == node ]]; then
      # A node process serving this repo that will not say packager-status:running is a
      # Metro that WEDGED, not a stranger on the port - it keeps the socket open while the
      # app finds no packager and comes up on a redbox (2026-07-30).
      WEDGED_METRO="$port"
      note "listen:  :$port $cmd pid $pid  <- node serving this repo, but /status is silent: WEDGED Metro"
    else
      note "listen:  :$port $cmd pid $pid  (this repo's cwd, but not a packager - ignored)"
    fi
  else
    note "listen:  :$port $cmd pid $pid cwd ${cwd:-?}  (not this repo)"
  fi
  # Metro is node; asking the other listeners in the range (WDA and friends) which sims
  # are connected to them says nothing about which tree the app is running.
  if [[ "$cmd" == node ]]; then
    for u in $(sims_on_port "$port"); do
      SIM_PAIRS="$SIM_PAIRS$port $u"$'\n'
      note "         :$port <- sim $u"
    done
  fi
done < <(lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null \
          | awk 'NR>1 {n=split($9,a,":"); p=a[n]+0; if (p>=8080 && p<=8110) print $1, $2, p}' \
          | sort -u -k3,3n)

# --- simulator -----------------------------------------------------------------------
# simctl ships with the Xcode app only. With just the command line tools selected it does
# not run at all, and an empty device list would read as "no booted simulator" while one
# is up on the screen - so a failing simctl is named for what it is.
if ! SIMCTL_BOOTED="$(xcrun simctl list devices booted 2>/dev/null)"; then
  note "simctl:  $(xcrun simctl list devices booted 2>&1 >/dev/null | head -1)"
  DEVDIR="$(xcode-select -p 2>/dev/null)"
  if [[ "$DEVDIR" == *CommandLineTools* ]]; then
    verdict DEAD "xcrun simctl does not run: the developer directory is the command line tools ($DEVDIR), and simulators need the full Xcode app. Install Xcode, then: sudo xcode-select -s /Applications/Xcode.app/Contents/Developer"
  fi
  verdict DEAD "xcrun simctl list failed (see the simctl note) - nothing about the simulator can be checked until it runs"
fi
BOOTED=(); BOOTED_NAMES=()
while IFS= read -r line; do
  u="$(printf '%s' "$line" | grep -oE '[0-9A-Fa-f-]{36}' | head -1)"
  [[ -z "$u" ]] && continue
  BOOTED+=("$u")
  BOOTED_NAMES+=("$(printf '%s' "$line" | sed -E 's/^[[:space:]]*(.*) \([0-9A-Fa-f-]{36}\).*$/\1/')")
done < <(printf '%s\n' "$SIMCTL_BOOTED")

if [[ -z "$UDID" ]]; then
  if (( ${#BOOTED[@]} == 0 )); then
    # No simulator: a single plugged-in iPhone is the only thing this can mean. A phone
    # is never chosen over a booted simulator implicitly.
    PHONES="$(connected_devices)"
    if [[ "$(printf '%s\n' "$PHONES" | grep -c . || true)" -eq 1 ]]; then
      UDID="$PHONES"
      note "sim:     none booted - targeting the plugged-in iPhone $UDID"
    else
      note "sim:     NONE BOOTED"
      verdict DEAD "no booted simulator (and not exactly one iPhone plugged in - pass --udid for a phone)"
    fi
  elif (( ${#BOOTED[@]} == 1 )); then
    UDID="${BOOTED[0]}"
  else
    # Several booted. Taking the first is how this script once printed RIG DEAD for a
    # perfectly live rig it had never been pointed at (2026-08-03). Derive it instead:
    # ours is the sim connected to the Metro that serves this repo. If that does not
    # single one out, refuse - a wrong sim produces a confident, false verdict.
    if [[ -n "$METRO_FOR_REPO" ]]; then
      matched="$(printf '%s' "$SIM_PAIRS" | awk -v p="$METRO_FOR_REPO" '$1==p {print $2}' | sort -u)"
      if [[ "$(printf '%s\n' "$matched" | grep -c .)" -eq 1 ]]; then
        UDID="$matched"
        note "sim:     resolved via Metro :$METRO_FOR_REPO (not 'the booted one' - ${#BOOTED[@]} are booted)"
      fi
    fi
    if [[ -z "$UDID" ]]; then
      echo >&2
      echo "CANNOT TELL WHICH SIMULATOR IS YOURS - ${#BOOTED[@]} booted, none tied to this repo's Metro." >&2
      echo "This is NOT a dead rig; it is a question. Re-run with --udid (or export SIM_UDID). Booted:" >&2
      for i in "${!BOOTED[@]}"; do
        p="$(printf '%s' "$SIM_PAIRS" | awk -v u="${BOOTED[$i]}" '$2==u {printf ":%s ", $1}')"
        echo "  ${BOOTED[$i]}  ${BOOTED_NAMES[$i]}  metro ${p:-none}" >&2
      done
      printf '  %s\n' "${NOTES[@]+"${NOTES[@]}"}" >&2
      exit 2
    fi
  fi
fi
KIND="$(udid_kind "$UDID")"
if [[ "$KIND" == device ]]; then
  note "target:  physical iPhone $UDID (lifecycle via devicectl, marker via Metro's CDP inspector)"
  # A WDA run on the phone keeps a test log nothing rotates (wda-device.sh, "Test logs").
  _wl="$("$SCRIPT_DIR/wda-device.sh" "$UDID" --log-check 2>/dev/null)"
  [[ -n "$_wl" ]] && note "${_wl/#WARN: /WARN:    }"
  if ! connected_devices | grep -x "$UDID" >/dev/null; then
    verdict DEAD "iPhone $UDID is not plugged in (xcrun devicectl list devices)"
  fi
else
  note "sim:     $UDID"
fi

EMBEDDED=""
APP=""
if [[ "$KIND" == device ]]; then
  APPS_JSON="$(mktemp -t rigcheck-apps)"
  xcrun devicectl device info apps --device "$UDID" --bundle-id "$BUNDLE_ID" --json-output "$APPS_JSON" >/dev/null 2>&1
  APP="$(python3 -c 'import json,sys,urllib.parse
try:
    a=json.load(open(sys.argv[1]))["result"]["apps"][0]; print(urllib.parse.unquote(a["url"]).replace("file://",""))
except Exception: pass' "$APPS_JSON")"
  rm -f "$APPS_JSON"
  [[ -n "$APP" ]] || verdict DEAD "$BUNDLE_ID is not installed on iPhone $UDID"
  note "app:     $APP (on the phone)"
  # A RELEASE build on the phone has no Metro to carry a marker. release-build.sh records
  # the tree it built and the bundle container the phone gave that install; every install
  # gets a new container (measured 2026-12-04), so the same path = still that install.
  REL_REC="$(nv_record_path "$REPO" 2>/dev/null)-release-$UDID"
  if [[ -f "$REL_REC" && "$(nv_record_get "$REL_REC" app_id)" == "$BUNDLE_ID" ]]; then
    REL_AT="$(date -r "$(nv_record_get "$REL_REC" installed_at)" '+%Y-%m-%d %H:%M' 2>/dev/null)"
    if [[ "$(nv_record_get "$REL_REC" container)" == "$APP" ]]; then
      note "release: the Release build release-build.sh installed at $REL_AT (main.jsbundle $(nv_record_get "$REL_REC" jsbundle_sha | cut -c1-12), built at $(nv_record_get "$REL_REC" head))"
      FP_NOW="$(nv_fingerprint "$REPO")"
      if [[ "$FP_NOW" != "$(nv_record_get "$REL_REC" fingerprint)" ]]; then
        note "tree:    fingerprint now ${FP_NOW:0:12}, built from $(nv_record_get "$REL_REC" fingerprint | cut -c1-12)"
        verdict DEAD "the phone runs a Release build of this checkout as it was at $REL_AT - the tree has changed since, and its JS is frozen inside the app. Rebuild: release-build.sh --udid $UDID"
      fi
      xcrun devicectl device process launch --terminate-existing --device "$UDID" "$BUNDLE_ID" >/dev/null 2>&1 \
        || verdict DEAD "the Release build is the right one, but devicectl could not launch $BUNDLE_ID on $UDID"
      _s=0; _pid=""
      for _ in 1 2 3 4 5; do _pid="$(device_app_pid)"; [[ -n "$_pid" ]] && break; sleep 1; done
      while [[ -n "$_pid" ]] && (( _s < SETTLE )); do sleep 1; _s=$((_s + 1)); _pid="$(device_app_pid)"; done
      if [[ -z "$_pid" ]]; then
        note "settle:  the app process is gone ${_s}s after the launch"
        verdict DEAD "the Release build of this tree is installed, but the app DIED within ${SETTLE}s of its launch. Read the crash on the phone (Settings > Privacy & Security > Analytics Data)."
      fi
      note "settle:  the app stayed alive ${SETTLE}s after a clean launch"
      note "         JS is the main.jsbundle embedded at build time - no Metro, a JS edit needs a rebuild"
      echo
      echo "----------------------------------------------------------------"
      echo "RIG OK - the phone runs a Release build of $REPO as it is now"
      echo "  installed $REL_AT by release-build.sh; native and JS both frozen at that build"
      echo "----------------------------------------------------------------"
      printf '  %s\n' "${NOTES[@]}"
      exit 0
    fi
    note "release: a Release install recorded at $REL_AT is no longer on the phone (another install replaced it) - checking it as a Debug build"
  fi
  note "jsbundle: not checkable on a device - a Release build (embedded main.jsbundle) would show as 'never ran your code'"
  note "         (a Release build installed by release-build.sh is checked by its record instead)"
else
  APP="$(xcrun simctl get_app_container "$UDID" "$BUNDLE_ID" app 2>/dev/null)"
  if [[ -z "$APP" || ! -d "$APP" ]]; then
    verdict DEAD "$BUNDLE_ID is not installed on $UDID"
  fi
  note "app:     $APP"

  # Embedded bundle = a Release build that reads JS from inside the .app and ignores Metro
  # entirely. Not proof on its own (a Debug build still prefers Metro), so it is recorded
  # as a suspect and only named as the cause if the marker never arrives.
  if [[ -f "$APP/main.jsbundle" ]]; then
    EMBEDDED=1
    note "SUSPECT: $APP/main.jsbundle exists -> looks like a Release build (JS frozen at build time)"
  else
    note "jsbundle: absent (Debug build - pulls JS from Metro)"
  fi
fi

# --- Metro port ------------------------------------------------------------------------
# Firing a reload at a guessed port would poke a Metro that belongs to somebody else -
# another session, another worktree. Refuse instead of guessing.
if [[ -z "$PORT" ]]; then
  if [[ -z "$METRO_FOR_REPO" ]]; then
    if [[ -n "$WEDGED_METRO" ]]; then
      verdict DEAD "Metro on :$WEDGED_METRO is WEDGED - it still holds the port for $REPO but does not answer packager-status:running, so the app finds no packager. Restart that Metro; do not go looking for a broken build."
    fi
    verdict DEAD "no Metro is serving $REPO. Start one (or pass --port if you know the app talks to another tree's Metro on purpose)."
  fi
  PORT="$METRO_FOR_REPO"
elif [[ -n "$PORT_EXPLICIT" && -z "$METRO_FOR_REPO" ]]; then
  note "WARN:    no Metro serves this repo; using :$PORT as told - it may belong to another session"
fi

# --- sound gate ----------------------------------------------------------------------
# Before the first launch, never after: on 2026-12-09 a set right after the boot printed
# "Volume: 0", was lost to the simulator's boot-time reset, and a workout voice played.
if [[ "$KIND" == device ]]; then
  note "sound:   physical iPhone - its volume is the holder's, not read by this check"
elif sg_ios_sim "$UDID"; then
  note "$SG_LINE"
else
  verdict DEAD "sound: $SG_REASON. (--allow-sound only when the user said so or the ticket is about sound)"
fi

# --- marker --------------------------------------------------------------------------
MARKER="RIGCHECK_$(date +%s)_$$"
BACKUP="$(mktemp -t rigcheck)"
# Timestamp reference for "did a crash report appear during THIS run": created here, a
# moment before the app is launched, so the comparison needs no clock arithmetic.
CRASH_REF="$(mktemp -t rigcheck-crashref)"
cp "$ENTRY_PATH" "$BACKUP"

restore() {
  if [[ -f "$BACKUP" ]]; then
    cp "$BACKUP" "$ENTRY_PATH" && rm -f "$BACKUP"
    if grep -q 'RIGCHECK_' "$ENTRY_PATH" 2>/dev/null; then
      echo "!! FAILED TO RESTORE $ENTRY_PATH - remove the RIGCHECK_ line by hand" >&2
    fi
  fi
}
trap 'restore; stop_device_tap' EXIT INT TERM

# a previous run killed mid-flight would have left its own line behind
if grep -q 'RIGCHECK_' "$BACKUP"; then
  note "WARN:    stale RIGCHECK_ line in $ENTRY - stripping it"
  grep -v 'RIGCHECK_' "$BACKUP" > "$BACKUP.clean" && mv "$BACKUP.clean" "$BACKUP"
fi

{ echo "console.log('$MARKER');"; cat "$BACKUP"; } > "$ENTRY_PATH"

# --- is the app even running? --------------------------------------------------------
# "No marker" has two very different causes: the app ran and did not execute your code, or
# the app is not there at all because it died. Without telling them apart, an app that
# aborts at launch (a JS/native version skew after an RN bump is the usual reason - pure
# JS/TS changes cannot abort natively) reads as a mysteriously dead rig; on 2026-07-21 that
# cost a session to "the PR's code crashes the app".
APP_PID=""

app_alive() {
  if [[ "$KIND" == device ]]; then
    [[ -n "$(device_app_pid)" ]]
    return
  fi
  if [[ -n "$APP_PID" ]]; then
    kill -0 "$APP_PID" 2>/dev/null
    return
  fi
  # No PID (the reload trigger never launches anything): ask the simulator's launchd.
  # The trailing bracket keeps com.example.app from matching com.example.app.dev.
  xcrun simctl spawn "$UDID" launchctl list 2>/dev/null \
    | grep -qF "UIKitApplication:$BUNDLE_ID["
}

# Path of the newest crash report for THIS bundle newer than the reference file $1, if any.
# `-newer <file>` is POSIX; `-newermt @<epoch>` is a GNU extension that the /usr/bin/find
# every Mac ships rejects outright ("Can't parse date/time: @1786741447").
crash_report_since() {
  local dir="$HOME/Library/Logs/DiagnosticReports" f header
  [[ -d "$dir" && -f "$1" ]] || return 0
  while IFS= read -r f; do
    # Read the header line directly instead of `head -1 | grep`: grep -q exits on the
    # first match, head takes SIGPIPE, and with `set -o pipefail` the pipeline then
    # reports failure - so the pipe version rejects exactly the files that DO match.
    IFS= read -r header < "$f" 2>/dev/null || continue
    case "$header" in
      *"\"bundleID\":\"$BUNDLE_ID\""*) echo "$f"; return 0 ;;
    esac
  done < <(find "$dir" -maxdepth 1 -name '*.ips' -newer "$1" 2>/dev/null | sort -r)
}

# "<indicator> (<signal>)" from a crash report, e.g. "Abort trap: 6 (SIGABRT)".
crash_reason() {
  tail -n +2 "$1" 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(1)
ind = (d.get("termination") or {}).get("indicator") or ""
sig = (d.get("exception") or {}).get("signal") or ""
print(f"{ind} ({sig})".strip() if ind or sig else "", end="")
' 2>/dev/null
}

# --- did the JS throw while loading? -------------------------------------------------
# An app that is alive, talks to the right Metro and still never logs the marker may have
# thrown while EVALUATING the bundle: imports are hoisted above the marker line, so a module
# that cannot load takes the marker down with it. The usual reason is a native module the
# JS requires that the installed binary does not carry (JS/native skew after a native
# dependency landed in the tree). The redbox text lands in the same log subsystem as
# console.log, so it is readable right here - 2026-08-20 is what it costs not to: "neither the build nor Metro explains why", read as "not installed", read as
# a 40-minute rebuild, when a newer build already sat in DerivedData.
js_startup_error() {
  local lines pick
  if [[ "$KIND" == device ]]; then
    lines="$(grep -E 'Invariant Violation|Unhandled JS Exception|\[runtime not ready\]|could not be found' "$TAP_FILE" 2>/dev/null)"
  else
    lines="$(SIMCTL_DEVICE="$UDID" "$READ_LOGS" --since "$TS" 2>/dev/null \
      | grep -E 'Invariant Violation|Unhandled JS Exception|\[runtime not ready\]')"
  fi
  [[ -n "$lines" ]] || return 0
  # Prefer the line that names the cause. Terminating the previous instance logs its own
  # "[runtime not ready]: ... stopSurface failed" noise BEFORE the new one throws, and
  # the invariant that took the bundle down comes before the "has not been registered"
  # it causes - so: first Invariant/Unhandled, else the first runtime-not-ready line.
  pick="$(printf '%s\n' "$lines" | grep -E 'Invariant Violation|Unhandled JS Exception' | head -1)"
  [[ -n "$pick" ]] || pick="$(printf '%s\n' "$lines" | head -1)"
  printf '%s\n' "$pick" | sed -E 's/.*\[com\.facebook\.react\.log:[^]]*\] //; s/^\[runtime not ready\]: //'
}

# The error Metro answers for this entry's bundle, or nothing when it builds (or when Metro
# does not answer at all - the verdicts above already cover a missing Metro). Metro answers a
# resolution error with 500 (404 when the entry itself is unknown) and a JSON body.
metro_bundle_error() {
  local out code
  out="$(mktemp -t rigcheck-bundle)"
  code="$(curl -s -m 120 -o "$out" -w '%{http_code}' \
    "http://localhost:$PORT/${ENTRY%.*}.bundle?platform=ios&dev=true&minify=false" 2>/dev/null)"
  if [[ "$code" == [45]* ]]; then
    python3 -c '
import json, re, sys
raw = open(sys.argv[1], encoding="utf-8", errors="replace").read()
try:
    v = json.loads(raw)
except Exception:
    sys.exit(0)        # not Metro speaking (a proxy, another server): say nothing
if "Error" not in str(v.get("type", "")):
    sys.exit(0)
msg = re.sub(r"\x1b\[[0-9;]*m", "", v.get("message") or "")
print(msg.strip())' "$out"
  fi
  rm -f "$out"
}

# stdin: Metro's resolution error. Prints the first file it says it could not find that IS on
# disk - only from the parts that name what is missing, never the importing file, which
# exists by definition (a plain missing import must stay "Metro cannot build the bundle").
#   "... main module field that could not be resolved (`/abs/node_modules/x/index.js`. ..."
#   "Unable to resolve module ./x from /abs/dir/file.js: None of these files exist: * x(.js|.ts|...)"
stale_resolution_target() {
  python3 -c '
import os, re, sys
msg = sys.stdin.read()
for m in re.finditer(r"could not be resolved \(`?(/[^`\s()]+)", msg):
    p = m.group(1).rstrip(".:,")
    if os.path.exists(p):
        print(p); sys.exit(0)
m = re.search(r"Unable to resolve module (\S+) from (/[^\s:]+)", msg)
if m and m.group(1).startswith("."):
    base = os.path.join(os.path.dirname(m.group(2)), m.group(1))
    tail = msg.split("None of these files exist", 1)[-1]
    exts = re.search(r"\(([^)]*)\)", tail)
    for e in [""] + (exts.group(1).split("|") if exts else []):
        if os.path.isfile(base + e):
            print(os.path.normpath(base + e)); sys.exit(0)
'
}

# mtime (epoch) of the app bundle's executable = when the installed binary was BUILT.
# `simctl install` copies the product with its timestamps, so this survives the install
# (checked: installed exec and DerivedData product carry the same second).
app_built_epoch() {
  local exe
  exe="$(/usr/libexec/PlistBuddy -c 'Print CFBundleExecutable' "$1/Info.plist" 2>/dev/null)"
  [[ -n "$exe" && -f "$1/$exe" ]] || return 0
  stat -f %m "$1/$exe" 2>/dev/null
}

fmt_epoch() { date -r "$1" '+%Y-%m-%d %H:%M' 2>/dev/null; }

# Simulator products in DerivedData with THIS bundle id, built after the installed binary,
# newest first - each line "<epoch> <path>". A build that already exists is a seconds-long
# `simctl install` (same bundle id = upgrade in place, the data container and the logged-in
# session survive), not a rebuild.
newer_products() {
  local installed="$1" app bid e
  for app in "$HOME"/Library/Developer/Xcode/DerivedData/*/Build/Products/*-iphonesimulator/*.app; do
    [[ -d "$app" ]] || continue
    bid="$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$app/Info.plist" 2>/dev/null)"
    [[ "$bid" == "$BUNDLE_ID" ]] || continue
    e="$(app_built_epoch "$app")"
    [[ -n "$e" && "$e" -gt "$installed" ]] || continue
    printf '%s %s\n' "$e" "$app"
  done | sort -rn
}

# --- trigger -------------------------------------------------------------------------
TS="$(date '+%Y-%m-%d %H:%M:%S')"
TAP_FILE="$(mktemp -t rigcheck-cdp)"
TAP_PID=""
# A phone has no simulator log: the marker comes back over Metro's CDP inspector. The tap
# is started AFTER the launch (before it, the page it attached to dies with the old
# process) and retried until the new runtime registers; Runtime.enable then replays the
# console history, so a marker logged before the tap attached is not lost. The phone
# registers on Metro as plain "iPhone", and ONLY that name may answer: every simulator on
# the same Metro picks the marked bundle up too, and with a substring match one of them
# ("iPhone 17 Pro") answered for a phone that was not on Metro at all (2026-11-25, the
# phone was waiting on its 'Local Network' prompt) - a RIG OK for an app that never ran.
start_device_tap() {
  (
    deadline=$(( SECONDS + TIMEOUT + 5 ))
    while (( SECONDS < deadline )); do
      python3 "$READ_CDP" --port "$PORT" --device iPhone --exact-device --app "$BUNDLE_ID" --seconds "$TIMEOUT" >> "$TAP_FILE" 2>/dev/null && break
      sleep 1
    done
  ) &
  TAP_PID=$!
}
stop_device_tap() { [[ -n "$TAP_PID" ]] && { pkill -P "$TAP_PID" 2>/dev/null; kill "$TAP_PID" 2>/dev/null; wait "$TAP_PID" 2>/dev/null; }; TAP_PID=""; }

if [[ "$TRIGGER" == "reload" ]]; then
  curl -s -m 5 "localhost:$PORT/reload" >/dev/null 2>&1
  note "trigger: curl localhost:$PORT/reload"
  [[ "$KIND" == device ]] && start_device_tap
elif [[ "$KIND" == device ]]; then
  ARGS=("${LAUNCH_ARGS[@]+"${LAUNCH_ARGS[@]}"}")
  if [[ -n "$AUTO_JSLOCATION" ]] && ! printf '%s\n' "${ARGS[@]+"${ARGS[@]}"}" | grep -qx -- '-RCT_jsLocation'; then
    [[ -n "$HOST" ]] || HOST="$(mac_usb_host)"
    if [[ -z "$HOST" ]]; then
      note "host:    could not derive the Mac's address on the USB link (no phone connection to :$PORT, not exactly one 169.254.* interface)"
      verdict DEAD "the phone needs the Mac's address to fetch JS from and it could not be derived - pass --host <addr> (ifconfig, the interface that appears when the phone is plugged in)"
    fi
    ARGS+=(-RCT_jsLocation "$HOST:$PORT")
    note "host:    $HOST (the Mac on the USB link; the phone cannot reach 'localhost')"
  fi
  LAUNCH_OUT="$(xcrun devicectl device process launch --terminate-existing --device "$UDID" "$BUNDLE_ID" -- ${ARGS[@]+"${ARGS[@]}"} 2>&1)" || true
  case "$LAUNCH_OUT" in
    *"Launched application"*) ;;
    *) note "launch:  $(printf '%s' "$LAUNCH_OUT" | tail -1)" ;;
  esac
  note "trigger: devicectl launch --terminate-existing with ${ARGS[*]:-no arguments}"
  note "         those launch arguments live for THIS launch only - a plain launch drops them"
  start_device_tap
else
  ARGS=("${LAUNCH_ARGS[@]+"${LAUNCH_ARGS[@]}"}")
  # A launch of our own replaces whatever the app was started with, so an app that had been
  # pointed at another Metro by hand would silently fall back to its baked-in port here and
  # report a dead rig for a live one. Re-assert the redirect instead.
  if [[ -n "$AUTO_JSLOCATION" ]] && ! printf '%s\n' "${ARGS[@]+"${ARGS[@]}"}" | grep -qx -- '-RCT_jsLocation'; then
    ARGS+=(-RCT_jsLocation "localhost:$PORT")
  fi
  xcrun simctl terminate "$UDID" "$BUNDLE_ID" >/dev/null 2>&1
  # `simctl launch` answers "<bundle-id>: <pid>"; that pid is a real host process (the
  # simulator runs apps on the host), so `kill -0` is all it takes to ask if it is alive.
  LAUNCH_OUT="$(xcrun simctl launch "$UDID" "$BUNDLE_ID" ${ARGS[@]+"${ARGS[@]}"} 2>&1)" || true
  case "${LAUNCH_OUT##*: }" in
    ''|*[!0-9]*) : ;;
    *) APP_PID="${LAUNCH_OUT##*: }" ;;
  esac
  if (( ${#ARGS[@]} )); then
    note "trigger: terminate + launch (cold start) with ${ARGS[*]}"
    note "         those launch arguments live for THIS launch only - a plain simctl launch drops them"
  else
    note "trigger: terminate + launch (cold start)"
  fi
fi

# --- read the marker back ------------------------------------------------------------
FOUND=""
APP_DIED=""
WAITED=0
# Only a process seen alive can be seen to die - otherwise "not running" is the ordinary
# case of an app that was never started, which the verdicts below already cover.
ALIVE_AT_START=""
app_alive && ALIVE_AT_START=1
while (( WAITED < TIMEOUT )); do
  sleep 2; WAITED=$((WAITED + 2))
  if [[ "$KIND" == device ]]; then
    grep -q "$MARKER" "$TAP_FILE" 2>/dev/null && { FOUND=1; break; }
  elif SIMCTL_DEVICE="$UDID" "$READ_LOGS" --since "$TS" --grep "$MARKER" 2>/dev/null | grep -q "$MARKER"; then
    FOUND=1; break
  fi
  if [[ -n "$ALIVE_AT_START" ]] && ! app_alive; then
    APP_DIED=1; break
  fi
done

restore
trap - EXIT INT TERM
stop_device_tap
# Who is on this Metro, read now - the clean relaunch below takes the app off the list for a
# moment. Metro's own inspector list is what a /reload is broadcast to, so it names every app
# a reload, a branch switch or an npm ci in this tree reaches, not only the one under test
# (2026-11-21: six reloads also changed another session's simulator, unnoticed for a shift).
METRO_TARGETS="$(curl -s -m 3 "http://localhost:$PORT/json/list" 2>/dev/null)"
if [[ "$KIND" == device ]]; then
  OWN_NAME="iPhone"   # what a phone registers as on Metro
else
  OWN_NAME="$(xcrun simctl list devices 2>/dev/null | grep -F "($UDID)" | head -1 | sed -E 's/^ *//; s/ \([0-9A-Fa-f-]{36}\).*//')"
fi
# metro_clients other|own|all - "<deviceName> (<appId>), ..." for the clients that are not the app
# under test, that are it, or all of them
metro_clients() {
  printf '%s' "$METRO_TARGETS" | python3 -c '
import json, sys
mode, own, app = sys.argv[1:4]
try:
    targets = json.load(sys.stdin)
except Exception:
    sys.exit(0)
seen, out = [], []
for t in targets if isinstance(targets, list) else []:
    if t.get("type") != "node":
        continue
    key = (t.get("deviceName") or "?", t.get("appId") or "?")
    if key in seen:
        continue
    seen.append(key)
    if mode == "all" or (key == (own, app)) == (mode == "own"):
        out.append(f"{key[0]} ({key[1]})")
print(", ".join(out))
' "$1" "$OWN_NAME" "$BUNDLE_ID" 2>/dev/null
}
if [[ -n "$OWN_NAME" ]]; then
  OTHERS="$(metro_clients other)"
  if [[ -n "$OTHERS" ]]; then
    note "WARN:    shared Metro :$PORT - also attached: $OTHERS"
    note "         a reload, a branch switch or an npm ci in this tree reaches them too"
  fi
fi
# The reference file outlives restore() - the crash lookup below still needs it - so it
# gets its own cleanup covering every exit path, verdicts included.
trap 'rm -f "$CRASH_REF" "$TAP_FILE"' EXIT INT TERM
# leave the app running marker-free code, best effort. On a phone a reload fired right
# after the marker RACES the app's own startup (the marker is logged by index.js before the
# surface is up) and lands the app on a redbox - "[runtime not ready]: AppRegistryBinding::
# startSurface failed. Global was not installed." (seen twice on 2026-09-25, iOS 27 / RN
# 0.86) - so after a relaunch trigger the app gets a second clean launch instead. The
# simulator too since 2026-12-04: twice the app died 4-15 s after a green verdict, in
# Scheduler::uiManagerDidFinishTransaction on Home, and that reload had landed 2-4 s into
# its start (2026-11-20; the reload as the cause is suspected, not proven).
if [[ "$KIND" == device && "$TRIGGER" == "relaunch" ]]; then
  xcrun devicectl device process launch --terminate-existing --device "$UDID" "$BUNDLE_ID" -- ${ARGS[@]+"${ARGS[@]}"} >/dev/null 2>&1
elif [[ "$TRIGGER" == "relaunch" ]]; then
  xcrun simctl terminate "$UDID" "$BUNDLE_ID" >/dev/null 2>&1
  LAUNCH_OUT="$(xcrun simctl launch "$UDID" "$BUNDLE_ID" ${ARGS[@]+"${ARGS[@]}"} 2>&1)" || true
  APP_PID=""
  case "${LAUNCH_OUT##*: }" in
    ''|*[!0-9]*) : ;;
    *) APP_PID="${LAUNCH_OUT##*: }" ;;
  esac
else
  curl -s -m 5 "localhost:$PORT/reload" >/dev/null 2>&1
fi

# crash_notes - after the app process is gone: the crash report it left, or why there is none.
crash_notes() {
  # ReportCrash writes the .ips a second or two AFTER the process is gone, so looking once
  # at the moment of death finds nothing and makes a real crash look like an outside kill.
  # A few seconds of slack on the cutoff: -newermt wants the file STRICTLY newer, and the
  # report lands in the same second the run started, so an exact cutoff misses it every time.
  local REPORT="" REASON
  if [[ "$KIND" == device ]]; then
    note "crash:   a phone's crash reports stay on the phone (Settings > Privacy & Security > Analytics Data),"
    note "         or land in Xcode > Window > Devices and Simulators > View Device Logs"
    return 0
  fi
  for _ in $(seq 1 8); do
    REPORT="$(crash_report_since "$CRASH_REF")"
    [[ -n "$REPORT" ]] && break
    sleep 1
  done
  if [[ -n "$REPORT" ]]; then
    REASON="$(crash_reason "$REPORT")"
    note "crash:   ${REASON:-crash report written, reason not parsed}"
    note "         $REPORT"
  else
    note "crash:   no crash report for $BUNDLE_ID since the launch - it may have been"
    note "         terminated from outside (another session, Simulator.app, simctl)."
  fi
}

if [[ -n "$FOUND" ]]; then
  note "marker:  $MARKER seen in the app log after ${WAITED}s"
  # A marker proves the tree reached the app, not that the app is up: twice the app was
  # dead 4-15 s after RIG OK (2026-11-20), and the next batch found SpringBoard in front.
  # So the clean launch above has to stay alive for --settle seconds first.
  if (( SETTLE > 0 )); then
    sleep 1
    if ! app_alive; then
      sleep 2   # a launch can take a moment to show up
    fi
    _s=0; _died=""
    while (( _s < SETTLE )); do
      app_alive || { _died=1; break; }
      sleep 1; _s=$((_s + 1))
    done
    if [[ -n "$_died" ]]; then
      note "settle:  the app process is gone ${_s}s after the clean launch that followed the marker"
      crash_notes
      verdict DEAD "your code reached the app, but the app DIED within ${SETTLE}s of the clean launch after the check - nothing can be driven on it. A crash at start is a finding: read the crash before anything else."
    fi
    note "settle:  the app stayed alive ${SETTLE}s after a clean launch"
  fi
  verdict OK ""
fi

if [[ -n "$APP_DIED" ]]; then
  note "marker:  $MARKER never appeared - the app process is gone (checked after ${WAITED}s)"
  crash_notes
  verdict DEAD "the app TERMINATED instead of running your code - this is not a rig problem to debug through the log. If it aborts natively, suspect a JS/native version skew first: pure JS/TS changes cannot abort natively, so reinstall node_modules and rebuild the app before blaming the branch."
fi

note "marker:  $MARKER NEVER appeared (waited ${TIMEOUT}s)"
if [[ -n "$EMBEDDED" ]]; then
  verdict DEAD "the app never ran your code - it has an embedded main.jsbundle (Release build). Rebuild with a Debug configuration."
elif [[ -n "$WEDGED_METRO" && -z "$METRO_FOR_REPO" ]]; then
  verdict DEAD "the app never ran your code - Metro on :$WEDGED_METRO is WEDGED (holds the port, does not answer packager-status:running). Restart that Metro."
elif [[ -z "$METRO_FOR_REPO" ]]; then
  verdict DEAD "the app never ran your code - no Metro is serving $REPO. Start one on the port the app expects (:$PORT)."
else
  # Metro's own answer for the bundle, asked only on this dead path (a full bundle build).
  # 2026-11-23: after an npm ci the app showed a redbox "... main module field could not be
  # resolved (.../node_modules/<pkg>/index.js)" while that file was on disk - watchman's
  # crawl predated the npm ci, so Metro's file map lacked it, and --reset-cache does not
  # reset watchman. A resolution error that names a file which DOES exist is that case.
  BUNDLE_ERR="$(metro_bundle_error)"
  if [[ -n "$BUNDLE_ERR" ]]; then
    note "metro:   the bundle does not build: $(printf '%s' "$BUNDLE_ERR" | head -1 | cut -c1-300)"
    ONDISK="$(printf '%s' "$BUNDLE_ERR" | stale_resolution_target)"
    if [[ -n "$ONDISK" ]]; then
      WROOT="$(watchman watch-project "$REPO" 2>/dev/null | python3 -c 'import sys,json; print(json.load(sys.stdin).get("watch",""))' 2>/dev/null)"
      note "         it cannot resolve $ONDISK, which IS on disk - Metro's file map is stale."
      verdict DEAD "Metro cannot see a file that is on disk ($ONDISK): watchman's view of the tree is stale (typically an npm ci or a branch switch under a long-lived watch). Run: watchman watch-del ${WROOT:-$REPO}, restart Metro, re-run. --reset-cache alone does not reset watchman."
    fi
    verdict DEAD "Metro cannot build the bundle for $ENTRY (see metro above) - fix that error; the app has nothing to run."
  fi
  JS_ERR="$(js_startup_error)"
  if [[ -n "$JS_ERR" ]]; then
    note "js-error: $JS_ERR"
    case "$JS_ERR" in
      *"could not be found"*|*TurboModule*)
        # A module the JS asks for is not in the native binary. Say how old the binary is
        # against this tree's native dependencies, and whether a usable build already exists.
        BUILT="$(app_built_epoch "$APP")"
        [[ -n "$BUILT" ]] && note "binary:  built $(fmt_epoch "$BUILT") ($APP)"
        DEP_COMMIT="$(git -C "$REPO" log -1 --format='%ct %h %cs' -- ios/Podfile.lock package.json 2>/dev/null)"
        if [[ -n "$DEP_COMMIT" ]]; then
          DEP_EPOCH="${DEP_COMMIT%% *}"
          note "native deps of this tree last changed: ${DEP_COMMIT#* } (ios/Podfile.lock, package.json)"
          if [[ -n "$BUILT" && "$DEP_EPOCH" -gt "$BUILT" ]]; then
            note "         => the installed binary PREDATES that change in this tree's history - it was built"
            note "            without the module unless it came off a branch that already carried it"
          fi
        fi
        NEWER="$(newer_products "${BUILT:-0}")"
        if [[ -n "$NEWER" ]]; then
          note "newer builds of $BUNDLE_ID already in DerivedData (newest first):"
          while read -r e p; do
            note "         $(fmt_epoch "$e")  $p"
          done <<< "$NEWER"
          FIRST="${NEWER%%$'\n'*}"; FIRST="${FIRST#* }"
          note "         install one in seconds, keeping the data container (login survives):"
          note "         xcrun simctl install $UDID \"$FIRST\""
          note "         (a build from before the native-dep change most likely lacks the module too -"
          note "          prefer one built after it, or from the branch that introduced it)"
        else
          note "         no newer build of $BUNDLE_ID in DerivedData - pod install + one build is the move"
        fi
        verdict DEAD "the app is ALIVE but its JS threw while loading the bundle, before your code could run - a module it requires is missing from the NATIVE binary (JS/native skew: the JS is from this tree, the binary is older). This is not 'not installed' and not a Metro problem: install a newer build (see notes), or rebuild once; do not debug the branch."
        ;;
    esac
    verdict DEAD "the app is ALIVE but its JS threw while loading the bundle, before your code could run (see js-error above). Fix that error first - the rig cannot be judged through it."
  fi
  if [[ "$TRIGGER" == "relaunch" && -z "$AUTO_JSLOCATION" ]]; then
    note "HINT:    --no-jslocation was given, so this launch could not repoint the app. If the"
    note "         app had been started by hand with -RCT_jsLocation, this run just undid it."
  fi
  note "HINT:    if the app needs launch arguments to reach this Metro, pass them with --launch-arg"
  note "         (a launch here replaces the one that started the app, arguments included)."
  if [[ "$KIND" == device && -n "$METRO_TARGETS" && -z "$(metro_clients own)" ]]; then
    ALL="$(metro_clients all)"
    note "metro:   no 'iPhone' target for $BUNDLE_ID on :$PORT (targets there: ${ALL:-none})"
    verdict DEAD "the phone is not on this Metro - its app never connected to :$PORT. A fresh install waits on the iOS 'Local Network' prompt until a human taps Allow; an app pointed at another Metro does the same. Answer the prompt (or fix -RCT_jsLocation) and re-run."
  fi
  if [[ "$KIND" == device ]]; then
    if lsof -nP -iTCP:"$PORT" -sTCP:ESTABLISHED 2>/dev/null | grep '169\.254\.' >/dev/null; then
      note "HINT:    the phone DOES hold a connection to :$PORT, so JS is being served - suspect a Release"
      note "         build (embedded bundle), or the app waiting on the iOS 'Local Network' prompt on a fresh install"
    else
      note "HINT:    no connection from the phone to :$PORT at all. A fresh install waits on the iOS"
      note "         'Local Network' prompt until a human taps Allow (nothing is logged anywhere); a"
      note "         device build whose ip.txt lists several Metro candidates ignores -RCT_jsLocation"
    fi
  fi
  verdict DEAD "the app never ran your code, and neither the build nor Metro explains why. Check that the app is foregrounded and that it is talking to :$PORT."
fi
