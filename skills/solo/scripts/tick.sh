#!/bin/bash
# Print the time spent on the current task and on the whole run; exit 1 when
# either budget is over. Call it at the top of every step - the model has no
# clock, this is it.
# usage: tick.sh <state-file> [task-budget-min]
# The budget is the shift's, BUDGET= from the run's marker, else 120. A task may have less, never more.
# The run's marker is the one naming this state file (resume-safe), else the one
# named by the state file's <date>-<session-id>.md.
# SOLO_DIR overrides the directory of the markers, as in shift-open.sh.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$SCRIPT_DIR/real-path.sh"
STATE=$(real_path "$1"); OWN="${2:-}"; BUDGET=""
DIR="${SOLO_DIR:-$HOME/.claude/solo}"
# The marker: the newest one whose STATE_FILE is this state file (a resumed
# shift runs under a NEW session id, so the file name's id may be the old one).
MARKER=$(grep -l "^STATE_FILE=$STATE\$" "$DIR"/*.active 2>/dev/null | xargs -I{} stat -f '%m {}' {} 2>/dev/null | sort -n | tail -1 | cut -d' ' -f2- || true)
if [ -z "$MARKER" ]; then
  SHIFT=$(basename "$STATE" .md | sed -E 's/^[0-9]{4}-[0-9]{2}-[0-9]{2}-//')
  MARKER="$DIR/$SHIFT.active"
fi
[ ! -f "$MARKER" ] || BUDGET=$(grep "^BUDGET=" "$MARKER" | cut -d= -f2 || true)
BUDGET="${BUDGET:-120}"
case "$OWN" in
  ""|*[!0-9]*|???????*) ;;
  *) if [ "$OWN" -lt "$BUDGET" ]; then BUDGET=$OWN; fi ;;
esac
NOW=$(date +%s)
OVER=0
LINE=$("$SCRIPT_DIR/state.py" "$STATE" log | awk -F'\t' '
  { split($3, arg, " ") }
  $2=="task-start" && $3 ~ /^[^ ]+ epoch=[0-9]+/ { last=$3; id=arg[1] }
  # an ended task has no clock: between tasks and at the close it would only grow
  $2=="task-end" && arg[1]==id { last="" }
  END { print last }' || true)
if [ -n "$LINE" ]; then
  TASK=${LINE%% *}
  EPOCH=$(echo "${LINE#* epoch=}" | sed -E 's/^([0-9]+).*/\1/')
  MIN=$(( (NOW - EPOCH) / 60 ))
  if [ "$MIN" -ge "$BUDGET" ]; then
    echo "TASK $TASK: ${MIN} min - OVER BUDGET (${BUDGET}); commit what is green, park it, move on"; OVER=1
    echo "note what ate the time: note.sh $STATE incident $TASK budget <minutes lost> (its text: prompts/task.md step 1)"
  else
    echo "task $TASK: ${MIN} min of ${BUDGET}"
  fi
else
  echo "no task is running in $STATE (starting one: note.sh <state> task-start <id>)"
fi
if [ -f "$MARKER" ]; then
  STARTED=$(grep '^STARTED=' "$MARKER" | cut -d= -f2)
  MAXH=$(grep '^MAX_HOURS=' "$MARKER" | cut -d= -f2)
  SMIN=$(( (NOW - STARTED) / 60 ))
  if [ "$SMIN" -ge $(( MAXH * 60 )) ]; then
    echo "RUN: ${SMIN} min - OVER --max-hours ${MAXH}; finish this step, write state, report"; OVER=1
  else
    echo "run: ${SMIN} min of $(( MAXH * 60 ))"
  fi
else
  echo "no marker for $STATE (guard off?)"
fi
exit $OVER
