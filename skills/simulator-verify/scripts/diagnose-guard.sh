#!/usr/bin/env bash
# diagnose-guard.sh - the Mac-wide safety net against the orphaned `devicectl diagnose`
# collector, for WDA runs that never went through wda-device.sh.
#
#   diagnose-guard.sh               one sweep: kill every collector older than MIN_AGE
#   diagnose-guard.sh --install     run a sweep every INTERVAL s as a LaunchAgent (idempotent)
#   diagnose-guard.sh --uninstall   remove the LaunchAgent
#   diagnose-guard.sh --status      is the LaunchAgent loaded, and its last kills
#
#   DIAGNOSE_GUARD_MIN_AGE   seconds a collector may live before it is killed (default 30)
#
# Why: when an `xcodebuild test` run on a phone fails, xcodebuild starts
# `devicectl diagnose --devices <udid>` to pull a sysdiagnose off it. That collector wedges
# the CoreDevice DeviceFS mount, and from then on `ps`, `lsof` and new processes on the whole
# Mac hang in state U (a new terminal tab cannot start anything). wda-device.sh passes
# `-collect-test-diagnostics never` and reaps the collector around its own runs, but a run
# started by hand gets neither (2026-12-03: a session started `xcodebuild test` itself because
# wda-device.sh refused a Wi-Fi-only phone; next morning two collectors wedged the Mac).
# A sysdiagnose of the phone is never what anything on this Mac asks for, so every collector
# is fair game.
#
# What is matched: a process whose command line BEGINS with devicectl (optionally its path)
# followed by `diagnose`. A shell or pkill whose command line merely contains the words starts
# with its own name and is never matched; neither is `devicectl list` or `devicectl install`.
# MIN_AGE leaves young collectors to wda-device.sh's own reaper and to test-reap-diagnose.sh,
# whose stand-ins live a few seconds.

set -u
LABEL="local.simulator-verify.diagnose-guard"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/diagnose-guard.log"
INTERVAL=15
MIN_AGE="${DIAGNOSE_GUARD_MIN_AGE:-30}"
SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/$(basename "${BASH_SOURCE[0]}")"
PATTERN='^([^ ]*/)?devicectl diagnose( |$)'

# etime ([[dd-]hh:]mm:ss) -> seconds
age_of() {
  local e d=0 h=0 m=0 s=0
  e="$(ps -o etime= -p "$1" 2>/dev/null | tr -d ' ')"
  [[ -n "$e" ]] || return 1
  if [[ "$e" == *-* ]]; then d="${e%%-*}"; e="${e#*-}"; fi
  IFS=: read -r a b c <<< "$e"
  if [[ -n "$c" ]]; then h="$a"; m="$b"; s="$c"; else m="$a"; s="$b"; fi
  echo $(( 10#$d * 86400 + 10#$h * 3600 + 10#$m * 60 + 10#$s ))
}

sweep() {
  local pid age
  for pid in $(pgrep -f "$PATTERN" 2>/dev/null); do
    age="$(age_of "$pid")" || continue
    (( age >= MIN_AGE )) || continue
    kill "$pid" 2>/dev/null || continue
    sleep 2
    kill -0 "$pid" 2>/dev/null && kill -9 "$pid" 2>/dev/null
    echo "$(date '+%Y-%m-%d %H:%M:%S') killed devicectl diagnose pid $pid (age ${age}s)"
  done
}

case "${1:-}" in
  "") sweep ;;
  --install)
    mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG")"
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$SELF</string></array>
  <key>StartInterval</key><integer>$INTERVAL</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF
    launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null
    launchctl bootstrap "gui/$(id -u)" "$PLIST" || { echo "ERROR: launchctl bootstrap failed for $PLIST" >&2; exit 1; }
    echo "installed $LABEL: a sweep every ${INTERVAL}s, kills logged to $LOG"
    ;;
  --uninstall)
    launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null
    rm -f "$PLIST"
    echo "removed $LABEL"
    ;;
  --status)
    if launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then
      echo "$LABEL is loaded (a sweep every ${INTERVAL}s)"
    else
      echo "$LABEL is NOT loaded - install with: $SELF --install"
    fi
    [[ -s "$LOG" ]] && { echo "last kills:"; tail -5 "$LOG"; } || echo "no kills logged"
    ;;
  *) echo "usage: diagnose-guard.sh [--install|--uninstall|--status]" >&2; exit 2 ;;
esac
