#!/bin/bash
# Copy a screenshot into the folder the user looks through after the shift.
#
# usage: shot.sh <state-file> <ticket-key> <what-it-shows> <image-file>
#        shot.sh --count <state-file>
#        shot.sh --dir <project-slug> <first-queue-id>   print the default folder
#
# The folder is the `shots:` line of the state file's header; `off` there (or
# no line) makes a copy a no-op with exit 0, so callers need no condition.
# Name: <HHMM>-<ticket-key>-<what-it-shows>.<ext>, never overwritten.
# PM_DATA_DIR overrides ~/.claude/pm.
set -euo pipefail

if [ "${1:-}" = "--dir" ]; then
  [ $# -eq 3 ] || { echo "usage: shot.sh --dir <project-slug> <first-queue-id>" >&2; exit 2; }
  # several repos of one client share a `group` in pm: one client, one folder
  group=$(sed -nE "s/^group:[[:space:]]*[\"']?([A-Za-z0-9._-]+).*/\1/p" \
    "${PM_DATA_DIR:-$HOME/.claude/pm}/$2/project.yaml" 2>/dev/null | head -1 || true)
  echo "$HOME/Documents/${group:-$2}/solo-$(date +%F)/$3"
  exit 0
fi

COUNT=0
[ "${1:-}" = "--count" ] && { COUNT=1; shift; }
STATE="${1:-}"
[ -f "$STATE" ] || { echo "shot.sh: no state file: $STATE" >&2; exit 1; }
DIR=$(sed -nE 's/^shots:[[:space:]]*(.*[^[:space:]])[[:space:]]*$/\1/p' "$STATE" | head -1)
case "$DIR" in "~/"*) DIR="$HOME/${DIR#\~/}" ;; esac
case "$DIR" in
  ""|off|off\ *) echo "shots: off"; exit 0 ;;
  /*) ;;
  *) echo "shot.sh: shots: is not an absolute path: $DIR" >&2; exit 1 ;;
esac
count() { find "$DIR" -type f 2>/dev/null | wc -l | tr -d ' '; }
if [ "$COUNT" = 1 ]; then echo "$(count) in $DIR"; exit 0; fi

[ $# -eq 4 ] || { echo "usage: shot.sh <state-file> <ticket-key> <what-it-shows> <image-file>" >&2; exit 2; }
SRC="$4"
[ -s "$SRC" ] || { echo "shot.sh: no image (or an empty one): $SRC" >&2; exit 1; }
clean() { printf '%s' "$1" | tr -cs 'A-Za-z0-9._-' '-' | sed -E 's/^-+//; s/-+$//'; }
BASE="$(date +%H%M)-$(clean "$2")-$(clean "$3")"
EXT="${SRC##*.}"; case "$EXT" in */*|"$SRC") EXT=png ;; esac
mkdir -p "$DIR"
OUT="$DIR/$BASE.$EXT"; n=2
while [ -e "$OUT" ]; do OUT="$DIR/$BASE-$n.$EXT"; n=$((n+1)); done
cp "$SRC" "$OUT"
echo "$OUT ($(count) in the folder)"
