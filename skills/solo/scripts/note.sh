#!/bin/bash
# Append one timestamped line to the state file's Log (the last section).
# The Log is the ONLY part of the state file this script touches; the sections
# above it are edited with state.py.
#
# usage: note.sh <state-file> <text...>
#        note.sh <state-file> task-start <task-id>
#        note.sh <state-file> task-end <task-id> <done|parked> <detail...>
#        note.sh <state-file> dead-sessions     (shift-open.sh, shift-close.sh --stale)
# An incident, typed exactly so: no interpreter in front, nothing indented. Only in
# that form does the guard take the text as data and not as commands.
#
# note.sh <state-file> incident <task-id> <kind> <minutes lost> <<'EOF'
# symptom: what it looked like before you knew the cause
# assumed: what you wrongly concluded (optional line)
# cause: the verified cause (optional line)
# EOF
#
# An incident is written the moment it happens and gets its id here; the close
# turns these lines into journal entries. `dead-sessions` writes one for each
# arming of the guard that no close ended and that has none yet.
# incidents.py holds the format and the kinds, and a call that does not fit is
# refused here, while its author can still fix it.
# Its text comes on standard input: as shell arguments an apostrophe moved words
# into the wrong field, and a backtick ran.
#
# task-start / task-end and their arguments are SEPARATE shell arguments:
#   note.sh "$ST" task-start vega-1            <- right
#   note.sh "$ST" "task-start vega-1"          <- wrong, refused below
# Quoted as one argument, task-start looks like ordinary text and the epoch
# stamp tick.sh reads is never written (solo journal 20260911-1cca).
set -euo pipefail
STATE="$1"; shift
[ -f "$STATE" ] || { echo "no state file: $STATE" >&2; exit 1; }
case "${1:-}" in
  "task-start "*|"task-end "*|"incident "*)
    echo "note.sh: '$1' is ONE argument - split it:" >&2
    echo "  note.sh \"\$ST\" ${1%% *} ${1#* }" >&2
    echo "  (as one argument the epoch stamp is not written and tick.sh has no clock)" >&2
    exit 1 ;;
esac
TS=$(date '+%Y-%m-%d %H:%M')
case "${1:-}" in
  incident)
    shift
    LINE=$("$(dirname "$0")/incidents.py" --format "$@") || exit 1
    set -- "$LINE" ;;
  dead-sessions)
    LINE=$("$(dirname "$0")/incidents.py" --dead-sessions "$STATE") || exit 1
    [ -n "$LINE" ] || exit 0
    set -- "${LINE//$'\n'/$'\n'- $TS }" ;;
esac
# state.py rewrites the whole file; without this lock an append that lands
# between its read and its replace is lost (two writers: the session that runs
# the queue and its worker). A lock nobody gives back in 5 s is a dead writer's; one
# that cannot be had after that is a folder nobody can write, and waiting hangs a shift.
LOCK="$STATE.lock"; SECONDS=0; TAKEN=0
until mkdir "$LOCK" 2>/dev/null; do
  [ "$SECONDS" -lt 5 ] || [ "$TAKEN" = 1 ] || { TAKEN=1; rmdir "$LOCK" 2>/dev/null || true; }
  [ "$SECONDS" -lt 10 ] || { echo "note.sh: nothing noted - no lock on $STATE: $LOCK cannot be made" >&2; exit 1; }
  sleep 0.05
done
trap 'rmdir "$LOCK" 2>/dev/null' EXIT
if [ "${1:-}" = "task-start" ]; then
  [ -n "${2:-}" ] || { echo "note.sh: task-start needs a task id" >&2; exit 1; }
  echo "- $TS task-start $2 epoch=$(date +%s)" >> "$STATE"
else
  printf '%s\n' "- $TS $*" >> "$STATE"
fi
tail -1 "$STATE"
