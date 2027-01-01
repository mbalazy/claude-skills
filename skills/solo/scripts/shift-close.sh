#!/bin/bash
# Close a solo run: refuse while a task is still open, set the state file's
# heading to `## Status: closed <ts>` and log who closed it, record the shift's
# compactions and guard blocks (shift_counts.py), write its incidents to the project's solo journal
# (incidents.py), then remove the run's per-session marker and print
# how long it ran. (--stale leaves the
# heading `open`: a dead run is still one `/solo resume` continues.)
#
# usage: shift-close.sh <session-id>          close that run
#        shift-close.sh                       close the only marker (errors when several)
#        shift-close.sh --stale               remove every marker older than its MAX_HOURS + 2h
#        shift-close.sh <session-id> --force  close even with a task still open
#
# A task is open when the state file's Log has `task-start <id>` with no later
# `task-end <id>`: 6 of 58 tasks ended that way, and the retro then has no
# minutes and no outcome for them. --force closes anyway and writes the
# missing task-end line itself (parked, reason: shift-close --force; the sweep
# adds "swept", and logs "guard stale: <session-id>": incidents.py takes both as
# one event, the shift that stopped).
#
# SOLO_DIR overrides the directory of the markers and of runs.jsonl (tests).
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIR="${SOLO_DIR:-$HOME/.claude/solo}"
NOW=$(date +%s)
FORCE=0
STALE=0

# open_tasks <state-file> - print the ids started but never ended, in order.
open_tasks() {
  local state="$1"
  [ -f "$state" ] || return 0
  awk '
    /^- .* task-start [^ ]+/ { for (i=1;i<=NF;i++) if ($i=="task-start") { started[$(i+1)]=1; order[++n]=$(i+1) } }
    /^- .* task-end [^ ]+/   { for (i=1;i<=NF;i++) if ($i=="task-end")   { delete started[$(i+1)] } }
    END { for (i=1;i<=n;i++) if (order[i] in started) { print order[i]; delete started[order[i]] } }
  ' "$state"
}

close_one() {
  local m="$1"
  local started shift_id min state open n
  started=$(grep '^STARTED=' "$m" | cut -d= -f2 || echo "$NOW")
  shift_id=$(grep '^SHIFT_ID=' "$m" | cut -d= -f2 || echo "?")
  state=$(grep '^STATE_FILE=' "$m" | cut -d= -f2- || echo "")

  # A resumed shift: another marker (the session that picked it up) names the
  # same state file. The old session's marker just goes - the shift is not
  # over, so no open-task check, no counts, no closed heading.
  if [ -n "$state" ]; then
    for other in "$DIR"/*.active; do
      [ -f "$other" ] && [ "$other" != "$m" ] || continue
      # Only a marker opened LATER took the shift over; an older one is the dead
      # session's leftover and must not stop this close.
      if [ "$(grep '^STATE_FILE=' "$other" | cut -d= -f2-)" = "$state" ] \
         && [ "$(grep '^STARTED=' "$other" | cut -d= -f2)" -gt "${started:-0}" ]; then
        rm -f "$m"
        echo "marker of $shift_id removed; the shift goes on under $(basename "$other" .active)"
        return 0
      fi
    done
  fi
  if [ -n "$state" ] && [ -f "$state" ]; then
    local why="shift-close --force"
    if [ "$STALE" = "1" ] && grep -q '^## Status: open' "$state"; then
      why="$why, swept"
      "$SCRIPT_DIR/note.sh" "$state" "guard stale: $shift_id left the shift open" >/dev/null || true
    fi
    open=$(open_tasks "$state")
    if [ -n "$open" ]; then
      if [ "$FORCE" = "1" ]; then
        while IFS= read -r id; do
          [ -n "$id" ] || continue
          "$SCRIPT_DIR/note.sh" "$state" task-end "$id" parked "$why" >/dev/null
          echo "task-end written for open task: $id (parked, $why)"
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
      # shift_counts.py compares it with the session that was armed last.
      "$SCRIPT_DIR/note.sh" "$state" "guard off: $shift_id closed the shift" >/dev/null || true
    fi
    # The transcripts' counts, into the state file, also when 0. After the
    # heading: the closing stamp is the end of the window they are taken in.
    out=$("$SCRIPT_DIR/shift_counts.py" "$state" 2>&1 | tail -1)
    "$SCRIPT_DIR/state.py" "$state" append "Compactions noticed" "${out:-shift_counts.py failed}" || true
    # Before the run-log line, which counts what reached the journal.
    "$SCRIPT_DIR/incidents.py" "$state" "$shift_id" --write 2>&1 || echo "note: not every incident reached the journal; after a fix: $SCRIPT_DIR/incidents.py \"$state\" --write" >&2
  elif [ -n "$state" ]; then
    echo "note: STATE_FILE=$state from the marker does not exist - no open-task check, no counts" >&2
  fi

  min=$(( (NOW - ${started:-$NOW}) / 60 ))
  if [ -n "$state" ] && [ -f "$state" ]; then
    python3 "$(dirname "$0")/runlog.py" "$state" "$shift_id" || echo "note: run not recorded (runlog.py failed)" >&2
  fi
  rm -f "$m"
  if [ -n "$state" ]; then
    for other in "$DIR"/*.active; do
      [ -f "$other" ] || continue
      [ "$(grep '^STATE_FILE=' "$other" | cut -d= -f2-)" = "$state" ] && rm -f "$other" && echo "older marker of the same shift removed: $(basename "$other" .active)"
    done
  fi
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
  for m in "$DIR"/*.active; do
    [ -f "$m" ] || continue
    started=$(grep '^STARTED=' "$m" | cut -d= -f2 || echo 0)
    maxh=$(grep '^MAX_HOURS=' "$m" | cut -d= -f2 || echo 4)
    # A stale marker belongs to a session that is gone, so it is never held
    # back by an open task nobody can close any more: --stale closes as
    # --force does (the missing task-end lines get written, parked).
    if [ $(( NOW - started )) -gt $(( (maxh + 2) * 3600 )) ]; then
      FORCE=1; STALE=1; close_one "$m"; n=$((n+1))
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
