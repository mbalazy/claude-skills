#!/bin/bash
# Open a shift: write the per-session marker the guard hook reads. Re-running it
# for the same session (a resume) restarts the shift clock and keeps the flags given.
# usage: shift-open.sh --project <slug> --shift <session-id> --state <state-file> --source <origin> [--workers] [--push] [--pr] [--max-hours H] [--base <branch>] [--budget MIN]
# --workers: the session coordinates and subagent workers do the tasks (/solo launch):
#            the guard then checks the workers' calls only
# --source: where the queue came from, one of solo-prep | conversation | pm | intake | mixed
#           (state.py set-source explains them); only the first open of a state file writes
#           it into the header, over whatever stands there, and without the flag it is "unknown";
#           a resume needs no --source and cannot change it, and neither can the first event of a
#           shift whose Log already holds lines
# --state: one state file, one shift: a file whose shift was closed is refused, and nothing is
#          written; the marker and the events carry its absolute real path. The first open of a
#          file is refused too while it has no queue message (state.py <state-file> message)
# Every run adds an "armed" event to events.jsonl, next to the marker: shift_counts.py
# builds the shift's window from these, never from the state file. A session that armed
# the same state file before and never closed it is noted in the Log as an incident.
# SOLO_DIR overrides the directory of the marker and of events.jsonl (tests).
# --budget: the per-task budget tick.sh enforces (default 120; a queue of one gets the ceiling of the shift minus the close)
# The shift id MUST be this session's id (`pm session-id`): the guard matches
# the marker against the session_id Claude Code passes to the hook.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$SCRIPT_DIR/real-path.sh"
DIR="${SOLO_DIR:-$HOME/.claude/solo}"
PROJECT=""; SHIFT=""; STATE=""; PUSH=0; PR=0; MAX_HOURS=4; BASE=""; BUDGET=120; SCOPE=""; SOURCE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --project) PROJECT="$2"; shift 2 ;;
    --shift) SHIFT="$2"; shift 2 ;;
    --state) STATE="$2"; shift 2 ;;
    --source) SOURCE="$2"; shift 2 ;;
    --push) PUSH=1; shift ;;
    --workers) SCOPE=workers; shift ;;
    --pr) PR=1; PUSH=1; shift ;;
    --max-hours) MAX_HOURS="$2"; shift 2 ;;
    --base) BASE="$2"; shift 2 ;;
    --budget) BUDGET="$2"; shift 2 ;;
    *) echo "unknown arg: $1" >&2; exit 1 ;;
  esac
done
[ -n "$PROJECT" ] && [ -n "$SHIFT" ] && [ -n "$STATE" ] || { echo "need --project, --shift, --state" >&2; exit 1; }
STATE=$(real_path "$STATE")
# tick.sh and the stale sweep do integer shell arithmetic on both.
case "$MAX_HOURS$BUDGET" in *[!0-9]*) echo "--max-hours and --budget take whole numbers (got $MAX_HOURS, $BUDGET)" >&2; exit 1 ;; esac
# Before the marker: a wrong value stops the open with no guard left behind.
# The event log only serves counting, so nothing about it may stop the open.
OPENING=$("$SCRIPT_DIR/shift_counts.py" --opening "$STATE") || OPENING=late
if [ "$OPENING" = "closed" ]; then
  echo "shift-open: nothing opened - $STATE belongs to a closed shift: a new shift takes a new file name (...-$SHIFT-2.md, then -3)" >&2
  exit 1
fi
if [ "$OPENING" = "first" ]; then
  # Once the guard is on nobody goes back to tell the user what runs.
  if ! awk '/^## / { on = ($0 ~ /^## Message[ \t]*$/); next } on && NF { told = 1 } END { exit !told }' "$STATE" 2>/dev/null; then
    echo "shift-open: nothing opened - $STATE has no queue message: write it with state.py <state-file> message, send the user what that prints, then open again" >&2
    exit 1
  fi
  [ -n "$SOURCE" ] || echo "WARNING: no --source - the state file and the run log will say 'unknown'" >&2
  if [ -n "$SOURCE" ] || [ -f "$STATE" ]; then
    "$SCRIPT_DIR/state.py" "$STATE" set-source "${SOURCE:-unknown}"
  fi
fi
mkdir -p "$DIR"
MARKER="$DIR/$SHIFT.active"
if [ -f "$MARKER" ]; then
  echo "WARNING: a marker for this session already exists - overwriting:" >&2
  cat "$MARKER" >&2
fi
EPOCH=$(date +%s)
cat > "$MARKER" <<EOF
# solo guard marker (per session) - remove with shift-close.sh $SHIFT
SHIFT_ID=$SHIFT
PROJECT=$PROJECT
STATE_FILE=$STATE
PUSH=$PUSH
PR=$PR
MAX_HOURS=$MAX_HOURS
BASE=$BASE
BUDGET=$BUDGET
SCOPE=$SCOPE
STARTED=$EPOCH
EOF
"$SCRIPT_DIR/shift_counts.py" --armed "$STATE" "$SHIFT" "$EPOCH" "$MAX_HOURS" \
  || echo "WARNING: no event written - this shift's compactions, guard blocks and tokens will be missing or wrong" >&2
if [ -f "$STATE" ]; then
  "$SCRIPT_DIR/note.sh" "$STATE" dead-sessions || echo "WARNING: the session that died before this one was not noted" >&2
fi
echo "solo run open: $SHIFT project=$PROJECT push=$PUSH pr=$PR max_hours=$MAX_HOURS budget=${BUDGET}min marker=$MARKER"
OTHERS=$( { ls "$DIR"/*.active 2>/dev/null || true; } | { grep -v "$SHIFT.active" || true; } | wc -l | tr -d ' ')
[ "$OTHERS" = "0" ] || echo "note: $OTHERS other marker(s) in $DIR (other sessions' runs; they do not affect this one)"
