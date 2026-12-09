# metro-load.sh - tell an OVERLOADED Metro from a WEDGED one (sourced, never run).
#
# Shared by rig-check.sh and android-rig-check.sh. Both ask a listener of this repo
# `/status` with a 2 s limit; a node process that misses it used to be called WEDGED at
# once. On 2026-12-04 that verdict was wrong: Metro 8131 served three apps (a simulator,
# an emulator, a phone) at ~390% CPU and 4.2 GB with the Mac at load 63, and /status took
# 2.7-7.5 s. It was alive, only slow; terminating the app on the other two devices brought
# the marker back in 6 s (journal android-rig 20261204-0117).
#
# ml_slow_status HOST PORT PID - asks /status again with METRO_SLOW_TIMEOUT (default 15 s).
# Returns 0 when it answers as a packager and sets ML_NOTE (one WARN line: how long it
# took, the process's CPU and memory, the Mac's load, the clients attached); 1 otherwise,
# and then the caller's WEDGED verdict stands.

ML_NOTE=""

ml_slow_status() {
  local host="$1" port="$2" pid="$3" t="${METRO_SLOW_TIMEOUT:-15}" out secs cpu rss clients load
  ML_NOTE=""
  out="$(curl -s -m "$t" -w '\n%{time_total}' "http://$host:$port/status" 2>/dev/null)"
  case "$out" in *packager-status:running*) ;; *) return 1 ;; esac
  secs="$(printf '%s\n' "$out" | tail -1 | awk '$1 + 0 > 0 { printf "%.1f", $1; exit } { printf "over 2" }')"
  read -r cpu rss <<< "$(ps -o pcpu=,rss= -p "$pid" 2>/dev/null)"
  clients="$(curl -s -m 5 "http://$host:$port/json/list" 2>/dev/null | python3 -c '
import json, sys
try:
    t = json.load(sys.stdin)
except Exception:
    sys.exit(0)
seen = []
for x in t if isinstance(t, list) else []:
    k = "%s (%s)" % (x.get("deviceName") or "?", x.get("appId") or "?")
    if x.get("type") == "node" and k not in seen:
        seen.append(k)
print(", ".join(seen))' 2>/dev/null)"
  load="$(sysctl -n vm.loadavg 2>/dev/null | tr -d '{}' | awk '{print $1}')"
  ML_NOTE="WARN:    Metro :$port answered /status only after ${secs}s - OVERLOADED, not wedged (node pid $pid at ${cpu:-?}% CPU, $(( ${rss:-0} / 1024 )) MB; Mac load average ${load:-?}; attached: ${clients:-none listed}). Terminate the app on the other devices on this Metro (2026-12-04: that brought the marker back in 6 s); a marker that never arrives here is about the load, not your code."
  return 0
}
