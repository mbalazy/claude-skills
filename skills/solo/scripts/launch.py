#!/usr/bin/env python3
"""launch.py - start a /solo shift as a BACKGROUND Claude Code session from another session.

usage: launch.py [--project <slug> | --repo <path>] [--model <m>] [--name <n>]
                 [--dry-run] <what /solo takes: queue and flags ...>
       launch.py status <id>

The session that calls this stays free: the shift runs under Claude Code's own
supervisor (`claude --bg`), survives the caller closing, and reports back to
the caller when it ends (`--report-to <caller's session id>` is added unless
the arguments already carry a `--report-to`, or the caller is no Claude Code
session - then the tracker's `report-to:` line decides, as without a flag).

The argv is the launcher rule of SKILL.md "Launch" plus what a background
session needs: --dangerously-skip-permissions (--permission-mode auto when the
config dir's managed settings disable bypass) --autocompact 400k,
--settings '{"worktree":{"bgIsolation":"none"}}' (without it a bg session
blocks Edit/Write until it moves into a worktree; solo works in the checkout),
--setting-sources user,local when the repo's shared settings carry `ask` rules.
The same rule lives in pm-cli internal/solo (the cockpit's launcher); change
both or neither.

Refuses (exit 1, nothing started) what the skill's Step 0 would stop on with
nobody watching: not a git checkout, a dirty tree, `ask` rules without a full
deny mirror in .claude/settings.local.json, a shift RUNNING in the same
checkout (an open state file with a live guard marker; an open one nobody
closed is a warning), no solo skill under the config dir.

`status <id>` prints the supervisor's state of the session and the shift's
state file once Step 0 wrote it. Exit 0 = found, 1 = no such session.

A checkout with an .envrc at or above it is started through `direnv exec`, so
the shift sees the variables an interactive session there would (a slot's
ports, a client directory's GH_TOKEN).

Tests: SOLO_DIRENV_BIN replaces direnv, SOLO_CLAUDE_BIN the claude binary, SOLO_LAUNCH_PROMPT the
prompt, PM_DATA_DIR the pm root, SOLO_SESSIONS_GLOB the session files.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import report_to  # noqa: E402

BG_SETTINGS = '{"worktree":{"bgIsolation":"none"}}'
BG_TIMEOUT = 45
BACKGROUNDED = re.compile(r"backgrounded\s+·\s+([A-Za-z0-9._-]+)")
OWN_FLAGS = {"--project": 1, "--repo": 1, "--model": 1, "--name": 1, "--dry-run": 0}


def die(msg):
    print(f"launch.py: {msg}", file=sys.stderr)
    sys.exit(1)


def pm_root():
    return os.environ.get("PM_DATA_DIR") or os.path.expanduser("~/.claude/pm")


def default_config_dir():
    return os.path.expanduser("~/.claude")


def project_field(path, key):
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                m = re.match(rf"{key}:\s*(.+?)\s*$", line)
                if m:
                    return os.path.expanduser(m.group(1).strip("'\""))
    except OSError:
        pass
    return None


def projects():
    """slug -> (path, config dir) for every pm project that names a path."""
    out = {}
    for y in glob.glob(os.path.join(pm_root(), "*", "project.yaml")):
        path = project_field(y, "path")
        if path:
            out[os.path.basename(os.path.dirname(y))] = (
                os.path.realpath(path), project_field(y, "claude_config_dir") or default_config_dir())
    return out


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


def split_args(argv):
    own, rest, i = {}, [], 0
    while i < len(argv):
        a = argv[i]
        if a in OWN_FLAGS and not rest:
            if OWN_FLAGS[a]:
                if i + 1 >= len(argv):
                    die(f"{a} needs a value")
                own[a] = argv[i + 1]
                i += 1
            else:
                own[a] = True
        else:
            rest.append(a)
        i += 1
    return own, rest


def resolve_target(own):
    """-> (repo, slug or None, config dir)."""
    projs = projects()
    if "--project" in own:
        slug = own["--project"]
        if slug not in projs:
            die(f"no pm project '{slug}' with a path under {pm_root()}")
        if "--repo" not in own:
            return projs[slug][0], slug, projs[slug][1]
    repo = os.path.realpath(own.get("--repo") or os.getcwd())
    rc, top = git(repo, "rev-parse", "--show-toplevel")
    if rc != 0:
        die(f"{repo} is not a git checkout - name the repo with --repo or --project")
    repo = os.path.realpath(top)
    if "--project" in own:
        return repo, own["--project"], projs[own["--project"]][1]
    # A worktree slot belongs to the project of its main checkout.
    rc, common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    main = os.path.realpath(os.path.dirname(common)) if rc == 0 and common else repo
    for cand in (repo, main):
        for slug, (path, cfg) in sorted(projs.items()):
            if path == cand:
                return repo, slug, cfg
    return repo, None, os.environ.get("CLAUDE_CONFIG_DIR") or default_config_dir()


def bypass_disabled(config_dir):
    """An organization's managed settings, cached by Claude Code as
    <config dir>/remote-settings.json, can disable bypass. Claude Code then
    starts in auto mode without an error whatever the flag says, and
    launch-check.sh refuses a shift whose argv still carries the bypass flag,
    so the launch asks for auto itself."""
    try:
        with open(os.path.join(config_dir, "remote-settings.json"), encoding="utf-8") as fh:
            perms = json.load(fh).get("permissions", {})
        return perms.get("disableBypassPermissionsMode") == "disable"
    except (OSError, ValueError, AttributeError):
        return False


def ask_rules(repo):
    try:
        with open(os.path.join(repo, ".claude", "settings.json"), encoding="utf-8") as fh:
            return json.load(fh).get("permissions", {}).get("ask", []) or []
    except (OSError, ValueError, AttributeError):
        return []


def deny_mirror_problem(repo):
    def deny(name):
        with open(os.path.join(repo, ".claude", name), encoding="utf-8") as fh:
            return json.load(fh).get("permissions", {}).get("deny", []) or []
    try:
        shared = deny("settings.json")
    except (OSError, ValueError, AttributeError):
        shared = []
    try:
        local = deny("settings.local.json")
    except (OSError, ValueError, AttributeError):
        return "no readable .claude/settings.local.json - the shared deny list would not be in effect"
    missing = [d for d in shared if d not in local]
    if missing:
        return f"{len(missing)} shared deny rule(s) missing from .claude/settings.local.json: {missing[:5]}"
    return None


def open_shift(slug, repo):
    for path in sorted(glob.glob(os.path.join(pm_root(), slug, ".shift", "*.md")), reverse=True):
        try:
            with open(path, encoding="utf-8") as fh:
                head = fh.read(2000)
        except OSError:
            continue
        m = re.search(r"^## Status:\s*(\S+)", head, re.M)
        r = re.search(r"repo:\s*(\S+)", head)
        if m and m.group(1) == "open" and r and os.path.realpath(os.path.expanduser(r.group(1))) == repo:
            return path
    return None


def shift_running(state_file):
    """A guard marker that names this state file and is not stale (the guard's rule: older than
    MAX_HOURS + 2h is a dead run). An `open` state file without one is a shift nobody closed."""
    for marker in glob.glob(os.path.expanduser("~/.claude/solo/*.active")):
        try:
            with open(marker, encoding="utf-8") as fh:
                flags = dict(line.strip().split("=", 1) for line in fh if "=" in line and not line.startswith("#"))
            age = time.time() - int(flags.get("STARTED", "0"))
            if flags.get("STATE_FILE") == state_file and age < (float(flags.get("MAX_HOURS", "4")) + 2) * 3600:
                return True
        except (OSError, ValueError):
            continue
    return False


def envrc_above(repo):
    """The nearest .envrc at or above the checkout. A session started from a shell gets its
    variables from direnv (a slot's ports, a client directory's GH_TOKEN); a background session
    started from another directory gets them only through `direnv exec`."""
    d = repo
    while True:
        if os.path.isfile(os.path.join(d, ".envrc")):
            return os.path.join(d, ".envrc")
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def environ(config_dir):
    """The caller's environment minus everything that ties a process to the
    caller's own session (`pm session-id` reads CLAUDE_CODE_SESSION_ID first:
    the shift id and the guard marker hang on it) and minus the API key (the
    subscription pays). CLAUDE_CONFIG_DIR only for a non-default dir: claude
    keys its login by the dir the variable names, so an explicit default reads
    as a never-logged-in profile."""
    out = {}
    for k, v in os.environ.items():
        if k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "PM_HEADLESS", "CLAUDECODE", "CLAUDE_PID",
                 "CLAUDE_CONFIG_DIR", "CLAUDE_JOB_DIR", "CLAUDE_EFFORT", "PM_LAUNCH_SOURCE") or k.startswith("CLAUDE_CODE_"):
            continue
        out[k] = v
    if os.path.realpath(config_dir) != os.path.realpath(default_config_dir()):
        out["CLAUDE_CONFIG_DIR"] = config_dir
    out["PM_LAUNCH_SOURCE"] = "solo-launch"
    return out


def report_target(rest):
    """-> (solo args with a --report-to, one line saying who gets the report)."""
    if "--report-to" in rest:
        i = rest.index("--report-to")
        return rest, "report-to: " + (rest[i + 1] if i + 1 < len(rest) else "?") + " (as given)"
    if rest and rest[0] == "resume":
        return rest, "report-to: as the shift's state file says (resume)"
    own = report_to.own_session(report_to.live_sessions())
    if not own:
        return rest, ("report-to: as the tracker says, else off (this process belongs to no running "
                      "Claude Code session)")
    return rest + ["--report-to", own["sessionId"]], f"report-to: {own.get('name') or 'unnamed'} ({own['sessionId']})"


def cmd_launch(argv):
    own, rest = split_args(argv)
    if not rest:
        die("nothing to run: give what /solo takes (a tracker id, task ids, a ticket key, a link) or `resume`")
    if any("\n" in a or "\r" in a for a in rest):
        die("the queue must be one line")
    if "--model" in own and not re.fullmatch(r"[A-Za-z0-9._:\[\]-]+", own["--model"]):
        die(f"model '{own['--model']}': letters, digits, . _ : - only")
    repo, slug, config_dir = resolve_target(own)

    problems = []
    rc, _ = git(repo, "rev-parse", "--is-inside-work-tree")
    if rc != 0:
        die(f"{repo} is not a git checkout")
    resume = rest[0] == "resume"
    _, dirty = git(repo, "status", "--porcelain")
    if dirty and not resume:  # a stopped shift leaves its task's work in the tree; resume picks it up
        problems.append(f"{len(dirty.splitlines())} uncommitted change(s) in {repo} - Step 0 stops on a dirty tree")
    asks = ask_rules(repo)
    if asks:
        p = deny_mirror_problem(repo)
        if p:
            problems.append(f"{repo}/.claude/settings.json has {len(asks)} ask rule(s) and {p}")
    if not os.path.isfile(os.path.join(config_dir, "skills", "solo", "SKILL.md")):
        problems.append(f"no solo skill under {config_dir}/skills - the session would have nothing to follow")
    notes = []
    shift = open_shift(slug, repo) if slug else None
    if shift and not resume:
        if shift_running(shift):
            problems.append(f"a shift is running in this checkout ({shift}) - wait for it, or `claude stop` its session")
        else:
            notes.append(f"an earlier shift of this checkout was never closed ({shift}) and no live run holds it - "
                         "starting a new one; `resume` would continue that one instead")
    if resume and slug and not shift:
        problems.append(f"nothing to resume: no open shift of {slug} in {repo}")

    rest, report_line = report_target(rest)
    prompt = os.environ.get("SOLO_LAUNCH_PROMPT") or "/solo " + " ".join(rest)
    name = own.get("--name") or "solo-" + (slug or os.path.basename(repo))
    exe = os.environ.get("SOLO_CLAUDE_BIN") or "claude"
    mode = ["--dangerously-skip-permissions"]
    if bypass_disabled(config_dir):
        mode = ["--permission-mode", "auto"]
        notes.append(f"managed settings in {config_dir} disable bypass - the shift runs in auto mode, which "
                     "falls back to a prompt after three blocks in a row")
    cmd = [exe, *mode, "--autocompact", "400k", "--settings", BG_SETTINGS]
    if asks:
        cmd += ["--setting-sources", "user,local"]
    if "--model" in own:
        cmd += ["--model", own["--model"]]
    cmd += ["--name", name, "--bg", prompt]
    envrc = envrc_above(repo)
    if envrc:
        direnv = os.environ.get("SOLO_DIRENV_BIN") or shutil.which("direnv")
        if direnv:
            cmd = [direnv, "exec", repo] + cmd
            notes.append(f"environment of {envrc} loaded through direnv exec")
        else:
            notes.append(f"{envrc} exists but direnv is not installed - its variables are NOT in the shift's environment")

    print(f"repo: {repo}")
    print(f"project: {slug or 'not a pm project path (the skill resolves it from cwd)'}")
    print(f"config-dir: {config_dir}")
    print(f"prompt: {prompt}")
    print(report_line)
    caller_cfg = os.path.realpath(os.environ.get("CLAUDE_CONFIG_DIR") or default_config_dir())
    if os.path.realpath(config_dir) != caller_cfg and " off" not in report_line:
        print(f"warning: the shift runs under {config_dir}, this session under {caller_cfg} - "
              "the report may not reach a session of another config dir")
    for n in notes:
        print(f"{'note' if n.startswith('environment of') else 'warning'}: {n}")
    for p in problems:
        print(f"REFUSED: {p}")
    if own.get("--dry-run"):
        print("argv: " + json.dumps(cmd))
        print("dry-run: nothing started")
        sys.exit(1 if problems else 0)
    if problems:
        sys.exit(1)

    try:
        r = subprocess.run(cmd, cwd=repo, env=environ(config_dir), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=BG_TIMEOUT, start_new_session=True)
    except FileNotFoundError:
        die(f"{exe} not found on PATH")
    except subprocess.TimeoutExpired:
        die(f"claude --bg did not return within {BG_TIMEOUT}s - check `claude agents`")
    text = (r.stdout or "") + (r.stderr or "")
    m = BACKGROUNDED.search(text)
    if not m:
        die("claude --bg printed no session id: " + " | ".join(text.strip().splitlines()[:3]))
    sid = m.group(1)
    print(f"started: {sid} · {name}")
    print(f"watch: claude attach {sid}   |   claude logs {sid}   |   stop: claude stop {sid}")
    print(f"check: {os.path.join(HERE, 'launch.py')} status {sid}")


def cmd_status(argv):
    if len(argv) != 1:
        die("status needs the id `launch.py` printed")
    want = argv[0]
    exe = os.environ.get("SOLO_CLAUDE_BIN") or "claude"
    try:
        r = subprocess.run([exe, "agents", "--json", "--all"], capture_output=True, text=True, timeout=30)
        rows = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        die(f"claude agents --json --all failed: {e}")
    hits = [a for a in rows if a.get("id") == want or str(a.get("sessionId", "")).startswith(want)]
    if not hits:
        print(f"session: {want} is not known to the supervisor")
        sys.exit(1)
    a = hits[0]
    sid = a.get("sessionId", "")
    print(f"session: {a.get('id') or want} · {a.get('name', '?')} · {a.get('state') or a.get('status') or '?'} · cwd {a.get('cwd', '?')}")
    files = sorted(glob.glob(os.path.join(pm_root(), "*", ".shift", f"*-{sid}.md"))) if sid else []
    if not files:
        print("shift: no state file yet (Step 0 not finished, or it stopped before opening the shift - `claude logs` says which)")
        return
    for path in files:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        st = re.search(r"^## Status:\s*(.*)$", text, re.M)
        prog = re.search(r"^## Progress\n(.*?)(?=^## )", text, re.M | re.S)
        print(f"shift: {st.group(1).strip() if st else '?'} · {path}")
        for line in (prog.group(1).strip().splitlines() if prog else []):
            print(f"  {line}")


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        sys.exit(2)
    if argv[0] == "status":
        cmd_status(argv[1:])
    else:
        cmd_launch(argv)


if __name__ == "__main__":
    main(sys.argv[1:])
