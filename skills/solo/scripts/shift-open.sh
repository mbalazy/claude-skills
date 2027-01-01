#!/bin/bash
# Open a shift: write the per-session marker the guard hook reads. Re-running it
# for the same session (a resume) restarts the shift clock and keeps the flags given.
# usage: shift-open.sh --project <slug> --shift <session-id> --state <state-file> --source <origin> [--workers] [--push] [--pr] [--max-hours H] [--base <branch>] [--budget MIN]
# --workers: the session coordinates and subagent workers do the tasks (/solo launch):
#            the guard then checks the workers' calls only
# --source: where the queue came from, one of solo-prep | conversation | pm | intake | mixed
#           (state.py set-source explains them); the first open writes it into the state
#           file's header, a resume needs no --source and cannot change it
# Every run adds "guard armed: <session-id>" to the state file's Log: the transcripts of
# a shift are read by these stamps (shift_counts.py), not by what a model remembers to note.
# --budget: the per-task budget tick.sh enforces (default 120; a queue of one gets the shift's ceiling minus the close, see SKILL.md)
# The shift id MUST be this session's id (`pm session-id`): the guard matches
# the marker against the session_id Claude Code passes to the hook.
set -euo pipefail
DIR="$HOME/.claude/solo"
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
# tick.sh and the stale sweep do integer shell arithmetic on both.
case "$MAX_HOURS$BUDGET" in *[!0-9]*) echo "--max-hours and --budget take whole numbers (got $MAX_HOURS, $BUDGET)" >&2; exit 1 ;; esac
# Before the marker: a wrong value stops the open with no guard left behind.
if [ -n "$SOURCE" ]; then
  "$(dirname "$0")/state.py" "$STATE" set-source "$SOURCE"
elif ! grep -qE '^source: *[a-z]' "$STATE" 2>/dev/null; then
  echo "WARNING: no --source and no source: line in $STATE - the run log will say 'unknown'" >&2
fi
mkdir -p "$DIR"
MARKER="$DIR/$SHIFT.active"
if [ -f "$MARKER" ]; then
  echo "WARNING: a marker for this session already exists - overwriting:" >&2
  cat "$MARKER" >&2
fi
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
STARTED=$(date +%s)
EOF
# After the marker: a resume is recognised by this line, so a run that armed nothing must not leave it.
"$(dirname "$0")/note.sh" "$STATE" "guard armed: $SHIFT" >/dev/null \
  || echo "WARNING: no 'guard armed' line in $STATE - its counts may say 'unknown'" >&2
echo "solo run open: $SHIFT project=$PROJECT push=$PUSH pr=$PR max_hours=$MAX_HOURS budget=${BUDGET}min marker=$MARKER"
OTHERS=$( { ls "$DIR"/*.active 2>/dev/null || true; } | { grep -v "$SHIFT.active" || true; } | wc -l | tr -d ' ')
[ "$OTHERS" = "0" ] || echo "note: $OTHERS other marker(s) in $DIR (other sessions' runs; they do not affect this one)"
