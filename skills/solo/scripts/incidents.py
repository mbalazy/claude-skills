#!/usr/bin/env python3
"""incidents.py - the incidents of one shift, and their way into the project's `solo` journal.

usage: incidents.py <state-file>            print what the close would journal
       incidents.py <state-file> --write    journal it (the close does this through runlog.py)
       incidents.py --format <task-id> <kind> <minutes> < one line per field
                                                         the Log line of one incident (for note.sh)
       incidents.py --has <state-file> <task-id> <kind>   exit 0 when the Log holds such an incident (for note.sh)
       incidents.py --dead-sessions <state-file>     the same for each arming of the guard no close ended (for note.sh)

An incident is one of two things, each with a key it is born with:
  noted         a Log line of note.sh, written when it happened by whoever was
                there; the key is the id in the line. A dead session cannot, so
                shift-open.sh and the --stale sweep have the arming no close
                ended noted, with its epoch as the id: whoever comes second
                writes the same id.
  guard-block   a call the guard refused, found in the transcripts inside the
                shift's window; the key is the id of that call.
Nothing is concluded from what the state file says in prose. What nobody noted
is not journaled.

One journal entry per incident: symptom, false_conclusion, cause, cost_min, the
kind as its tag, session = the shift's id, fix empty (an open entry). The symptom
ends with [<shift>:<key>], and an incident is journaled when an entry ends with
its mark. <shift> is the state file's name with the session id cut to 8
characters: one session can run several shifts. Texts and times are never compared.

A line that says "incident" and does not parse is printed with its file and
line and counted as found. A project that declares no `solo` journal gets one
line and exit 0. Exit 1: an entry could not be written, or a line is malformed.
PM_DATA_DIR overrides ~/.claude/pm, as in pm itself.
"""
import json
import os
import re
import secrets
import select
import subprocess
import sys
from datetime import datetime

import guard
import shift_counts
import state as state_file

JOURNAL = "solo"
KINDS = {
    "hang": "a command that hung or timed out",
    "false-pass": "a reading taken as evidence and later refuted",
    "bad-call": "a decision that turned out wrong",
    "compaction": "a step redone or skipped after a compaction",
    "budget": "the budget tick tripped: what ate the time",
    "stall": "the work stopped (a dead session, a lost worker, the clock, a dirty tree)",
    "denied": "a call the permission mode denied",
}
# Found in the transcripts: a note of it would be a second entry.
GUARD_BLOCK = "guard-block"
# The last word of a symptom run() wrote, whichever shift it was: mark_start() and a key.
MARK = re.compile(r"\[\d{4}-\d{2}-\d{2}-[^\s:]+:\S+\]$")
# The gh and glab commands that have subcommands of their own.
FORGE_GROUPS = {"pr", "mr", "issue", "release", "repo", "run", "workflow", "secret", "variable", "label", "gist"}
NOTE = re.compile(r"([0-9a-f]{8}) (\S+) (\S+) (\d+) min (\{.*\})$")
FIELD = re.compile(r"\s*[-*]?\s*(symptom|assumed|cause)\s*:(.*)$", re.I)
MAX_MINUTES = 100000
FORM = """Nothing was noted. Type it exactly so (no interpreter in front, nothing indented, nothing after EOF):
note.sh <state-file> incident <task-id> <kind> <minutes lost> <<'EOF'
symptom: what it looked like before you knew the cause
assumed: what you wrongly concluded (no such thing: leave the line out)
cause: the verified cause (not verified: leave the line out)
EOF"""


def flat(text):
    """One line without control characters: a Log entry is a line, and pm takes no NUL."""
    text = re.sub(r"[\s\x00-\x1f\x7f]+", " ", text).strip()
    return "" if text == "-" else text


def read_fields(text):
    """({label: text}, None) of the lines on standard input, or (None, what is wrong)."""
    fields = {}
    for line in text.split("\n"):
        if not line.strip():
            continue
        if line.strip() == "EOF":
            return None, "the shell did not see the end of the text: EOF has spaces around it, and what followed it did not run"
        m = FIELD.match(line)
        if not m:
            return None, f"not a 'symptom:', 'assumed:' or 'cause:' line: {flat(line)[:80]}"
        label = m.group(1).lower()
        if label in fields:
            return None, f"'{label}:' stands there twice"
        fields[label] = flat(m.group(2))
    return (fields, None) if fields.get("symptom") else (None, "the symptom is missing")


def stdin_text():
    # Nothing attached, or a pipe nobody writes to, must not hang the shift.
    if sys.stdin.isatty() or not select.select([sys.stdin], [], [], 5)[0]:
        return ""
    return sys.stdin.buffer.read().decode("utf-8", "replace")


def log_text(key, task, kind, minutes, fields):
    return f"incident {key} {task} {kind} {minutes} min {json.dumps(fields, ensure_ascii=False)}"


def minutes_ok(text):
    """More than any shift can lose is a typing mistake, and pm refuses a number it cannot store at every close."""
    return bool(re.fullmatch(r"0*[0-9]{1,6}", text, re.A)) and int(text) <= MAX_MINUTES


def format_note(argv, text):
    if len(argv) != 3:
        return None, "takes <task-id> <kind> <minutes>; the text comes on standard input, never as an argument"
    task, kind, minutes = argv
    if kind == GUARD_BLOCK:
        return None, "a call the guard refused is taken from the transcript at the close - do not note it"
    if kind not in KINDS:
        return None, f"unknown kind '{kind}' - one of: {', '.join(KINDS)}"
    if not minutes_ok(minutes):
        return None, f"minutes lost must be a whole number from 0 to {MAX_MINUTES}, got '{minutes[:40]}'"
    if not re.fullmatch(r"\S+", task):
        return None, f"'{task}' is not a task id"
    fields, why = read_fields(text)
    if why:
        return None, why
    return log_text(secrets.token_hex(4), task, kind, minutes, {k: v for k, v in fields.items() if v}), None


def dead_sessions(state_path):
    """The Log text for each arming of the guard no close ended and the Log has no
    incident of. It says what the events show: whether the session died, they do not."""
    with open(state_path, encoding="utf-8", errors="replace") as f:
        have = {e["key"] for e in noted(f.read(), state_path)[0]}
    known = {"armed": "armed again with no close in between: the session stopped, or shift-open.sh was run again",
             "stale": "taken off by the --stale sweep with no close before: the session stopped, or the shift ran past its hours"}
    left = {f"{s.start:08x}": s for s in shift_counts.stretches(state_path) if s.ended in known}
    return [log_text(key, "shift", "stall", 0, {"symptom": "the guard armed at "
                     f"{datetime.fromtimestamp(s.start):%Y-%m-%d %H:%M:%S} was {known[s.ended]}"})
            for key, s in left.items() if key not in have]


def entry(key, at, task, kind, what, cost=0, false="", cause=""):
    return {"key": key, "kind": kind, "task": task, "symptom": f"{at} {task}: {what}",
            "false_conclusion": false, "cause": cause, "cost_min": cost}


def noted(text, path):
    """(entries, malformed) of the Log's incident lines."""
    out, bad = [], []
    for e in state_file.log_entries(text):
        if e.word.lower() not in ("incident", "incident:"):       # the second is how one typed by hand begins
            continue
        note = NOTE.match(e.rest) if e.word == "incident" else None
        try:
            said = json.loads(note.group(5)) if note else {}
        except ValueError:
            note, said = None, {}
        why = ("not the format note.sh writes" if not note else f"unknown kind '{note.group(3)}'" if note.group(3) not in KINDS
               else f"minutes not from 0 to {MAX_MINUTES}" if not minutes_ok(note.group(4))
               else "the symptom is missing" if not said.get("symptom") else None)
        if why:
            bad.append(f"{path}:{e.n}: malformed incident ({why}): {e.stamp} {e.word} {e.rest}")
            continue
        key, task, kind, minutes, _ = note.groups()
        out.append(entry(key, e.stamp, task, kind, said["symptom"], int(minutes), said.get("assumed", ""), said.get("cause", "")))
    return out, bad


def refused(reason):
    """(command class, rule) of a guard block. The class is the program and its
    subcommand words, never an argument: that can be a path, a name, an endpoint
    or a token, and the journal outlives the shift."""
    reason = reason.split(". Do not reach the same effect")[0].strip()
    rule, _, seg = reason.partition(": `")
    toks = guard.tokens_of(seg.rstrip("`")) if seg else []
    head = os.path.basename(toks[0]) if toks else ""
    if head == "git":
        what = f"git {guard.git_subcommand(toks)[0] or ''}".strip()
    elif head in ("gh", "glab"):
        words = guard.drop_repo_flag(toks)[1:]
        what = " ".join([head] + words[:2 if words[:1] and words[0] in FORGE_GROUPS else 1])
    elif head == "pm":
        what = " ".join(toks[:2])
    else:
        what = head or reason.split(" ")[0].rstrip(":")
    return what, rule[:300]


def guard_blocks(events):
    out = []
    for e in events:
        if e["kind"] == "guard_block":
            task = shift_counts.task_of_transcript(e["path"]) if e["by"] == "agents" else None
            what, rule = refused(e["text"])
            out.append(entry(e["key"], f"{datetime.fromtimestamp(e['ts']):%Y-%m-%d %H:%M}", task or "shift", GUARD_BLOCK,
                             f"the guard refused `{what}`: {rule}"))
    return out


def collect(state_path, shift_window=None, places=None):
    """(entries, malformed lines, complete). complete is False when the
    transcripts could not be read, so guard blocks may be missing. A caller
    that has the shift's window and transcripts already passes both."""
    with open(state_path, encoding="utf-8", errors="replace") as f:
        found, bad = noted(f.read(), state_path)
    if shift_window is None:
        shift_window = shift_counts.window(state_path)
        places = shift_counts.sources(shift_window)
    events = shift_counts.events(places)
    unique = {}
    for e in found + guard_blocks(events or []):
        unique.setdefault(e["key"], e)
    for e in unique.values():
        e["mark"] = f"{mark_start(state_path)}{e['key']}]"
    return list(unique.values()), bad, events is not None


def mark_start(state_path):
    """What the marks of this shift's entries begin with, and no other shift's."""
    name = os.path.basename(state_path)[:-len(".md")]
    return f"[{re.sub(shift_counts.UUID, lambda m: m.group(0)[:8], name)}:"


def session_of(state_path):
    return shift_counts.session_of(os.path.basename(state_path)[:-len(".md")])


def project_of(state_path):
    """The pm project whose .shift folder holds the state file."""
    return os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(state_path))))


def journaled(project):
    """The marks the entries of the project's journal end with."""
    root = os.environ.get("PM_DATA_DIR") or os.path.expanduser("~/.claude/pm")
    out = set()
    try:
        with open(os.path.join(root, project, ".journal", f"{JOURNAL}.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    out.add(json.loads(line)["symptom"].split(" ")[-1])
                except (ValueError, AttributeError, KeyError, TypeError):
                    continue
    except FileNotFoundError:
        pass
    return out


def numbers(state_path, shift_window=None, places=None):
    """The run log's two numbers. found is None when the transcripts are missing;
    written is read off the journal alone, so it does not shrink when they go."""
    found, bad, complete = collect(state_path, shift_window, places)
    return {"incidents_found": len(found) + len(bad) if complete else None,
            "incidents_written": sum(mark.startswith(mark_start(state_path)) for mark in journaled(project_of(state_path)))}


def pm(*args):
    # A pm that hangs must not hold the close of the shift.
    r = subprocess.run(["pm", "journal", *args], capture_output=True, text=True, timeout=20)
    return r.returncode, (r.stderr or r.stdout).strip()


def add(project, session, e):
    args = ["add", JOURNAL, "-p", project, f"--symptom={e['symptom']} {e['mark']}", f"--tag={e['kind']}", f"--session={session}"]
    for flag, key in (("--false", "false_conclusion"), ("--cause", "cause"), ("--cost", "cost_min")):
        if e[key]:
            args.append(f"{flag}={e[key]}")
    return pm(*args)


def run(state_path, write, shift_window=None, places=None):
    found, bad, complete = collect(state_path, shift_window, places)
    project = project_of(state_path)
    for line in bad:
        print(line)
    if not complete:
        print("the shift's transcripts were not found: guard blocks are not in this list")
    have = journaled(project)
    todo = [e for e in found if e["mark"] not in have]
    for e in found:
        print(f"{'new    ' if e in todo else 'already'}  [{e['kind']}] {e['symptom']}"
              + "".join(f" · {name}: {e[key]}" for name, key in
                        (("false conclusion", "false_conclusion"), ("cause", "cause"), ("cost", "cost_min")) if e[key]))
    written = failed = 0
    try:
        code, said = pm("show", JOURNAL, "-p", project, "--limit", "1")
        if code and re.search(r"no journals? ", said):
            print(f"project {project} declares no `{JOURNAL}` journal: {len(found)} incident(s) found, nothing written")
            return 1 if bad else 0
        if code:
            raise OSError(said.splitlines()[0] if said else f"pm exited {code}")
        for e in todo if write else []:
            code, said = add(project, session_of(state_path), e)
            if code:
                failed += 1
                print(f"NOT journaled: {e['symptom']}: {said.splitlines()[0] if said else code}")
            else:
                written += 1
    except (OSError, subprocess.TimeoutExpired) as err:
        failed = len(todo) - written if write else 0
        print(f"pm could not be used: {err}")
    print(f"incidents: {len(found) + len(bad)} found, {len(bad)} malformed, {len(found) - len(todo)} already in the journal, "
          + (f"{written} written" if write else f"{len(todo)} to write (the close writes them)"))
    return 1 if failed or bad else 0


def main(argv):
    if argv[:1] == ["--format"]:
        line, why = format_note(argv[1:], stdin_text())
        if why:
            print(f"incident: {why}\n{FORM}", file=sys.stderr)
            return 1
        print(line)
        return 0
    if argv[:1] == ["--dead-sessions"] and len(argv) == 2:
        print("".join(f"{line}\n" for line in dead_sessions(argv[1])), end="")
        return 0
    if argv[:1] == ["--has"] and len(argv) == 4:
        with open(argv[1], encoding="utf-8", errors="replace") as f:
            return 0 if any([e["task"], e["kind"]] == argv[2:] for e in noted(f.read(), argv[1])[0]) else 1
    args = [a for a in argv if a != "--write"]
    if len(args) != 1 or args[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    if not os.path.isfile(args[0]):
        print(f"incidents.py: no state file: {args[0]}", file=sys.stderr)
        return 2
    return run(args[0], "--write" in argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
