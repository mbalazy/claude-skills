#!/bin/bash
# Preflight for a shift: is THIS claude process launched so that no worker
# will stop on a prompt, and is the shift's guard in place? Workers inherit
# the session's permission mode and settings. Prints the auto-compact window,
# the mode, the guard and the permission situation; exit 1 = fix or relaunch
# before opening the shift (and before writing any task).
# usage: launch-check.sh [<repo-root>] [--workers]   (default: cwd; --workers also
#        checks that the solo-worker agent is installed, for /solo launch)
# Checks:
#  - the repo's shared .claude/settings.json `ask` rules: they prompt in EVERY
#    mode, bypass included, so a run in such a repo must be launched with
#    `--setting-sources user,local` (project settings skipped) and the shared
#    DENY list mirrored in .claude/settings.local.json so nothing gets weaker.
#  - the permission mode: bypass, or auto (flag, or the config dir's
#    defaultMode). Default mode stops every worker at its first prompt.
#  - the guard hook is registered in the config dir's settings.json and the
#    worker agent is installed there: without them a shift runs unguarded or
#    cannot start a worker.
WORKERS=0; REPO=""
for a in "$@"; do case "$a" in --workers) WORKERS=1 ;; *) REPO="$a" ;; esac; done
REPO="${REPO:-$PWD}"
HERE="$(cd "$(dirname "$0")" && pwd)"
rc=0
echo "window: $("$HERE/window.sh")"

# the claude process' args. A `claude --bg` session runs under the supervisor,
# whose process argv is `claude bg-spare --bg-spare <sock>` - the launch flags
# live in $CLAUDE_JOB_DIR/state.json `respawnFlags` instead (the cockpit's
# solo launcher, pm-cli-141). Otherwise the same process walk as window.sh.
p=$$; args=""
if [ -n "${CLAUDE_JOB_DIR:-}" ] && [ -f "$CLAUDE_JOB_DIR/state.json" ]; then
  args=$(python3 -c 'import json,sys
f=json.load(open(sys.argv[1])).get("respawnFlags") or []
print("claude " + " ".join(f) if isinstance(f, list) else "claude " + str(f))' "$CLAUDE_JOB_DIR/state.json" 2>/dev/null)
  [ -n "$args" ] && echo "process: background session (flags from $CLAUDE_JOB_DIR/state.json)"
fi
[ -z "$args" ] && for _ in 1 2 3 4 5 6 7 8; do
  a=$(ps -o args= -p "$p" 2>/dev/null) || break
  exe="${a%% *}"; rest="${a#* }"; second="${rest%% *}"
  case "$exe" in claude|*/claude) args="$a" ;; *node*) case "$second" in *claude*) args="$a" ;; esac ;; esac
  [ -n "$args" ] && break
  p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' '); [ -n "$p" ] && [ "$p" != "1" ] || break
done
[ -n "$args" ] || { echo "process: claude not found in the process chain (cannot check flags)"; args=""; }

# An organization's managed settings can disable bypass: Claude Code then
# starts the session in auto mode without an error, flag or no flag, so the
# flag alone proves nothing. The managed copy lives in the config dir.
CFG="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
NOBYPASS=$(python3 -c 'import json,sys
try: print(json.load(open(sys.argv[1])).get("permissions",{}).get("disableBypassPermissionsMode","") == "disable")
except Exception: print(False)' "$CFG/remote-settings.json" 2>/dev/null)
DEFMODE=$(python3 -c 'import json,sys
try: print(json.load(open(sys.argv[1])).get("permissions",{}).get("defaultMode",""))
except Exception: print("")' "$CFG/settings.json" 2>/dev/null)
MODEFLAG="--dangerously-skip-permissions"
case "$NOBYPASS:$args" in
  *--permission-mode[\ =]auto*)
    echo "mode: auto (chosen at launch)"; MODEFLAG="--permission-mode auto" ;;
  True:*)
    echo "mode: auto (managed settings in $CFG disable bypass; the bypass flag was ignored)"; MODEFLAG="--permission-mode auto" ;;
  *--dangerously-skip-permissions*|*--permission-mode[\ =]bypassPermissions*) echo "mode: bypass (ok)" ;;
  *)
    case "$DEFMODE" in
      auto) echo "mode: auto (defaultMode of $CFG/settings.json)"; MODEFLAG="--permission-mode auto" ;;
      bypassPermissions) echo "mode: bypass (defaultMode of $CFG/settings.json)" ;;
      *) echo "mode: NOT bypass and not auto - every worker would stop at its first prompt; relaunch with --dangerously-skip-permissions (or --permission-mode auto where bypass is disabled)"; rc=1 ;;
    esac ;;
esac

if grep -q 'solo/scripts/guard.py' "$CFG/settings.json" 2>/dev/null; then
  echo "guard: registered in $CFG/settings.json"
else
  echo "guard: NOT registered - $CFG/settings.json has no PreToolUse hook running solo/scripts/guard.py; the shift would run unguarded"; rc=1
fi
if [ "$WORKERS" = "0" ]; then
  :
elif [ -e "$CFG/agents/solo-worker.md" ]; then
  echo "worker: $CFG/agents/solo-worker.md"
else
  echo "worker: agent solo-worker is NOT installed in $CFG/agents - link <skill>/agents/solo-worker.md there"; rc=1
fi

SRC=$(printf '%s' "$args" | sed -nE 's/.*--setting-sources[ =]([^ ]+).*/\1/p')
SHARED="$REPO/.claude/settings.json"; LOCAL="$REPO/.claude/settings.local.json"
ASK=$(python3 -c 'import json,sys
try: print(len(json.load(open(sys.argv[1])).get("permissions",{}).get("ask",[])))
except Exception: print(0)' "$SHARED" 2>/dev/null)
if [ "${ASK:-0}" -gt 0 ]; then
  case ",$SRC," in
    *,project,*|",,")
      echo "permissions: $SHARED has $ASK ask rule(s) - they prompt in bypass too; this process loads project settings (--setting-sources=${SRC:-default})."
      echo "  relaunch: claude $MODEFLAG --autocompact 400k --setting-sources user,local"
      rc=1 ;;
    *)
      echo "permissions: project settings skipped (--setting-sources=$SRC); $ASK ask rule(s) in $SHARED will not prompt"
      python3 - "$SHARED" "$LOCAL" <<'PY' || rc=1
import json, sys
try: shared = json.load(open(sys.argv[1])).get("permissions", {}).get("deny", [])
except Exception: shared = []
try: local = json.load(open(sys.argv[2])).get("permissions", {}).get("deny", [])
except Exception: local = None
if local is None:
    print(f"  WARNING: no {sys.argv[2]} - the shared deny list is NOT in effect; mirror it there before the shift"); sys.exit(1)
missing = [d for d in shared if d not in local]
if missing:
    print(f"  WARNING: {len(missing)} shared deny rule(s) missing from settings.local.json: {missing[:5]} - regenerate the mirror"); sys.exit(1)
print(f"  deny mirror ok ({len(shared)} rules in settings.local.json)")
PY
      ;;
  esac
else
  echo "permissions: no ask rules in $SHARED (project settings may stay loaded)"
fi
[ "$rc" = "0" ] || echo "relaunching keeps this conversation when the new command also carries: --resume $(pm session-id 2>/dev/null || echo '<this session id>')"
exit $rc
