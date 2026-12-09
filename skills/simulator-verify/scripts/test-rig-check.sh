#!/usr/bin/env bash
# test-rig-check.sh - regression test of the two rig checks' setup paths, with no
# simulator, emulator, Metro or app: xcrun, xcode-select, lsof, curl and adb are stubs.
#
# What it covers is everything a rig check decides BEFORE it touches a device, plus one
# stubbed happy path through rig-check.sh, plus the native mode (native-build.sh and
# native-rig-check.sh, reached through rig-check.sh) on a stub simulator: config found or not, the bundle id / package
# line, the entry file, a Mac without full Xcode, several simulators, an app that is not
# installed, no Metro, no adb. What a stub cannot answer (a real marker in a real log, a
# real install) is regress.sh's and android-regress.sh's job on a live device.
#
# Usage: test-rig-check.sh [-v]     -v prints each case's output
# Exit:  0 all cases pass, 1 a case failed.
#
# Runs in a temp dir; touches nothing outside it (HOME is the temp dir too).

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL="$(cd "$HERE/.." && pwd)"
VERBOSE=""; [[ "${1:-}" == "-v" ]] && VERBOSE=1

T="$(mktemp -d -t test-rig-check)"
APP_PID=""
cleanup() { [[ -n "$APP_PID" ]] && kill "$APP_PID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT

# --- a copy of the skill whose log reader is a stub -------------------------------------
mkdir -p "$T/skill/scripts" "$T/bin" "$T/home"
cp "$HERE/rig-check.sh" "$HERE/android-rig-check.sh" "$HERE/android-lib.sh" "$HERE/android_prefs.py" \
   "$HERE/native-build.sh" "$HERE/native-rig-check.sh" "$HERE/read-rn-logs-cdp.py" "$HERE/release-build.sh" "$T/skill/scripts/"
[[ -d "$SKILL/lib" ]] && cp -R "$SKILL/lib" "$T/skill/lib"
[[ -d "$SKILL/references" ]] && cp -R "$SKILL/references" "$T/skill/references"
cat > "$T/skill/scripts/read-rn-logs.sh" <<'EOF'
#!/bin/bash
# stub: the app "logs" the marker that rig-check.sh wrote into the entry file
[[ -n "${STUB_LOGS_MARKER:-}" && -f "${STUB_ENTRY_FILE:-}" ]] && grep -o 'RIGCHECK_[0-9_]*' "$STUB_ENTRY_FILE"
exit 0
EOF
chmod +x "$T/skill/scripts/"*.sh

# --- stubs ------------------------------------------------------------------------------
cat > "$T/bin/xcrun" <<'EOF'
#!/bin/bash
# A simulator's volume (lib/sound-gate.sh): $TMPDIR/stub-volume holds it (0-100, starts at
# STUB_VOLUME, default 0). A set always ECHOES "Volume: 0", like the real devicectl, but the
# first STUB_SETS_LOST sets do not change the volume (the boot-time reset that ate the set
# on 2026-12-09). STUB_NO_AUDIO = an Xcode without devicectl audio. STUB_DC_LIE = devicectl
# reads 0 whatever the volume (seen early in a boot, while the simulator played at 0.6).
if [[ "$1" == devicectl && "$*" == *" audio "* ]]; then
  vf="$TMPDIR/stub-volume"; [[ -f "$vf" ]] || echo "${STUB_VOLUME:-0}" > "$vf"
  [[ -n "${STUB_NO_AUDIO:-}" ]] && { echo "ERROR: Unknown subcommand 'audio'" >&2; exit 64; }
  case "$*" in
    *"settings audio"*) sf="$TMPDIR/stub-sets"; c="$(cat "$sf" 2>/dev/null || echo 0)"; echo $((c + 1)) > "$sf"
                        (( c >= ${STUB_SETS_LOST:-0} )) && echo 0 > "$vf"; echo "Volume: 0" ;;
    *"info audio"*) if [[ -n "${STUB_DC_LIE:-}" ]]; then echo "Volume: 0"; else echo "Volume: $(cat "$vf")"; fi ;;
  esac
  exit 0
fi
if [[ "$1" == devicectl && -n "${STUB_PHONE:-}" ]]; then
  # a plugged-in phone with the app installed and running (pid 77); --json-output names the file
  out=""; prev=""; for a in "$@"; do [[ "$prev" == --json-output ]] && out="$a"; prev="$a"; done
  case "$*" in
    *"list devices"*) echo "Phone   $STUB_PHONE (UDID)   connected   iPhone 12 (iPhone13,2)   physical" ;;
    *"info apps"*) echo '{"result":{"apps":[{"url":"file:///private/var/containers/Bundle/Application/X/Demo.app/"}]}}' > "$out" ;;
    *"info processes"*) echo '{"result":{"runningProcesses":[{"processIdentifier":77,"executable":"file:///private/var/containers/Bundle/Application/X/Demo.app/Demo"}]}}' > "$out" ;;
    *"process launch"*) echo "Launched application with com.example.app bundle identifier." ;;
  esac
  exit 0
fi
[[ "$1" == simctl ]] || { echo "xcrun stub: $*" >&2; exit 1; }
if [[ -n "${STUB_NO_SIMCTL:-}" ]]; then
  echo 'xcrun: error: unable to find utility "simctl", not a developer tool or in PATH' >&2; exit 72
fi
shift
case "$1" in
  list) printf '== Devices ==\n'; [[ -n "${STUB_BOOTED:-}" ]] && printf '%s\n' "$STUB_BOOTED" ;;
  get_app_container) [[ -n "${STUB_APP_UDID:-}" && "$2" != "$STUB_APP_UDID" ]] && exit 2
                     [[ -n "${STUB_APP:-}" ]] && echo "$STUB_APP" || exit 2 ;;
  terminate) ;;
  # STUB_RELAUNCH_PID: what the SECOND launch (rig-check's clean one after the marker) answers
  launch) n="$TMPDIR/stub-launches"; c="$(cat "$n" 2>/dev/null || echo 0)"; echo $((c + 1)) > "$n"
          if [[ -n "${STUB_RELAUNCH_PID:-}" && "$c" -ge 1 ]]; then echo "$3: $STUB_RELAUNCH_PID"; else echo "$3: ${STUB_PID:-}"; fi ;;
  # the in-simulator volume probe (SG_PROBE=$TMPDIR/stub-probe) reads the same volume
  spawn) if [[ "${3:-}" == */stub-probe ]]; then
           vf="$TMPDIR/stub-volume"; [[ -f "$vf" ]] || echo "${STUB_VOLUME:-0}" > "$vf"
           awk -v v="$(cat "$vf")" 'BEGIN { printf "outputVolume=%.2f\n", v / 100 }'
         fi ;;
esac
exit 0
EOF
cat > "$T/bin/xcode-select" <<'EOF'
#!/bin/bash
echo "${STUB_DEVDIR:-/Applications/Xcode.app/Contents/Developer}"
EOF
cat > "$T/bin/lsof" <<'EOF'
#!/bin/bash
case "$*" in
  *"-sTCP:LISTEN"*)
    echo "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME"
    [[ -n "${STUB_METRO_PORT:-}" ]] && echo "node 4321 u 20u IPv6 0x0 0t0 TCP *:${STUB_METRO_PORT} (LISTEN)" ;;
  *"-d cwd"*) printf 'p4321\nfcwd\nn%s\n' "${STUB_METRO_CWD:-/nowhere}" ;;
esac
exit 0
EOF
cat > "$T/bin/curl" <<'EOF'
#!/bin/bash
[[ -n "${STUB_REAL_CURL:-}" ]] && exec /usr/bin/curl "$@"
# STUB_STATUS_SLOW: Metro misses the rig checks' 2 s /status limit but answers a longer one
# (2026-12-04: 2.7-7.5 s while it served three apps).
case "$*" in *"/status"*)
  if [[ -n "${STUB_STATUS_SLOW:-}" && " $* " == *" -m 2 "* ]]; then exit 28; fi
  echo "${STUB_STATUS:-packager-status:running}" ;; esac
# STUB_BUNDLE_BODY: Metro answers the bundle request with STUB_BUNDLE_CODE (500) and this body
if [[ "$*" == *".bundle?"* && -n "${STUB_BUNDLE_BODY:-}" ]]; then
  out=""; prev=""; for a in "$@"; do [[ "$prev" == -o ]] && out="$a"; prev="$a"; done
  [[ -n "$out" ]] && printf '%s' "$STUB_BUNDLE_BODY" > "$out"; printf '%s' "${STUB_BUNDLE_CODE:-500}"
fi
exit 0
EOF
cat > "$T/bin/adb" <<'EOF'
#!/bin/bash
# no device attached
case "$*" in *devices*) echo "List of devices attached" ;; esac
exit 0
EOF
chmod +x "$T/bin/"*
# python3 and git only, through their own directory - never the rest of PATH (an adb there
# would defeat the "no adb" case).
mkdir -p "$T/tools"
ln -s "$(command -v python3)" "$T/tools/python3"
ln -s "$(command -v git)" "$T/tools/git"
BASE_PATH="$T/bin:$T/tools:/usr/bin:/bin:/usr/sbin:/sbin"
NOADB_PATH="$T/nobin:$T/tools:/usr/bin:/bin:/usr/sbin:/sbin"
mkdir -p "$T/nobin"
for s in xcrun xcode-select lsof curl; do ln -s "$T/bin/$s" "$T/nobin/$s"; done

# --- repos ------------------------------------------------------------------------------
# mkrepo <files...> - a fresh git repo with an initial commit; prints its path.
# A file spec "path=content" writes content; a bare path writes a line of JS.
# (mktemp, not a counter: it runs in a $(...) subshell, where a counter never advances.)
mkrepo() {
  local r f
  r="$(mktemp -d "$T/repo.XXXXXX")" && git -C "$r" init -q
  for f in "$@"; do
    mkdir -p "$(dirname "$r/${f%%=*}")"
    if [[ "$f" == *=* ]]; then printf '%s\n' "${f#*=}" > "$r/${f%%=*}"; else echo "console.log('app');" > "$r/$f"; fi
  done
  git -C "$r" add -A >/dev/null 2>&1
  git -C "$r" -c user.name=t -c user.email=t@example.com commit -qm init --allow-empty
  (cd "$r" && pwd -P)
}
template() { mkdir -p "$1/.simulator-verify"; cp "$SKILL/references/config-template.md" "$1/.simulator-verify/config.md"; }
config() { mkdir -p "$1/.simulator-verify"; printf '%s\n' "${@:2}" > "$1/.simulator-verify/config.md"; }

SIM_A="11111111-2222-3333-4444-555555555555"
SIM_B="22222222-2222-2222-2222-222222222222"
mkdir -p "$T/app/Demo.app"

# --- runner -----------------------------------------------------------------------------
PASS=0; FAIL=0
# check <name> <expected exit> <regex the output must match> <script> [args...]
# The environment for the case comes from the STUB_* / PATH variables set before the call;
# CASE_NOT, when set, is a regex the output must NOT match.
check() {
  local name="$1" want="$2" re="$3" script="$4"; shift 4
  local out rc
  rm -f "$T/stub-volume" "$T/stub-sets"
  # The sound gate runs with the stub probe and no boot-age wait unless a case says otherwise.
  out="$(cd "$T" && env -i HOME="$T/home" PATH="${CASE_PATH:-$BASE_PATH}" TMPDIR="$T" \
          SV_SOUND_SETTLE=0 SG_PROBE="$T/stub-probe" ${CASE_ENV[@]+"${CASE_ENV[@]}"} bash "$T/skill/scripts/$script" "$@" 2>&1)"
  rc=$?
  if [[ "$rc" == "$want" ]] && grep -qE -- "$re" <<< "$out" \
     && { [[ -z "${CASE_NOT:-}" ]] || ! grep -qE -- "$CASE_NOT" <<< "$out"; }; then
    PASS=$((PASS + 1)); echo "PASS  $name"
  else
    FAIL=$((FAIL + 1)); echo "FAIL  $name (exit $rc, want $want; want output matching: $re${CASE_NOT:+, and not: $CASE_NOT})"
    printf '%s\n' "$out" | sed 's/^/      | /'
    return
  fi
  [[ -n "$VERBOSE" ]] && printf '%s\n' "$out" | sed 's/^/      | /'
  return 0
}
CASE_ENV=()

# ======================================================================== rig-check.sh
CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)")
OK_ID='- **bundle id**: `com.example.app`'

R="$(mkrepo index.js)"
check "ios: no config at all" 2 \
  "no config: .*/\.simulator-verify/config\.md does not exist .*config-template\.md" rig-check.sh --repo "$R"

R="$(mkrepo index.js)"; template "$R"
check "ios: config is the unfilled template" 2 \
  "the 'bundle id' line in .* is still the template's placeholder" rig-check.sh --repo "$R"

R="$(mkrepo index.js)"; config "$R" "- **bundle id**: com.example.app"
check "ios: bundle id without backticks" 2 \
  "the 'bundle id' line in .* has no id in backticks" rig-check.sh --repo "$R"

R="$(mkrepo index.js)"; config "$R" "- **scheme**: \`MyApp\`"
check "ios: config without a bundle id line" 2 \
  "no 'bundle id' line in .*config\.md" rig-check.sh --repo "$R"

R="$(mkrepo)"; config "$R" "$OK_ID"
check "ios: no index.js, no package.json" 2 \
  "entry file not found: .*/index\.js \(pass --entry" rig-check.sh --repo "$R"

R="$(mkrepo 'package.json={"main": "expo-router/entry"}' app/_layout.tsx)"; config "$R" "$OK_ID"
check "ios: Expo Router app names its root layout" 2 \
  "an Expo Router app\. Mark its root layout instead: pass --entry app/_layout\.tsx" rig-check.sh --repo "$R"

R="$(mkrepo 'package.json={"main": "src/start.js"}')"; config "$R" "$OK_ID"
check "ios: package.json main names a missing file" 2 \
  "package\.json main \('src/start\.js'\) is not a file" rig-check.sh --repo "$R"

R="$(mkrepo index.js)"; config "$R" "$OK_ID"
CASE_ENV=("STUB_NO_SIMCTL=1" "STUB_DEVDIR=/Library/Developer/CommandLineTools")
check "ios: command line tools only, no Xcode" 1 \
  "RIG DEAD: xcrun simctl does not run: the developer directory is the command line tools" rig-check.sh --repo "$R" --timeout 2
CASE_ENV=("STUB_NO_SIMCTL=1")
check "ios: simctl fails with Xcode selected" 1 \
  "RIG DEAD: xcrun simctl list failed" rig-check.sh --repo "$R" --timeout 2

CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)
    Other Sim ($SIM_B) (Booted)")
check "ios: two simulators, none tied to this repo" 2 \
  "CANNOT TELL WHICH SIMULATOR IS YOURS" rig-check.sh --repo "$R" --timeout 2

CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)")
check "ios: app not installed" 1 \
  "RIG DEAD: com\.example\.app is not installed on $SIM_A" rig-check.sh --repo "$R" --timeout 2

CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)")
check "ios: --bundle-id wins over the config line" 1 \
  "RIG DEAD: com\.example\.other is not installed" rig-check.sh --repo "$R" --bundle-id com.example.other --timeout 2

CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app")
check "ios: no Metro serves the repo" 1 \
  "RIG DEAD: no Metro is serving" rig-check.sh --repo "$R" --timeout 2

sleep 120 & APP_PID=$!
# happy <name> <repo> <entry file the stub app logs from> [args...]
happy() {
  local name="$1" repo="$2" entry="$3"; shift 3
  CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app" "STUB_METRO_PORT=8081"
            "STUB_METRO_CWD=$repo" "STUB_PID=$APP_PID" "STUB_LOGS_MARKER=1" "STUB_ENTRY_FILE=$repo/$entry")
  rm -f "$T/stub-launches"
  check "$name" 0 "RIG OK - the app is running code from $repo" rig-check.sh --repo "$repo" --timeout 6 --settle 1 "$@"
  if grep -q RIGCHECK_ "$repo/$entry"; then
    FAIL=$((FAIL + 1)); echo "FAIL  $name: the marker stayed in $entry"
  else
    PASS=$((PASS + 1)); echo "PASS  $name: $entry restored"
  fi
}
happy "ios: happy path" "$R" index.js

# index.js wins over package.json main: an RN CLI app's bundle starts there.
R2="$(mkrepo index.js 'src/other.js' 'package.json={"main": "src/other.js"}')"; config "$R2" "$OK_ID"
happy "ios: index.js wins over package.json main" "$R2" index.js

R2="$(mkrepo index.ts 'package.json={"main": "index.ts"}')"; config "$R2" "$OK_ID"
happy "ios: Expo app with index.ts" "$R2" index.ts

R2="$(mkrepo 'package.json={"main": "expo-router/entry"}' app/_layout.tsx)"
config "$R2" "$OK_ID" '- **entry**: `app/_layout.tsx` - the root layout (an Expo Router app has no entry file)'
happy "ios: entry line in the config" "$R2" app/_layout.tsx

R2="$(mkrepo index.js app/_layout.tsx)"; config "$R2" "$OK_ID" '- **entry**: `index.js`'
happy "ios: --entry wins over the config line" "$R2" app/_layout.tsx --entry app/_layout.tsx

# --- sound gate (lib/sound-gate.sh), 2026-12-09: a set right after the boot echoed
# "Volume: 0", did not hold, and a workout voice played. Every case below gave RIG OK, with
# no sound line, on the code before the gate.
# sound <name> <want exit> <regex> [env...] -- [rig-check args...]; also fails the case when
# a gate that refused let the app be launched anyway.
sound() {
  local name="$1" want="$2" re="$3"; shift 3
  local envs=()
  while [[ $# -gt 0 && "$1" != -- ]]; do envs+=("$1"); shift; done
  [[ "${1:-}" == -- ]] && shift
  CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app" "STUB_METRO_PORT=8081"
            "STUB_METRO_CWD=$R" "STUB_PID=$APP_PID" "STUB_LOGS_MARKER=1" "STUB_ENTRY_FILE=$R/index.js"
            ${envs[@]+"${envs[@]}"})
  rm -f "$T/stub-launches"
  check "$name" "$want" "$re" rig-check.sh --repo "$R" --timeout 6 --settle 1 "$@" || return 0
  if [[ "$want" != 0 && -f "$T/stub-launches" ]]; then
    FAIL=$((FAIL + 1)); echo "FAIL  $name: the app was launched although the gate refused"
  fi
}
sound "sound: already 0 - read inside the simulator, no set" 0 \
  "sound:   0 - read inside the simulator \(outputVolume 0\.00, devicectl Volume 0\)$" -- 
sound "sound: volume 60 is set to 0 and read back before the launch" 0 \
  "sound:   0 - read inside the simulator \(outputVolume 0\.00, devicectl Volume 0\), after 1 set" "STUB_VOLUME=60" --
sound "sound: a set that is lost (boot-time reset) is set again" 0 \
  "sound:   0 - .*after 2 set\(s\)" "STUB_VOLUME=60" "STUB_SETS_LOST=1" --
sound "sound: devicectl reads 0 while the simulator plays - the in-simulator read decides" 0 \
  "sound:   0 - read inside the simulator .*after 1 set" "STUB_VOLUME=60" "STUB_DC_LIE=1" --
CASE_NOT="RIG OK" sound "sound: a volume that never reads 0 is RIG DEAD - the set's own echo is not a read" 1 \
  "RIG DEAD: sound: simulator $SIM_A is NOT silent after 3 volume sets \(in-simulator outputVolume 0\.60, devicectl Volume 60\)" \
  "STUB_VOLUME=60" "STUB_SETS_LOST=99" --
CASE_NOT="RIG OK" sound "sound: no way to read the volume (older Xcode, no probe) is RIG DEAD" 1 \
  "RIG DEAD: sound: the volume of simulator $SIM_A cannot be read" "STUB_NO_AUDIO=1" "SG_PROBE=none" --
sound "sound: no probe - devicectl alone, said so" 0 \
  "sound:   0 - devicectl Volume 0 \(the in-simulator probe could not be built or run" "STUB_VOLUME=60" "SG_PROBE=none" --
sound "sound: --allow-sound skips the gate and says so" 0 "sound:   NOT GATED" \
  "STUB_VOLUME=60" "STUB_SETS_LOST=99" -- --allow-sound
# A simulator booted 1 s ago: the gate waits for the boot-time reset before it sets anything.
cat > "$T/bin/ps" <<'EOS'
#!/bin/bash
if [[ -n "${STUB_SIM_AGE:-}" ]]; then
  echo "${STUB_SIM_AGE} launchd_sim /x/CoreSimulator/Devices/${STUB_SIM_AGE_UDID}/data/var/run/launchd_bootstrap.plist"
fi
exec /bin/ps "$@"
EOS
chmod +x "$T/bin/ps"
sound "sound: a fresh boot is waited out before the volume is set" 0 \
  "booted 1s ago - waiting 2s for its boot-time volume reset" \
  "STUB_VOLUME=60" "STUB_SIM_AGE=00:01" "STUB_SIM_AGE_UDID=$SIM_A" "SV_SOUND_SETTLE=3" --

# Android media mute (sg_android), on a stub adb that keeps STREAM_MUSIC's state:
# STUB_MUTED true|false|none, keyevent 164 toggles it unless STUB_KEYS_LOST presses are lost.
cat > "$T/sadb" <<'EOS'
#!/bin/bash
mf="$TMPDIR/stub-muted"; [[ -f "$mf" ]] || echo "${STUB_MUTED:-true}" > "$mf"
case "$*" in
  *"dumpsys audio"*)
    m="$(cat "$mf")"; [[ "$m" == none ]] && { echo "- STREAM_ALARM:"; echo "   Muted: false"; exit 0; }
    printf -- '- STREAM_MUSIC:\n   Muted: %s\n   Muted Internally: false\n   Min: 0\n\n- STREAM_ALARM:\n   Muted: false\n' "$m" ;;
  *"keyevent 164"*)
    kf="$TMPDIR/stub-keys"; c="$(cat "$kf" 2>/dev/null || echo 0)"; echo $((c + 1)) > "$kf"
    (( c < ${STUB_KEYS_LOST:-0} )) && exit 0
    [[ "$(cat "$mf")" == true ]] && echo false > "$mf" || echo true > "$mf" ;;
esac
exit 0
EOS
chmod +x "$T/sadb"
amute() { # amute <name> <want exit> <regex> <keys pressed> [env...]
  local name="$1" want="$2" re="$3" keys="$4" out rc; shift 4
  rm -f "$T/stub-muted" "$T/stub-keys"
  out="$(env -i PATH="$BASE_PATH" TMPDIR="$T" "$@" bash -c '. "$1"; sg_android "$2" emulator-5554; rc=$?; echo "$SG_LINE$SG_REASON"; exit $rc' _ "$T/skill/lib/sound-gate.sh" "$T/sadb" 2>&1)"; rc=$?
  if [[ "$rc" == "$want" ]] && grep -qE -- "$re" <<< "$out" && [[ "$(cat "$T/stub-keys" 2>/dev/null || echo 0)" == "$keys" ]]; then
    PASS=$((PASS + 1)); echo "PASS  $name"
  else
    FAIL=$((FAIL + 1)); echo "FAIL  $name (exit $rc, want $want; keys $(cat "$T/stub-keys" 2>/dev/null || echo 0), want $keys; want: $re)"
    printf '%s\n' "$out" | sed 's/^/      | /'
  fi
}
amute "sound android: muted already - no key pressed (164 is a toggle)" 0 "Muted: true$" 0 "STUB_MUTED=true"
amute "sound android: unmuted - one press, read back muted" 0 "after 1 mute key press" 1 "STUB_MUTED=false"
amute "sound android: a lost press is pressed again after a read" 0 "after 2 mute key press" 2 "STUB_MUTED=false" "STUB_KEYS_LOST=1"
amute "sound android: never muted - refused" 1 "is NOT muted after 3 mute key presses" 3 "STUB_MUTED=false" "STUB_KEYS_LOST=99"
amute "sound android: no STREAM_MUSIC line - refused, no key pressed" 1 "cannot be read" 0 "STUB_MUTED=none"
amute "sound android: SV_ALLOW_SOUND=1 - nothing read or pressed" 0 "NOT GATED" 0 "STUB_MUTED=false" "SV_ALLOW_SOUND=1"

# --- an overloaded Metro is not a wedged one (lib/metro-load.sh, android-rig 20261204-0117)
sound "metro: a slow /status is OVERLOADED, not WEDGED - the check goes on" 0 \
  "WARN:    Metro :8081 answered /status only after .* - OVERLOADED, not wedged" "STUB_STATUS_SLOW=1" --
CASE_NOT="RIG OK|OVERLOADED" sound "metro: a /status that never answers is still WEDGED" 1 \
  "RIG DEAD: Metro on :8081 is WEDGED" "STUB_STATUS=nothing" "METRO_SLOW_TIMEOUT=1" --

# A linked worktree has no .simulator-verify/ of its own: the bundle id comes from the main one.
git -C "$R" worktree add -q "$T/wt" >/dev/null 2>&1
WT="$(cd "$T/wt" && pwd -P)"
CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app" "STUB_METRO_PORT=8081"
          "STUB_METRO_CWD=$WT" "STUB_PID=$APP_PID" "STUB_LOGS_MARKER=1" "STUB_ENTRY_FILE=$WT/index.js")
check "ios: worktree reads the main worktree's config" 0 \
  "read from main worktree" rig-check.sh --repo "$WT" --timeout 6 --settle 1

# The marker is seen, but the clean launch after it dies at once: never RIG OK (2026-11-20).
rm -f "$T/stub-launches"
CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app" "STUB_METRO_PORT=8081"
          "STUB_METRO_CWD=$R" "STUB_PID=$APP_PID" "STUB_RELAUNCH_PID=999999" "STUB_LOGS_MARKER=1" "STUB_ENTRY_FILE=$R/index.js")
CASE_NOT="RIG OK" check "ios: app dies after the clean launch that follows the marker" 1 \
  "RIG DEAD: your code reached the app, but the app DIED within 3s" rig-check.sh --repo "$R" --timeout 6 --settle 3
CASE_NOT=""
rm -f "$T/stub-launches"
CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app" "STUB_METRO_PORT=8081"
          "STUB_METRO_CWD=$R" "STUB_PID=$APP_PID" "STUB_LOGS_MARKER=1" "STUB_ENTRY_FILE=$R/index.js")
check "ios: settle names how long the app stayed up" 0 \
  "settle:  the app stayed alive 2s after a clean launch" rig-check.sh --repo "$R" --timeout 6 --settle 2
check "ios: --settle must be a number" 2 "--settle must be whole seconds" rig-check.sh --repo "$R" --settle soon

# Metro cannot build the bundle: a resolution error naming a file that IS on disk is a stale
# watchman crawl (2026-11-23), one naming a missing file is just the error.
mkdir -p "$R/node_modules/lottie"; echo "module.exports = 1;" > "$R/node_modules/lottie/index.js"
rm -f "$T/stub-launches"
CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app" "STUB_METRO_PORT=8081"
          "STUB_METRO_CWD=$R" "STUB_PID=$APP_PID"
          "STUB_BUNDLE_BODY={\"type\":\"UnableToResolveError\",\"message\":\"While trying to resolve module lottie from file $R/App.tsx, the package $R/node_modules/lottie/package.json was successfully found. However, this package itself specifies a main module field that could not be resolved ($R/node_modules/lottie/index.js. Indeed, none of these files exist)\"}")
check "ios: bundle error on a file that is on disk = stale watchman" 1 \
  "watchman's view of the tree is stale.*watchman watch-del" rig-check.sh --repo "$R" --timeout 2
# Metro's own wording (measured 2026-12-04 on Metro 0.83): the message names the IMPORTING
# file, which exists - only the target it lists decides. The importer here is on disk.
echo "export default 1;" > "$R/App.tsx"; echo "export default 2;" > "$R/Here.ts"
CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app" "STUB_METRO_PORT=8081"
          "STUB_METRO_CWD=$R" "STUB_PID=$APP_PID"
          "STUB_BUNDLE_BODY={\"type\":\"UnableToResolveError\",\"message\":\"Unable to resolve module ./Missing from $R/App.tsx: \\n\\nNone of these files exist:\\n  * Missing(.native|.ios.ts|.ts|.tsx|.js)\\n  * Missing\\n> 1 | import x from './Missing';\"}")
CASE_NOT="watchman" check "ios: bundle error on a missing import (its importer on disk) = just the error" 1 \
  "RIG DEAD: Metro cannot build the bundle for index.js" rig-check.sh --repo "$R" --timeout 2
CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app" "STUB_METRO_PORT=8081"
          "STUB_METRO_CWD=$R" "STUB_PID=$APP_PID" "STUB_BUNDLE_CODE=404"
          "STUB_BUNDLE_BODY={\"type\":\"UnableToResolveError\",\"message\":\"Unable to resolve module ./Here from $R/App.tsx: \\n\\nNone of these files exist:\\n  * Here(.native|.ios.ts|.ts|.tsx|.js)\\n  * Here\"}")
check "ios: a 404 resolution error for an import that IS on disk = stale watchman" 1 \
  "Metro cannot see a file that is on disk \\($R/Here.ts\\)" rig-check.sh --repo "$R" --timeout 2
CASE_NOT=""
kill "$APP_PID" 2>/dev/null; APP_PID=""

# ============================================== rig-check.sh: who else is on this Metro
# A fake Metro with an inspector: /status, /json/list from FAKE_TARGETS and a CDP websocket
# per page that "logs" the marker currently in the entry file - every client on a Metro
# picks the marked bundle up, which is how a simulator answered for a phone on 2026-11-25.
cat > "$T/fake-metro.py" <<'EOF'
import base64, hashlib, json, os, re, socket, struct, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
PORT = int(sys.argv[1]); ENTRY = sys.argv[2]; TARGETS = sys.argv[3]
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.headers.get("Upgrade", "").lower() == "websocket":
            return self.ws()
        if self.path.startswith("/status"):
            body = b"packager-status:running"
        elif self.path.startswith("/json/list"):
            body = open(TARGETS).read().replace("PORT", str(PORT)).encode()
        else:
            body = b"OK"
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def ws(self):
        acc = base64.b64encode(hashlib.sha1((self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.wfile.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n" % acc).encode())
        m = re.search(r"RIGCHECK_[0-9_]+", open(ENTRY).read())
        if m:
            p = json.dumps({"method": "Runtime.consoleAPICalled", "params": {"type": "log", "timestamp": time.time() * 1000,
                            "args": [{"type": "string", "value": m.group(0)}]}}).encode()
            self.wfile.write(bytes([0x81, 126]) + struct.pack(">H", len(p)) + p if len(p) > 125 else bytes([0x81, len(p)]) + p)
            self.wfile.flush()
        time.sleep(8)
ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
EOF
# A port the real Mac has free, in the range the rig check scans (8080-8110).
FAKE_PORT=""
for p in $(seq 8110 -1 8095); do
  lsof -nP -iTCP:"$p" -sTCP:LISTEN >/dev/null 2>&1 || { FAKE_PORT="$p"; break; }
done
target() { # target <deviceName> <page>
  printf '{"type":"node","appId":"com.example.app","deviceName":"%s","description":"Demo","webSocketDebuggerUrl":"ws://127.0.0.1:PORT/inspector/debug?device=%s&page=%s","reactNative":{"capabilities":{"prefersFuseboxFrontend":true}}}' "$1" "$2" "$2"
}
PHONE="0000AAAA-BBBBBBBBBBBBBBBB"
# metro_case <name> <exit> <regex> <not-regex> <targets json> [rig-check args...]
metro_case() {
  local name="$1" want="$2" re="$3" not="$4" json="$5"; shift 5
  local R; R="$(mkrepo index.js)"; config "$R" "$OK_ID"
  printf '%s' "$json" > "$T/targets.json"
  python3 "$T/fake-metro.py" "$FAKE_PORT" "$R/index.js" "$T/targets.json" & local FM=$!
  for _ in 1 2 3 4 5 6 7 8 9 10; do /usr/bin/curl -s -m 1 "http://127.0.0.1:$FAKE_PORT/status" >/dev/null && break; sleep 0.3; done
  CASE_ENV+=("STUB_METRO_PORT=$FAKE_PORT" "STUB_METRO_CWD=$R" "STUB_REAL_CURL=1" "STUB_ENTRY_FILE=$R/index.js")
  CASE_NOT="$not" check "$name" "$want" "$re" rig-check.sh --repo "$R" "$@"
  kill "$FM" 2>/dev/null; wait "$FM" 2>/dev/null
}
if [[ -z "$FAKE_PORT" ]]; then
  FAIL=$((FAIL + 1)); echo "FAIL  shared Metro cases: no free port in 8095-8110 for the fake Metro"
else
  SIM_T="$(target 'iPhone 17 Pro' 1)"; PHONE_T="$(target iPhone 2)"; DEMO_T="$(target 'Demo Sim' 3)"

  CASE_ENV=("STUB_PHONE=$PHONE")
  metro_case "phone: a simulator on the same Metro does not answer for a phone that is not there" 1 \
    "RIG DEAD.*|the phone is not on this Metro" "RIG OK" "[$SIM_T]" --udid "$PHONE" --host 127.0.0.1 --timeout 4
  CASE_ENV=("STUB_PHONE=$PHONE")
  metro_case "phone: names the simulator it found instead" 1 \
    "no 'iPhone' target for com\.example\.app on :[0-9]+ .*iPhone 17 Pro" "RIG OK" "[$SIM_T]" --udid "$PHONE" --host 127.0.0.1 --timeout 4
  CASE_ENV=("STUB_PHONE=$PHONE")
  metro_case "phone: on Metro with a simulator - OK, and the simulator is named as sharing it" 0 \
    "WARN:    shared Metro :[0-9]+ - also attached: iPhone 17 Pro \(com\.example\.app\)" "" "[$SIM_T,$PHONE_T]" \
    --udid "$PHONE" --host 127.0.0.1 --timeout 6 --settle 1
  CASE_ENV=("STUB_PHONE=$PHONE")
  metro_case "phone: alone on its Metro - OK, no shared warning" 0 \
    "RIG OK" "shared Metro" "[$PHONE_T]" --udid "$PHONE" --host 127.0.0.1 --timeout 6 --settle 1

  sleep 120 & APP_PID=$!
  CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app" "STUB_PID=$APP_PID" "STUB_LOGS_MARKER=1")
  metro_case "sim: a phone on the same Metro is named as sharing it" 0 \
    "WARN:    shared Metro :[0-9]+ - also attached: iPhone \(com\.example\.app\)" "also attached: .*Demo Sim" "[$DEMO_T,$PHONE_T]" --timeout 6 --settle 1
  CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_APP=$T/app/Demo.app" "STUB_PID=$APP_PID" "STUB_LOGS_MARKER=1")
  metro_case "sim: alone on its Metro - no shared warning" 0 "RIG OK" "shared Metro" "[$DEMO_T]" --timeout 6 --settle 1
  kill "$APP_PID" 2>/dev/null; APP_PID=""
fi
CASE_ENV=(); CASE_NOT=""

# ============================================ Release build on a phone (release-build.sh)
# The stub phone's app lives at /private/var/containers/Bundle/Application/X/Demo.app/.
RR="$(mkrepo index.js)"; config "$RR" "$OK_ID"
REL_BUILD='mkdir -p out/Demo.app && echo "var js=1" > out/Demo.app/main.jsbundle && plutil -create xml1 out/Demo.app/Info.plist && plutil -insert CFBundleIdentifier -string com.example.app out/Demo.app/Info.plist'
printf 'out/\n' > "$RR/.gitignore"; git -C "$RR" add .gitignore >/dev/null; git -C "$RR" -c user.name=t -c user.email=t@example.com commit -qm ignore
CASE_ENV=("STUB_PHONE=$PHONE")
check "release: build, install and record" 0 "INSTALLED on $PHONE as /private/var/containers/Bundle/Application/X/Demo.app/" \
  release-build.sh --repo "$RR" --udid "$PHONE" --app out/Demo.app --build "$REL_BUILD"
CASE_ENV=("STUB_PHONE=$PHONE")
check "release: rig check OK while the install and the tree are unchanged" 0 \
  "RIG OK - the phone runs a Release build of $RR as it is now" rig-check.sh --repo "$RR" --udid "$PHONE" --settle 1
echo "// edit" >> "$RR/index.js"
CASE_ENV=("STUB_PHONE=$PHONE")
CASE_NOT="RIG OK" check "release: rig check DEAD after an edit to the tree" 1 \
  "the phone runs a Release build of this checkout as it was at .* - the tree has changed since" rig-check.sh --repo "$RR" --udid "$PHONE" --settle 1
git -C "$RR" checkout -q -- index.js
REC="$(git -C "$RR" rev-parse --path-format=absolute --git-dir)/simulator-verify-native-release-$PHONE"
sed -i '' 's#^container=.*#container=/private/var/containers/Bundle/Application/OLD/Demo.app/#' "$REC"
CASE_ENV=("STUB_PHONE=$PHONE")
CASE_NOT="RIG OK" check "release: another install replaced the recorded one - not vouched for" 1 \
  "a Release install recorded at .* is no longer on the phone" rig-check.sh --repo "$RR" --udid "$PHONE" --settle 1
CASE_ENV=("STUB_PHONE=$PHONE")
check "release: a Debug build (no main.jsbundle) is refused" 1 "NOT A FRESH RELEASE BUILD" \
  release-build.sh --repo "$RR" --udid "$PHONE" --app out/Debug.app --build 'mkdir -p out/Debug.app'
CASE_ENV=(); CASE_NOT=""

# ================================================================ android-rig-check.sh
CASE_ENV=("ADB=$T/bin/adb")
OK_PKG='- **android package**: `com.example.app`'

R="$(mkrepo index.js)"; template "$R"
check "android: config is the unfilled template" 2 \
  "the 'android package' line in .* is still the template's placeholder.*or delete that line" android-rig-check.sh --repo "$R"

R="$(mkrepo index.js)"
check "android: no config at all" 2 \
  "no config: .*config\.md does not exist" android-rig-check.sh --repo "$R"

R="$(mkrepo index.js)"; config "$R" "$OK_ID"
check "android: bundle id line serves when there is no android package line" 1 \
  "no Android device attached" android-rig-check.sh --repo "$R"

R="$(mkrepo)"; config "$R" "$OK_PKG"
check "android: no index.js, no package.json" 2 \
  "entry file not found: .*/index\.js \(pass --entry" android-rig-check.sh --repo "$R"

R="$(mkrepo 'package.json={"main": "expo-router/entry"}' src/app/_layout.tsx)"; config "$R" "$OK_PKG"
check "android: Expo Router app names its root layout" 2 \
  "Expo Router app\. Mark its root layout instead: pass --entry src/app/_layout\.tsx" android-rig-check.sh --repo "$R"

R="$(mkrepo 'package.json={"main": "expo-router/entry"}' app/_layout.tsx)"
config "$R" "$OK_PKG" '- **entry**: `app/_layout.tsx`'
check "android: entry line in the config gets past the entry check" 1 \
  "no Android device attached" android-rig-check.sh --repo "$R"

R="$(mkrepo index.ts 'package.json={"main": "index.ts"}')"; config "$R" "$OK_PKG"
check "android: Expo index.ts gets past the entry check" 1 \
  "no Android device attached" android-rig-check.sh --repo "$R"

CASE_ENV=(); CASE_PATH="$NOADB_PATH"; CASE_NOT="no Android device"
check "android: no adb anywhere - one error, the right one" 1 \
  "adb not found" android-rig-check.sh --repo "$R" --package com.example.app
CASE_PATH=""; CASE_NOT=""

# ======================================================= native mode (no Metro, no entry)
# A stub "build" writes a .app into a git-ignored out/; the stub simulator's
# get_app_container answers STUB_APP, so pointing it at the built .app means "installed
# byte for byte", and at any other .app means "another build is installed".
plist() {   # plist <dir> <bundle id>
  mkdir -p "$1"
  printf '<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict><key>CFBundleIdentifier</key><string>%s</string><key>CFBundleExecutable</key><string>Demo</string></dict></plist>\n' "$2" > "$1/Info.plist"
  echo bin > "$1/Demo"
}
NATIVE_BUILD='mkdir -p out/Demo.app && cp src/Info.plist out/Demo.app/ && cat src/main.swift > out/Demo.app/Demo'
native_repo() {   # native_repo [build command] - a native app repo with a filled config
  local r
  r="$(mkrepo 'src/main.swift=print("app")' '.gitignore=out/')"
  plist "$r/src" com.example.app && rm -f "$r/src/Demo"
  git -C "$r" add -A >/dev/null 2>&1 && git -C "$r" -c user.name=t -c user.email=t@example.com commit -qm plist
  config "$r" "$OK_ID" '- **app type**: `native`' "- **build**: \`${1:-$NATIVE_BUILD}\`" '- **artifact**: `out/Demo.app`'
  echo "$r"
}
sleep 120 & APP_PID=$!
SIM1=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_PID=$APP_PID")

R="$(native_repo)"
CASE_ENV=("${SIM1[@]}" "STUB_APP=$R/out/Demo.app"); CASE_NOT="entry file not found"
check "native: rig-check.sh hands a native config over - no build recorded yet" 1 \
  "RIG DEAD: no native build is recorded for this checkout" rig-check.sh --repo "$R" --settle 1
CASE_NOT=""
check "native: native-build.sh builds, installs and records" 0 \
  "INSTALLED on $SIM_A - byte for byte the build of this tree" native-build.sh --repo "$R"
check "native: rig check on the recorded, installed build" 0 \
  "RIG OK - the app is running code from $R" rig-check.sh --repo "$R" --settle 1
check "native: Metro flags are ignored, --reload keeps the app" 0 \
  "ignored: --port 8081" rig-check.sh --repo "$R" --port 8081 --reload --settle 1
echo probe > "$R/new-file.txt"
check "native: an untracked file changes the tree" 1 \
  "RIG DEAD: the tree changed since the recorded build" rig-check.sh --repo "$R" --settle 1
rm "$R/new-file.txt"
echo 'print("edited")' > "$R/src/main.swift"
check "native: an edited file changes the tree" 1 \
  "RIG DEAD: the tree changed since the recorded build" rig-check.sh --repo "$R" --settle 1
check "native: --install-only refuses a tree that changed" 1 \
  "INSTALL REFUSED: the tree changed since the recorded build" native-build.sh --repo "$R" --install-only
git -C "$R" checkout -q -- src/main.swift
check "native: the same content again is the same build" 0 \
  "RIG OK" rig-check.sh --repo "$R" --settle 1
plist "$T/other/Demo.app" com.example.app
CASE_ENV=("${SIM1[@]}" "STUB_APP=$T/other/Demo.app")
check "native: another build installed over it" 1 \
  "RIG DEAD: the app installed on the device is NOT this checkout's recorded build" rig-check.sh --repo "$R" --settle 1
CASE_ENV=("${SIM1[@]}" "STUB_APP=$R/out/Demo.app")
check "native: --install-only puts the recorded build back" 0 \
  "artifact: still the recorded build of this tree" native-build.sh --repo "$R" --install-only
echo tampered >> "$R/out/Demo.app/Demo"
check "native: --install-only refuses an artifact another build overwrote" 1 \
  "INSTALL REFUSED: .* is no longer the recorded build" native-build.sh --repo "$R" --install-only
check "native: rebuilt after the overwrite" 0 "INSTALLED" native-build.sh --repo "$R"
CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)" "STUB_PID=999999" "STUB_APP=$R/out/Demo.app")
check "native: the app dies after the start" 1 \
  "RIG DEAD: the app TERMINATED within 1s" rig-check.sh --repo "$R" --settle 1
CASE_ENV=("STUB_BOOTED=    Demo Sim ($SIM_A) (Booted)
    Other Sim ($SIM_B) (Booted)" "STUB_PID=$APP_PID" "STUB_APP=$R/out/Demo.app" "STUB_APP_UDID=$SIM_A")
check "native: two simulators - the one the build was installed on" 0 \
  "sim:     resolved via the last native install" rig-check.sh --repo "$R" --settle 1
check "native: two simulators and --udid names the other one" 1 \
  "RIG DEAD: com\.example\.app is not installed on $SIM_B" rig-check.sh --repo "$R" --udid "$SIM_B" --settle 1
CASE_ENV=("${SIM1[@]}" "STUB_APP=$R/out/Demo.app")
check "native: android-rig-check.sh on an iOS native config" 2 \
  "describes an ios app .* run rig-check\.sh" android-rig-check.sh --repo "$R"

# A linked worktree reads the main worktree's config but keeps its OWN build record.
git -C "$R" worktree add -q "$T/nwt" >/dev/null 2>&1
check "native: a worktree has no build until it builds" 1 \
  "RIG DEAD: no native build is recorded for this checkout" rig-check.sh --repo "$T/nwt" --settle 1

R="$(native_repo 'mkdir -p out/Demo.app && cp src/Info.plist out/Demo.app/ && echo x > stray.txt')"
check "native: a build that writes into the tree is not recorded" 1 \
  "BUILD NOT RECORDED: the tree changed while it built" native-build.sh --repo "$R"
R="$(native_repo 'exit 3')"
check "native: a failing build" 1 "BUILD FAILED \(exit 3" native-build.sh --repo "$R"
R="$(native_repo)"; plist "$R/src" com.example.other; rm -f "$R/src/Demo"
git -C "$R" -c user.name=t -c user.email=t@example.com commit -qam other
check "native: the artifact is another app" 1 \
  "WRONG ARTIFACT: .* is 'com\.example\.other'" native-build.sh --repo "$R"
R="$(native_repo)"; config "$R" "$OK_ID" '- **app type**: `native`' "- **build**: \`$NATIVE_BUILD\`"
check "native: no artifact line" 2 "no '- \*\*artifact\*\*: .path.' line" native-build.sh --repo "$R"
R="$(mkrepo index.js)"; config "$R" "$OK_ID"
check "native: native-build.sh refuses an RN config" 2 "has no '- \*\*app type\*\*: .native.' line" native-build.sh --repo "$R"
R="$(mkrepo 'src/Main.kt=fun main() {}')"
config "$R" "$OK_PKG" '- **app type**: `native`' '- **artifact**: `app/build/app.apk`'
CASE_ENV=("ADB=$T/bin/adb")
check "native: android-rig-check.sh hands a native config over" 1 \
  "RIG DEAD: no native build is recorded" android-rig-check.sh --repo "$R"
kill "$APP_PID" 2>/dev/null; APP_PID=""; CASE_ENV=()

echo
echo "$PASS passed, $FAIL failed"
(( FAIL == 0 ))
