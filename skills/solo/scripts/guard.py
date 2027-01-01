#!/usr/bin/env python3
"""PreToolUse hook: the guard of a solo shift.

A shift's marker is ~/.claude/solo/<session-id>.active (shift-open.sh writes
it, shift-close.sh removes it). Claude Code passes the session's id on stdin
for every call, and adds `agent_id` only to calls made from inside a
subagent, at any depth. So:

  no marker for this session        -> the call passes
  marker without SCOPE              -> the session IS the shift: every call of
                                       it and of its subagents is checked
  marker with SCOPE=workers         -> the session coordinates (`/solo
                                       launch`): only calls carrying an
                                       agent_id are checked, the session's own
                                       pass, so it stays usable for the user

A marker older than MAX_HOURS + 2h is stale for a session that is the shift:
its calls pass with a warning (the shift is over and the user is back in that
session). Workers stay checked however old the marker is.

Bash and Monitor commands
  - git push                      unless the shift was opened with --push
  - force / delete / mirror push  always; a push whose destination is a base
                                  branch always
  - gh pr create, glab mr create  unless --pr
  - other writes of gh / glab     always (pr merge|close|comment|review|edit|
                                  ready, issue writes, release writes, gh api
                                  with a writing method)
  - git merge / pull / rebase ON a base branch (main, master, development,
    develop, dev, trunk, or the marker's BASE). On a task branch they pass:
    bringing the base in before verification is required.
  - git branch -d/-D/-f, git reset --hard, git clean, git stash drop/clear,
    git checkout -f, git switch -f/--discard-changes   always
  - git checkout [<rev>] [--] <paths> / git restore <paths> when those paths
    hold more than RESTORE_MAX_LINES uncommitted changed lines: restoring a
    file to revert a one-line control once threw away an afternoon of
    uncommitted edits in the same file. A one-line control still passes.
  - pm done, pm mv <id> done|archived, pm add
  pm MCP
  - pm_move_task / pm_update_task to done or archived, pm_add_task,
    pm_delete_task
  other MCP servers
  - blocked when the first verb in the tool's name is a write verb, wherever
    it stands (slack_send_message, API-update-page); a read verb first, or no
    known verb at all, passes: a read must never break a shift, and the
    worker's contract still forbids the write. Servers that drive a local
    runtime or read code are exempt (LOCAL_SERVERS).

A command is split into its simple commands with quotes respected, so words
inside a commit message or a note are never read as a command, while `$(...)`,
subshells, `bash -c "..."` and assignment prefixes are looked into.

`guard.py --explain <tool_name> [command]` prints the decision for one call
without a marker - use it when a new MCP server arrives.
"""
import json
import os
import re
import shlex
import subprocess
import sys
import time

MARKER_DIR = os.path.expanduser("~/.claude/solo")

LOCAL_SERVERS = ("playwright", "claude-in-chrome", "codegraph", "context7", "crawl4ai", "pm", "pm-vps")

READ_VERBS = {
    "get", "list", "search", "read", "fetch", "find", "query", "show", "describe", "check",
    "download", "whoami", "lookup", "view", "count", "history", "replies", "export", "analyze",
}
WRITE_VERBS = {
    "add", "create", "update", "delete", "remove", "transition", "assign", "post", "send",
    "upload", "edit", "move", "set", "reply", "link", "unlink", "publish", "archive", "close",
    "merge", "write", "put", "patch", "save", "submit", "apply", "invite", "notify", "comment",
    "react", "pin", "unpin", "schedule", "copy", "upsert", "append", "configure", "manage",
    "recover", "reorder", "replace", "mark", "rename", "share", "approve", "resolve",
}
# Names whose verb misleads: a POST that only searches, a "session" that only opens a viewer,
# an id lookup called "resolve".
MCP_READ_EXCEPTIONS = (r"(^|[-_])post[-_]search$", r"^create_session$", r"^resolve[-_]library")

BASE_BRANCHES = {"main", "master", "development", "develop", "dev", "trunk"}
RESTORE_MAX_LINES = 3
# A marker holds this much longer than its MAX_HOURS. shift-close.sh --stale has the same number.
STALE_GRACE_HOURS = 2

SHELLS = {"bash", "sh", "zsh", "fish", "dash"}
KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "time"}
WRAPPERS = {"timeout", "nice", "nohup", "env", "command", "builtin", "sudo", "xargs", "exec"}


# ---------------------------------------------------------------- marker

def parse_marker(path):
    flags = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                flags[k.strip()] = v.strip()
    return flags


def marker_for(session_id):
    """The marker of THIS session, or None."""
    if not session_id:
        return None
    own = os.path.join(MARKER_DIR, f"{session_id}.active")
    if not os.path.exists(own):
        return None
    flags = parse_marker(own)
    flags["_path"] = own
    return flags


def marker_stale(flags):
    try:
        return time.time() - int(flags["STARTED"]) > (float(flags.get("MAX_HOURS", 4)) + STALE_GRACE_HOURS) * 3600
    except (KeyError, ValueError):
        return False


def session_of(data):
    sid = data.get("session_id")
    if sid:
        return sid
    base = os.path.basename(data.get("transcript_path") or "")
    return base[:-6] if base.endswith(".jsonl") else None


# ---------------------------------------------------------------- shell

HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n(.*?)\n[ \t]*\2[ \t]*(?=\n|$)", re.S)


def drop_heredocs(command):
    """Remove heredoc bodies, except one fed to a shell (that body is a script)."""
    def repl(m):
        line_start = command.rfind("\n", 0, m.start()) + 1
        head = command[line_start:m.start()].strip().split()
        feeds_shell = bool(head) and os.path.basename(head[0]) in SHELLS
        return ("\n" + m.group(3) + "\n") if feeds_shell else "\n"
    return HEREDOC.sub(repl, command)


def segments(command):
    """The simple commands of a shell line. Splits on ; & | && || newlines, on
    subshell and group brackets and on command substitution, never inside
    single quotes, and inside double quotes only on `$(` and backticks."""
    command = drop_heredocs(command.replace("\\\n", " "))
    out, cur, quote, i, n = [], [], None, 0, len(command)

    def cut():
        s = "".join(cur).strip()
        if s:
            out.append(s)
        cur.clear()

    while i < n:
        c = command[i]
        if quote == "'":
            cur.append(c)
            if c == "'":
                quote = None
        elif c == "\\" and i + 1 < n:
            cur.append(command[i:i + 2])
            i += 1
        elif c == "`" or command.startswith("$(", i):
            cur.append(quote or "")          # close the open quote so each piece tokenizes
            cut()
            quote = None
            i += 1 if c == "$" else 0
        elif quote == '"':
            cur.append(c)
            if c == '"':
                quote = None
        elif c in "'\"":
            quote = c
            cur.append(c)
        elif c in ";&|\n(){}":
            cut()
        else:
            cur.append(c)
        i += 1
    cut()
    return out


def tokens_of(segment):
    """The words of one simple command, with keywords, assignments and wrappers removed."""
    try:
        toks = shlex.split(segment)
    except ValueError:
        toks = segment.split()
    while toks:
        head = os.path.basename(toks[0])
        if head in KEYWORDS or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]):
            toks.pop(0)
        elif head == "direnv" and len(toks) > 2 and toks[1] == "exec":
            toks = toks[3:]
        elif head in WRAPPERS:
            toks.pop(0)
            while toks and (toks[0].startswith("-") or "=" in toks[0] or re.match(r"^[0-9.]+[smhd]?$", toks[0])):
                takes_value = toks[0] in ("-u", "-C", "-s", "-k", "-n", "-I", "-P", "-L", "--signal", "--kill-after")
                toks.pop(0)
                if takes_value and toks:
                    toks.pop(0)
        else:
            break
    return toks


def git_subcommand(toks):
    """(subcommand, args, -C dir) of a git invocation, or (None, [], None)."""
    if not toks or os.path.basename(toks[0]) != "git":
        return None, [], None
    i, gdir = 1, None
    while i < len(toks) and toks[i].startswith("-"):
        if toks[i] == "-C" and i + 1 < len(toks):
            gdir = toks[i + 1]
            i += 2
        elif toks[i] in ("-c", "--git-dir", "--work-tree"):
            i += 2
        else:
            i += 1
    if i >= len(toks):
        return None, [], None
    return toks[i], toks[i + 1:], gdir


def git_out(d, *args):
    try:
        out = subprocess.run(["git", "-C", d, *args], capture_output=True, text=True, timeout=5)
    except Exception:
        return None
    return out.stdout if out.returncode == 0 else None


def target_dir(cwd, gdir):
    return gdir if gdir and os.path.isabs(gdir) else os.path.join(cwd or os.getcwd(), gdir or "")


def short_flag(args, letters):
    """True when a short option (single dash, possibly bundled) carries one of <letters>."""
    return any(re.match(rf"^-[A-Za-z]*[{letters}]", a) for a in args)


def restore_paths(sub, args, d):
    """Paths a worktree restore overwrites, [] when the call is not one."""
    if sub == "checkout":
        if "--" in args:
            return args[args.index("--") + 1:]
        plain = [a for a in args if not a.startswith("-")]
        # `git checkout <branch>` names no path; `git checkout . | file | <rev> file` does.
        return [a for a in plain
                if os.path.exists(os.path.join(d, a)) and git_out(d, "rev-parse", "--verify", "-q", f"refs/heads/{a}") is None]
    if sub != "restore":
        return []
    if "--staged" in args and not ({"--worktree", "-W"} & set(args)):
        return []
    paths, skip, dd = [], False, False
    for a in args:
        if dd:
            paths.append(a)
        elif a == "--":
            dd = True
        elif a in ("-s", "--source"):
            skip = True
        elif skip:
            skip = False
        elif not a.startswith("-"):
            paths.append(a)
    return paths


def uncommitted_lines(d, paths):
    """Changed lines (staged or not) under <paths> against HEAD, or None."""
    out = git_out(d, "diff", "HEAD", "--numstat", "--", *paths)
    if out is None:
        return None
    n = 0
    for line in out.splitlines():
        a, r = (line.split("\t") + ["", ""])[:2]
        n += (int(a) if a.isdigit() else 10 ** 6) + (int(r) if r.isdigit() else 0)   # binary = a lot
    return n


def push_destinations(args):
    """Branch names a push writes to, as far as its refspecs say."""
    refs = [a for a in args if not a.startswith("-")][1:]      # after the remote
    return {r.split(":")[-1].replace("refs/heads/", "") for r in refs}


def check_git(sub, args, seg, flags, state):
    d = target_dir(state["cwd"], state["gdir"])
    bases = BASE_BRANCHES | ({flags["BASE"]} if flags.get("BASE") else set())
    if sub == "push":
        if (short_flag(args, "fd") or any(a.startswith(("--force", "--delete", "--mirror", "--prune", "+")) for a in args)
                or any(re.match(r"^:\S+$", a) for a in args)):
            return f"force/delete push is never allowed on a solo shift: `{seg}`"
        if flags.get("PUSH") != "1":
            return f"git push is off for this shift (open it with --push to allow): `{seg}`"
        hit = push_destinations(args) & bases
        if hit:
            return f"pushing to the base branch ({', '.join(sorted(hit))}) is the user's job: `{seg}`"
    elif sub in ("switch", "checkout") and (short_flag(args, "f") or {"--force", "--discard-changes"} & set(args)):
        return f"git {sub} with force discards uncommitted work: `{seg}`"
    elif sub in ("merge", "pull", "rebase") and not ({"--abort", "--continue", "--skip"} & set(args)):
        branch = state["branch"] or (git_out(d, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
        if branch in bases:
            return f"git {sub} on the base branch ({branch}) is the user's job - branches stay separate: `{seg}`"
    elif sub == "branch" and (short_flag(args, "dDf") or {"--delete", "--force"} & set(args)):
        return f"deleting or force-moving a branch is never allowed on a solo shift: `{seg}`"
    elif sub == "reset" and "--hard" in args:
        return f"git reset --hard discards work; park the task instead: `{seg}`"
    elif sub == "clean":
        return f"git clean discards untracked work; delete files by name instead: `{seg}`"
    elif sub == "stash" and any(a in ("drop", "clear") for a in args):
        return f"git stash drop/clear discards work: `{seg}`"
    paths = restore_paths(sub, args, d)
    if paths:
        n = uncommitted_lines(d, paths)
        if n is not None and n > RESTORE_MAX_LINES:
            return (f"git {sub} would discard {n} uncommitted changed lines in those paths - every edit in "
                    f"them, not only the one you mean to revert. Commit the work first, or undo your change "
                    f"with an inverse edit: `{seg}`")
    elif sub in ("switch", "checkout"):
        plain = [a for a in args if not a.startswith("-")]
        if plain:
            state["branch"] = plain[0]      # also right for -c/-b: the new branch is named first
    return None


def drop_repo_flag(toks):
    out, skip = [], False
    for t in toks:
        if skip:
            skip = False
        elif t in ("-R", "--repo"):
            skip = True
        elif not t.startswith("--repo="):
            out.append(t)
    return out


def check_forge(head, toks, seg, flags):
    """gh and glab: writes to the forge."""
    t = drop_repo_flag(toks)
    kind, verb = (t[1], t[2]) if len(t) >= 3 else (t[1] if len(t) > 1 else "", "")
    pr_ok = flags.get("PR") == "1"
    if head == "gh" and kind == "api":
        rest = t[2:]
        method = next((rest[i + 1].upper() for i, a in enumerate(rest[:-1]) if a in ("-X", "--method")), None)
        method = method or next((a.split("=", 1)[1].upper() for a in rest if a.startswith("--method=")), None)
        fields = any(a in ("-f", "-F", "--field", "--raw-field", "--input") for a in rest)
        if (method and method != "GET") or (fields and not method and "graphql" not in rest):
            return f"gh api with a writing method writes an external system: `{seg}`"
        return None
    if kind in ("pr", "mr"):
        if verb == "create":
            return None if pr_ok else f"{head} {kind} create is off for this shift (open it with --pr to allow): `{seg}`"
        if verb in ("merge", "close", "comment", "note", "review", "edit", "update", "ready", "approve", "reopen", "delete"):
            return f"{head} {kind} {verb} is the user's call, never the shift's: `{seg}`"
    if kind in ("issue", "release") and verb in ("create", "comment", "note", "close", "edit", "update", "delete", "upload", "reopen"):
        return f"{head} {kind} {verb} writes an external system: `{seg}`"
    return None


def check_bash(command, flags, cwd=None, depth=0):
    state = {"cwd": cwd, "gdir": None, "branch": None}
    for seg in segments(command):
        toks = tokens_of(seg)
        if not toks:
            continue
        head = os.path.basename(toks[0])
        if head in SHELLS | {"eval"} and depth < 3:
            script = toks[toks.index("-c") + 1] if "-c" in toks[:-1] else (" ".join(toks[1:]) if head == "eval" else "")
            reason = check_bash(script, flags, state["cwd"], depth + 1) if script else None
            if reason:
                return reason
            continue
        if head == "cd" and len(toks) > 1:
            state["cwd"] = toks[1] if os.path.isabs(toks[1]) else os.path.join(state["cwd"] or os.getcwd(), toks[1])
            state["branch"] = None
            continue
        sub, args, state["gdir"] = git_subcommand(toks)
        if sub:
            reason = check_git(sub, args, seg, flags, state)
        elif head in ("gh", "glab"):
            reason = check_forge(head, toks, seg, flags)
        elif head == "pm" and len(toks) >= 2:
            verb = toks[1]
            reason = None
            if verb == "done" or (verb == "mv" and any(a.lower() in ("done", "archived") for a in toks[2:])):
                reason = f"closing a pm task is the user's decision (a merged PR closes a task): `{seg}`"
            elif verb == "add":
                reason = f"pm add is off during a shift - a finding goes to record.md, not to a new task: `{seg}`"
        else:
            reason = None
        if reason:
            return reason
    return None


# ---------------------------------------------------------------- MCP

def check_pm(tool, inp):
    if tool.endswith("__pm_add_task"):
        return "pm_add_task is off during a shift - a finding goes to record.md, not to a new task"
    if tool.endswith("__pm_delete_task"):
        return "pm_delete_task is off during a shift"
    for key in ("status", "new_status"):
        status = str(inp.get(key) or "").lower()
        if status in ("done", "archived"):
            return f"status {status} is the user's decision (a merged PR closes a task); leave it on doing/pushed"
    return None


def split_mcp(tool):
    m = re.match(r"^mcp__(.+?)__(.+)$", tool)
    return (m.group(1), m.group(2)) if m else (None, tool)


def words_of(name):
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return [w.lower() for w in re.split(r"[^A-Za-z0-9]+", spaced) if w]


def classify_mcp(tool):
    server, name = split_mcp(tool)
    if server is None:
        return "allow", "not an MCP tool"
    if any(server == s or server.startswith(s + "-") for s in LOCAL_SERVERS):
        return "allow", f"server {server} is local (runtime / code tool)"
    for pat in MCP_READ_EXCEPTIONS:
        if re.search(pat, name, re.I):
            return "allow", f"name matches the read exception {pat}"
    for w in words_of(name):
        if w in READ_VERBS:
            return "allow", f"first verb in the name is a read verb ('{w}')"
        if w in WRITE_VERBS:
            return "block", f"first verb in the name is a write verb ('{w}'): an external system would be written"
    return "allow", "no known verb in the name - passes; the shift's contract still forbids a write"


def decide(tool, inp, flags, cwd=None):
    if tool in ("Bash", "Monitor"):
        return check_bash(str(inp.get("command", "")), flags, cwd)
    server, _ = split_mcp(tool)
    if server in ("pm", "pm-vps") or (server and server.startswith("pm-")):
        return check_pm(tool, inp)
    if server:
        decision, rule = classify_mcp(tool)
        if decision == "block":
            return f"{tool}: {rule}"
    return None


def explain(argv):
    tool = argv[0]
    inp = {"command": " ".join(argv[1:])} if len(argv) > 1 else {}
    reason = decide(tool, inp, {"PUSH": "0", "PR": "0"}, os.getcwd())
    server, _ = split_mcp(tool)
    if reason:
        print(f"BLOCK  {tool}  -> {reason}")
    elif server and not server.startswith("pm"):
        print(f"ALLOW  {tool}  -> {classify_mcp(tool)[1]}")
    else:
        print(f"ALLOW  {tool}")
    return 0


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--explain":
        return explain(sys.argv[2:])
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    flags = marker_for(session_of(data))
    if flags is None:
        return 0
    workers_only = flags.get("SCOPE") == "workers"
    if workers_only and not data.get("agent_id"):
        return 0
    reason = decide(data.get("tool_name", ""), data.get("tool_input") or {}, flags, data.get("cwd"))
    if not reason:
        return 0
    if not workers_only and marker_stale(flags):
        sys.stderr.write(
            f"solo guard: marker {flags['_path']} is STALE (shift {flags.get('SHIFT_ID', '?')}, max "
            f"{flags.get('MAX_HOURS', '?')} h) - passing the call; run scripts/shift-close.sh to remove it.\n"
        )
        return 0
    sys.stderr.write(
        f"solo guard (shift {flags.get('SHIFT_ID', '?')}): BLOCKED - {reason}. "
        "Do not reach the same effect another way: note the blocked call in record.md and continue.\n"
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
