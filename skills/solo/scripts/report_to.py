#!/usr/bin/env python3
"""report_to.py - which Claude Code session does the acceptance of a shift.

usage: report_to.py line [<session-name> | <session-id>]
       report_to.py resolve <state-file>
       report_to.py resolve --value "<value of a report-to line>"

  line      prints the `report-to:` line for a tracker's Spec: this session, or
            the live session with that name or id. solo-prep writes it.
  resolve   reads `report-to:` from the state file's header and prints ONE line:
              send: <current name>   (pid, cwd, tmux pane or Tern session:tab)
              skip: <reason>
            Exit 0 for both, 1 when the line is malformed or the file is missing.

The line is `report-to: <session-id> <name>`, or `report-to: off`.

Both the id and the name are kept because either one can change under a running
queue: an unnamed session gets its name from Claude Code and the user can
/rename it later (the id still finds it), and `claude --resume` gives the same
conversation a new id (the name still finds it). The id is tried first.

Sessions are read from <config-dir>/sessions/<pid>.json, the files Claude Code
keeps for its running sessions. SOLO_SESSIONS_GLOB overrides the path (tests).
"""
import glob
import json
import os
import re
import subprocess
import sys

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def die(msg):
    print(f"report_to.py: {msg}", file=sys.stderr)
    sys.exit(1)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


TERN = os.environ.get("TERN_EXE") or "/Applications/Tern.app/Contents/MacOS/tern"
_TERN_BLOCKS = None


def tern_pane(pid):
    """The Tern block a process runs in. Claude Code records a tmux pane in its session file and
    nothing for Tern, so the block comes from the process's own environment (TERN_PANE)."""
    try:
        env = subprocess.run(["ps", "eww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return None
    m = re.search(r"\sTERN_PANE=(\d+)", env)
    return m.group(1) if m else None


def tern_where(pane):
    """`session:tab` of a Tern block, or None."""
    global _TERN_BLOCKS
    if not pane:
        return None
    if _TERN_BLOCKS is None:
        _TERN_BLOCKS = {}
        try:
            ls = json.loads(subprocess.run([TERN, "ls", "--json"], capture_output=True, text=True, timeout=10).stdout)
            for s in ls.get("sessions", []):
                for t in s.get("tabs", []):
                    for b in t.get("blocks", []):
                        _TERN_BLOCKS[str(b.get("id"))] = f"{s.get('name')}:{t.get('number')}"
        except Exception:
            pass
    return _TERN_BLOCKS.get(str(pane))


def where(s, pid):
    """Where the user finds the session: `tmux <pane>`, `tern <session:tab>` or `-`."""
    if s.get("tmux"):
        return f"tmux {s['tmux']}"
    spot = tern_where(tern_pane(pid))
    return f"tern {spot}" if spot else "-"


def live_sessions():
    pattern = os.environ.get("SOLO_SESSIONS_GLOB")
    patterns = [pattern] if pattern else [os.path.expanduser("~/.claude*/sessions/*.json")]
    if not pattern and os.environ.get("CLAUDE_CONFIG_DIR"):
        patterns.append(os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "sessions", "*.json"))
    out, seen = [], set()
    for path in sorted({p for pat in patterns for p in glob.glob(pat)}):
        try:
            with open(path, encoding="utf-8") as fh:
                s = json.load(fh)
            pid = int(s["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if pid not in seen and s.get("sessionId") and alive(pid):
            seen.add(pid)
            out.append(s)
    return out


def own_session(sessions):
    """The session whose process is an ancestor of this one."""
    by_pid = {int(s["pid"]): s for s in sessions}
    pid = os.getpid()
    for _ in range(30):
        if pid in by_pid:
            return by_pid[pid]
        try:
            out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)],
                                 capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return None
        if not out.isdigit() or int(out) <= 1:
            return None
        pid = int(out)
    return None


def named(sessions, name):
    return [s for s in sessions if s.get("name") == name]


def cmd_line(argv):
    sessions = live_sessions()
    if argv:
        name = " ".join(argv).strip()
        # A session id works too, and is unique
        # where a name may not be.
        hits = ([x for x in sessions if x["sessionId"] == name] if re.fullmatch(UUID, name)
                else named(sessions, name))
        if len(hits) != 1:
            names = ", ".join(sorted(s.get("name") or "?" for s in sessions)) or "none"
            die(f"{len(hits)} running sessions are named or have the id '{name}' (running: {names})")
        s = hits[0]
    else:
        s = own_session(sessions)
        if not s:
            die("this process does not belong to a running Claude Code session - "
                "name the session that does the acceptance, or write `report-to: off`")
    print(f"report-to: {s['sessionId']} {s.get('name') or 'unnamed'}")


def header_value(path):
    if not os.path.isfile(path):
        die(f"no state file: {path}")
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("## ") and not line.lower().startswith("## status"):
                break
            if line.startswith("report-to:"):
                return line.split(":", 1)[1].strip()
    return None


def cmd_resolve(argv):
    if len(argv) == 2 and argv[0] == "--value":
        value = argv[1].strip()
    elif len(argv) == 1:
        value = header_value(argv[0])
    else:
        die("resolve needs <state-file> or --value \"<value>\"")
    if value is None:
        print("skip: the state file has no report-to line")
        return
    if re.match(r"off\b", value):
        print("skip: off")
        return
    m = re.match(rf"({UUID})\s+(\S.*)$", value)
    if not m:
        die(f"malformed report-to value '{value}' - expected `<session-id> <name>` or `off`")
    sid, name = m.group(1), m.group(2).strip()
    sessions = live_sessions()
    hits = [s for s in sessions if s["sessionId"] == sid] or named(sessions, name)
    if not hits:
        print(f"skip: session '{name}' is not running")
        return
    if len(hits) > 1:
        print(f"skip: {len(hits)} running sessions are named '{name}' and none has the id {sid}")
        return
    s, own = hits[0], own_session(sessions)
    if own and own["pid"] == s["pid"]:
        print("skip: this session is the one that does the acceptance")
        return
    print(f"send: {s.get('name') or name}   (pid {s['pid']}, cwd {s.get('cwd', '?')}, {where(s, s['pid'])})")


def main(argv):
    commands = {"line": cmd_line, "resolve": cmd_resolve}
    if not argv or argv[0] not in commands:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        sys.exit(2)
    commands[argv[0]](argv[1:])


if __name__ == "__main__":
    main(sys.argv[1:])
