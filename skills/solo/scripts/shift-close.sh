#!/bin/bash
# Close a solo run: refuse while a task is still open, set the state file's
# heading to `## Status: closed <ts>`, hand over to `runlog.py --close` (the
# shift's compactions and guard blocks, its incidents, its run-log line), then
# remove the run's per-session marker and print how long it ran. (--stale leaves
# the heading `open`: a dead run is still one `/solo resume` continues.)
#
# usage: shift-close.sh <session-id>          close that run
#        shift-close.sh                       close the only marker (errors when several)
#        shift-close.sh --stale               remove every marker older than its MAX_HOURS + 2h
#        shift-close.sh <session-id> --force  close even with a task still open
#
# A task is open when the state file's Log has `task-start <id>` with no later
# `task-end <id>`: 6 of 58 tasks ended that way, and the retro then has no
# minutes and no outcome for them. --force closes anyway and writes the
# missing task-end line itself (parked, reason: shift-close --force). The sweep
# does the same, and notes the dead session in the Log as an incident.
#
# Two sweeps may start together (two sessions opening a shift): each marker is
# renamed to <marker>.<pid of the sweep> before anything is done for it, and who
# cannot rename it leaves it alone. One whose sweep died half way is taken over.
#
# Every marker that goes leaves an "off" event in events.jsonl, where
# shift_counts.py finds the end of the shift's window.
#
# SOLO_DIR overrides the directory of the markers, runs.jsonl and events.jsonl (tests).
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$SCRIPT_DIR/real-path.sh"
DIR="${SOLO_DIR:-$HOME/.claude/solo}"
NOW=$(date +%s)
FORCE=0
STALE=0

# open_tasks <state-file> - print the ids started but never ended, in order.
open_tasks() {
  local state="$1"
  [ -f "$state" ] || return 0
  "$SCRIPT_DIR/state.py" "$state" log | awk -F'\t' '
    { split($3, arg, " "); id=arg[1] }
    id=="" { next }
    $2=="task-start" { started[id]=1; order[++n]=id }
    $2=="task-end"   { delete started[id] }
    END { for (i=1;i<=n;i++) if (order[i] in started) { print order[i]; delete started[order[i]] } }
  '
}

# state_of <marker> - the state file it names.
state_of() { real_path "$(grep '^STATE_FILE=' "$1" | cut -d= -f2-)"; }

# guard_off <state-file> <session-id> - before the marker goes, so a crash in between leaves both.
guard_off() {
  local how=close
  if [ "$STALE" = "1" ]; then how=stale; elif [ "$FORCE" = "1" ]; then how=force; fi
  "$SCRIPT_DIR/shift_counts.py" --off "$1" "$2" "$how" || echo "WARNING: no event written for $2 - the numbers of its shift will be wrong" >&2
}

# taken_by_the_living <marker> - a sweep that still runs has it.
taken_by_the_living() {
  case "$1" in *.active) return 1 ;; esac
  kill -0 "${1##*.}" 2>/dev/null
}

close_one() {
  local m="$1"
  local started shift_id min state open n
  started=$(grep '^STARTED=' "$m" | cut -d= -f2 || echo "$NOW")
  shift_id=$(grep '^SHIFT_ID=' "$m" | cut -d= -f2 || echo "?")
  state=$(state_of "$m")

  # A resumed shift: another marker (the session that picked it up) names the
  # same state file. The old session's marker just goes - the shift is not
  # over, so no open-task check, no counts, no closed heading.
  if [ -n "$state" ]; then
    for other in "$DIR"/*.active "$DIR"/*.active.[0-9]*; do
      [ -f "$other" ] && [ "$other" != "$m" ] || continue
      # Only a marker opened LATER took the shift over; an older one is the dead
      # session's leftover and must not stop this close.
      if [ "$(state_of "$other")" = "$state" ] \
         && [ "$(grep '^STARTED=' "$other" | cut -d= -f2)" -gt "${started:-0}" ]; then
        guard_off "$state" "$shift_id"
        rm -f "$m"
        echo "marker of $shift_id removed; the shift goes on under $(basename "${other%.active*}")"
        return 0
      fi
    done
  fi
  if [ -n "$state" ] && [ -f "$state" ]; then
    local why="shift-close --force"
    if ! open=$(open_tasks "$state"); then
      echo "shift-close: the Log of $state cannot be read, so nothing says which tasks are open" >&2
      [ "$FORCE" = "1" ] || { echo "shift-close: $shift_id NOT closed, marker kept" >&2; return 1; }
    fi
    if [ -n "$open" ]; then
      if [ "$FORCE" = "1" ]; then
        while IFS= read -r id; do
          [ -n "$id" ] || continue
          if "$SCRIPT_DIR/note.sh" "$state" task-end "$id" parked "$why" >/dev/null; then
            echo "task-end written for open task: $id (parked, $why)"
          else
            echo "WARNING: no task-end written for open task: $id" >&2
          fi
        done <<< "$open"
      else
        while IFS= read -r id; do
          [ -n "$id" ] || continue
          echo "open task: $id" >&2
        done <<< "$open"
        echo "shift-close: $shift_id NOT closed, marker kept - write task-end for each id above (scripts/note.sh \"$state\" task-end <id> <done|parked> <one line>) or re-run with --force" >&2
        return 1
      fi
    fi
    guard_off "$state" "$shift_id"
    if [ "$STALE" = "1" ]; then
      "$SCRIPT_DIR/note.sh" "$state" dead-sessions || echo "WARNING: the dead session of $shift_id was not noted" >&2
    fi
    # The heading is what `resume` and pm read as "this shift is
    # over"; nothing else wrote it, so finished shifts stayed `open` for good.
    if [ "$STALE" = "0" ]; then
      python3 - "$state" "$(date '+%Y-%m-%d %H:%M')" <<'PY' || true
import re, sys
path, ts = sys.argv[1], sys.argv[2]
text = open(path, encoding="utf-8").read()
# The open stamp is kept: without it nothing says how long the shift ran.
new, n = re.subn(r"(?m)^## Status: open[ \t]*(.*)$",
                 lambda m: f"## Status: closed {ts}" + (f" (opened {m.group(1).strip()})" if m.group(1).strip() else ""),
                 text, count=1)
if n:
    open(path, "w", encoding="utf-8").write(new)
PY
    fi
  else
    echo "note: STATE_FILE=$state from the marker does not exist - no open-task check, no counts" >&2
    guard_off "$state" "$shift_id"
  fi

  # Before the row: it is built from the events, and every later reader sees these.
  if [ -n "$state" ]; then
    for other in "$DIR"/*.active; do
      [ -f "$other" ] && [ "$other" != "$m" ] && [ "$(state_of "$other")" = "$state" ] || continue
      guard_off "$state" "$(basename "$other" .active)"
      rm -f "$other" && echo "older marker of the same shift removed: $(basename "$other" .active)"
    done
  fi

  min=$(( (NOW - ${started:-$NOW}) / 60 ))
  if [ -n "$state" ] && [ -f "$state" ]; then
    "$SCRIPT_DIR/runlog.py" --close "$state" "$shift_id" || echo "note: run not recorded (runlog.py failed)" >&2
  fi
  rm -f "$m"
  echo "solo run closed: $shift_id after ${min} min; guard is off for that session"
}

ARGS=()
for a in "$@"; do
  case "$a" in
    --force) FORCE=1 ;;
    *) ARGS+=("$a") ;;
  esac
done
set -- ${ARGS+"${ARGS[@]}"}

if [ "${1:-}" = "--stale" ]; then
  n=0
  for m in "$DIR"/*.active "$DIR"/*.active.[0-9]*; do
    [ -f "$m" ] && ! taken_by_the_living "$m" || continue
    started=$(grep '^STARTED=' "$m" 2>/dev/null | cut -d= -f2 || echo 0)
    maxh=$(grep '^MAX_HOURS=' "$m" 2>/dev/null | cut -d= -f2 || echo 4)
    # A stale marker belongs to a session that is gone, so it is never held
    # back by an open task nobody can close any more: --stale closes as
    # --force does (the missing task-end lines get written, parked).
    if [ $(( NOW - started )) -gt $(( (maxh + 2) * 3600 )) ]; then
      mine="${m%.active*}.active.$$"
      mv "$m" "$mine" 2>/dev/null || continue
      FORCE=1; STALE=1; close_one "$mine"; n=$((n+1))
    fi
  done
  echo "stale markers removed: $n"; exit 0
fi
if [ -n "${1:-}" ]; then
  M="$DIR/$1.active"
  if [ -f "$M" ]; then close_one "$M"; exit $?; fi
  echo "no marker for $1"; exit 0
fi
set -- "$DIR"/*.active
if [ ! -f "${1:-}" ]; then echo "no open solo run (no marker in $DIR)"; exit 0; fi
if [ $# -gt 1 ]; then echo "several markers - name the session id:" >&2; ls "$DIR"/*.active >&2; exit 1; fi
close_one "$1"
