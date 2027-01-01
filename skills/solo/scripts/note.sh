#!/bin/bash
# Append one timestamped line to the state file's Log.
# The Log is the ONLY part of the state file this script touches; the other
# sections are edited with state.py.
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
# A task runs out of its budget once: a second `budget` incident of the same task is
# not stored, "already noted", exit 0.
# Its text comes on standard input: as shell arguments an apostrophe moved words
# into the wrong field, and a backtick ran.
#
# Any other note is stored as ONE line, a control character in it as a space: a
# quoted Log line after a newline would be read as a real one.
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
one_line() { printf '%s' "$*" | LC_ALL=C tr '\001-\037\177' ' '; }
TEXT=$(one_line "$@"); ONCE=""
case "${1:-}" in
  incident)
    shift
    TEXT=$("$(dirname "$0")/incidents.py" --format "$@") || exit 1
    [ "$2" != budget ] || ONCE="$1" ;;
  dead-sessions)
    LINE=$("$(dirname "$0")/incidents.py" --dead-sessions "$STATE") || exit 1
    [ -n "$LINE" ] || exit 0
    TEXT="${LINE//$'\n'/$'\n'- $TS }" ;;
  task-start)
    [ -n "${2:-}" ] || { echo "note.sh: task-start needs a task id" >&2; exit 1; }
    TEXT="task-start $(one_line "$2") epoch=$(date +%s)" ;;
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
# Under the lock: the worker and the session that runs the queue may both note it.
if [ -n "$ONCE" ] && "$(dirname "$0")/incidents.py" --has "$STATE" "$ONCE" budget; then
  echo "already noted"
  exit 0
fi
# Readers take the Log's own lines only, so a note goes to the end of that section,
# not of the file: a shift may have written a section of its own after it.
NEXT=$(awk '/^## Log([^A-Za-z0-9_]|$)/ && !log_at { log_at=NR; next }
            log_at && /^## / { print NR; exit }
            END { if (!log_at) print 0 }' "$STATE")
if [ -z "$NEXT" ]; then
  printf '%s\n' "- $TS $TEXT" >> "$STATE"
elif [ "$NEXT" = 0 ]; then
  printf '\n## Log\n%s\n' "- $TS $TEXT" >> "$STATE"
else
  { head -n $((NEXT - 1)) "$STATE"; printf '%s\n\n' "- $TS $TEXT"; tail -n "+$NEXT" "$STATE"; } > "$STATE.new"
  mv "$STATE.new" "$STATE"
fi
printf '%s\n' "- $TS $TEXT" | tail -1
