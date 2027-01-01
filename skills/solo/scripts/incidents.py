#!/usr/bin/env python3
"""incidents.py - the incidents of one shift, and their way into the project's `solo` journal.

usage: incidents.py <state-file> [<shift-id>]            print what the close would journal
       incidents.py <state-file> [<shift-id>] --write    journal it (shift-close.sh runs this)
       incidents.py --format <task-id> <kind> <minutes> < the labelled lines
                                                         the Log line of one incident (for note.sh)

Two sources:
  noted     the Log lines `note.sh <state> incident ...` wrote at the moment
            something happened, by a worker or by the session
  derived   facts nobody has to write down: each call the guard refused
            (shift_counts.py, from the transcripts), a task parked on the
            budget, a lost or nudged worker, a shift that died and was resumed,
            was never closed, hit --max-hours or was closed over an open task

One journal entry per incident: symptom, false_conclusion, cause, cost_min, the
kind as its tag, session = the shift's id, fix empty (an open entry). An entry
is recognised as written by its symptom, which starts with the time and the
task and is built only from append-only facts, so a second close adds nothing.

A line that says "incident" and does not parse is printed with its file and
line and counted as found. A project that declares no `solo` journal gets one
line and exit 0. Exit 1: an entry could not be written, or a line is malformed.
PM_DATA_DIR overrides ~/.claude/pm, as in pm itself.
"""
import json
import os
import re
import select
import subprocess
import sys
import textwrap
import time
from datetime import datetime

import guard
import shift_counts

JOURNAL = "solo"
KINDS = {
    "hang": "a command that hung or timed out",
    "false-pass": "a reading taken as evidence and later refuted",
    "bad-call": "a decision that turned out wrong",
    "compaction": "a step redone or skipped after a compaction",
    "budget": "the budget tick tripped: what ate the time",
    "stall": "the work stopped by itself (usage limit, crash, dirty tree)",
    "denied": "a call the permission mode denied",
}
# Found in the transcripts by the close: a note of it would be a second entry.
DERIVED_ONLY = "guard-block"
# The gh and glab commands that have subcommands of their own.
FORGE_GROUPS = {"pr", "mr", "issue", "release", "repo", "run", "workflow", "secret", "variable", "label", "gist"}
NOTE = re.compile(r"incident (\S+) (\S+) (\d+) min (\{.*\})$")
LABELS = ("symptom", "assumed", "cause")
LABEL = re.compile(r"([A-Za-z]+(?:[ _-][A-Za-z]+)?):(?:\s+(.*))?$")
FORM = """The form (the quoted 'EOF' keeps the shell out of your text):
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
    """({label: text}, None) of the labelled lines, or (None, what is wrong)."""
    lines = textwrap.dedent(text).strip("\n").splitlines()
    # an indented terminator does not end a here-document and arrives as text
    if lines and lines[-1].strip() == "EOF":
        lines.pop()
    fields, last = {}, None
    for line in lines:
        m = LABEL.match(line)
        if m:
            last = m.group(1).lower()
            if last not in LABELS:
                return None, (f"unknown label '{m.group(1)}:' - only {', '.join(l + ':' for l in LABELS)}; "
                              "a line that continues the field above is indented")
            if last in fields:
                return None, f"'{last}:' stands there twice"
            fields[last] = m.group(2) or ""
        elif last:
            fields[last] += "\n" + line
        elif line.strip():
            return None, "the first line has no label"
    fields = {k: flat(v) for k, v in fields.items()}
    if not fields.get("symptom"):
        return None, "the symptom is missing"
    return fields, None


def stdin_text():
    # Nothing attached, or a pipe nobody writes to, must not hang the shift.
    if sys.stdin.isatty() or not select.select([sys.stdin], [], [], 5)[0]:
        return ""
    return sys.stdin.buffer.read().decode("utf-8", "replace")


def format_note(argv, text):
    if len(argv) != 3:
        return None, "takes <task-id> <kind> <minutes>; the text comes on standard input, never as an argument"
    task, kind, minutes = argv
    if kind == DERIVED_ONLY:
        return None, "a call the guard refused is taken from the transcript at the close - do not note it"
    if kind not in KINDS:
        return None, f"unknown kind '{kind}' - one of: {', '.join(KINDS)}"
    if not re.fullmatch(r"[0-9]+", minutes):
        return None, f"minutes lost must be a whole number, got '{minutes}'"
    if not re.fullmatch(r"\S+", task):
        return None, f"'{task}' is not a task id"
    fields, why = read_fields(text)
    if why:
        return None, why
    return f"incident {task} {kind} {minutes} min {json.dumps({k: v for k, v in fields.items() if v}, ensure_ascii=False)}", None


def entry(at, task, kind, symptom, cost=0, false="", cause=""):
    return {"kind": kind, "task": task, "symptom": f"{at} {task}: {symptom}", "false_conclusion": false,
            "cause": cause, "cost_min": cost}


def section(text, name):
    m = re.search(rf"^## {name}[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return [re.sub(r"^(-\s+)+", "", l.strip()) for l in (m.group(1) if m else "").splitlines() if l.strip()]


def noted(text, path):
    """(entries, malformed) of the Log's incident lines."""
    out, bad = [], []
    for n, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^- (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) (incident\b.*)$", line, re.I)
        if not m:
            continue
        note = NOTE.match(m.group(2))
        try:
            said = json.loads(note.group(4)) if note else {}
        except ValueError:
            note, said = None, {}
        why = ("not the format note.sh writes" if not note else f"unknown kind '{note.group(2)}'" if note.group(2) not in KINDS
               else "the symptom is missing" if not said.get("symptom") else None)
        if why:
            bad.append(f"{path}:{n}: malformed incident ({why}): {m.group(2)}")
            continue
        out.append(entry(m.group(1), note.group(1), note.group(2), said["symptom"], int(note.group(3)),
                         said.get("assumed", ""), said.get("cause", "")))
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


def task_at(log, ts):
    """The task whose clock was running, for a session that does the tasks itself."""
    running = None
    for stamp, rest in log:
        if shift_counts.parse_stamp(stamp) > ts:
            break
        m = re.match(r"task-(start|end) (\S+)", rest)
        if m:
            running = m.group(2) if m.group(1) == "start" else None
    return running


def guard_blocks(events, log):
    out = []
    for e in events:
        if e["kind"] != "guard_block":
            continue
        task = (shift_counts.task_of_transcript(e["path"]) if e["by"] == "agents" else None) or task_at(log, e["ts"])
        what, rule = refused(e["text"])
        at = datetime.fromtimestamp(e["ts"]).strftime("%Y-%m-%d %H:%M:%S")
        out.append(entry(at, task or "shift", DERIVED_ONLY, f"the guard refused `{what}`: {rule}"))
    return out


def derived(text, log, state_path, shift_id, already):
    """The incidents the state file itself proves."""
    out = []
    m = re.search(r"^budget:\s*(\d+)", text, re.M)
    budget = int(m.group(1)) if m else 120
    started, lost = {}, set()
    for stamp, rest in log:
        m = re.match(r"task-start (\S+)", rest)
        if m:
            started[m.group(1)] = shift_counts.parse_stamp(stamp)
        m = re.match(r"task-end (\S+) parked\b\s*(.*)$", rest)
        if m:
            task, why = m.groups()
            minutes = round((shift_counts.parse_stamp(stamp) - started[task]) / 60) if task in started else 0
            if why.startswith("WORKER-LOST"):
                lost.add(task)
                out.append(entry(stamp, task, "stall", f"the worker did not finish, its task was parked: {why}", minutes))
            elif why.startswith("shift-close --force"):
                out.append(entry(stamp, task, "stall", "the shift was closed while this task was still open"))
            elif not why.startswith("USER-STOP") and (minutes >= budget or re.search(r"budget", why, re.I)):
                # the worker's own note says what ate the time, this one could not
                if not any(e["kind"] == "budget" and e["task"] == task for e in already):
                    out.append(entry(stamp, task, "budget", f"parked after {minutes} min of a {budget} min budget: {why}", minutes))
        if re.match(rf"resume: (?:session )?{shift_counts.UUID}", rest):
            out.append(entry(stamp, "shift", "stall", "the shift had stopped and was picked up again"))
    opened, closed = shift_counts.open_close(text)
    opened = datetime.fromtimestamp(opened).strftime("%Y-%m-%d %H:%M") if opened else "?"
    resumed = any(e["symptom"].endswith("picked up again") for e in out)
    ids = [l.split("·")[0].strip() for l in section(text, "Queue") if "·" in l]
    for line in section(text, "Decisions"):
        m = re.search(r"recovery: *(.*)$", line)
        task = next((i for i in sorted(ids, key=len, reverse=True) if i in line), "shift")
        # one event, one entry: a lost worker and a resume have theirs already
        if m and task not in lost and not (resumed and "resum" in m.group(1)):
            stamp = shift_counts.STAMP.search(line)
            out.append(entry(stamp.group(0) if stamp else opened, task, "stall", f"worker recovered: {m.group(1)}"))
    cut = [l.split("·")[0].strip() for l in section(text, "Progress") if re.search(r"· untouched\b.*max-hours", l)]
    if cut:
        out.append(entry(opened, "shift", "stall", f"--max-hours ended the shift with tasks not started: {', '.join(cut)}"))
    pieces = shift_counts.segments(state_path, shift_id)
    if pieces and closed is None and time.time() > pieces[-1][2]:
        out.append(entry(opened, "shift", "stall", "the shift died: nobody closed it before its marker went stale"))
    return out


def collect(state_path, shift_id=None, places=None):
    """(entries, malformed lines, complete). complete is False when the
    transcripts could not be read, so guard blocks may be missing."""
    with open(state_path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    log = shift_counts.LOG_LINE.findall(text)
    found, bad = noted(text, state_path)
    found += derived(text, log, state_path, shift_id, found)
    events = shift_counts.events(places if places is not None else shift_counts.sources(state_path, shift_id))
    found += guard_blocks(events or [], log)
    unique = {e["symptom"]: e for e in reversed(found)}         # the same note written twice in a minute is one
    return sorted(unique.values(), key=lambda e: e["symptom"]), bad, events is not None


def project_of(state_path):
    """The pm project whose .shift folder holds the state file."""
    return os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(state_path))))


def journaled(project):
    """The symptoms the project's journal already holds."""
    root = os.environ.get("PM_DATA_DIR") or os.path.expanduser("~/.claude/pm")
    out = set()
    try:
        with open(os.path.join(root, project, ".journal", f"{JOURNAL}.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    out.add(json.loads(line).get("symptom"))
                except (ValueError, AttributeError):
                    continue
    except FileNotFoundError:
        pass
    return out


def numbers(state_path, shift_id=None, places=None):
    """The run log's two numbers. found is None when the transcripts are
    missing; written counts this shift's incidents that are in the journal."""
    found, bad, complete = collect(state_path, shift_id, places)
    have = journaled(project_of(state_path))
    return {"incidents_found": len(found) + len(bad) if complete else None,
            "incidents_written": sum(e["symptom"] in have for e in found)}


def pm(*args):
    # A pm that hangs must not hold the close of the shift.
    r = subprocess.run(["pm", "journal", *args], capture_output=True, text=True, timeout=20)
    return r.returncode, (r.stderr or r.stdout).strip()


def add(project, session, e):
    args = ["add", JOURNAL, "-p", project, f"--symptom={e['symptom']}", f"--tag={e['kind']}", f"--session={session}"]
    for flag, key in (("--false", "false_conclusion"), ("--cause", "cause"), ("--cost", "cost_min")):
        if e[key]:
            args.append(f"{flag}={e[key]}")
    return pm(*args)


def run(state_path, shift_id, write):
    found, bad, complete = collect(state_path, shift_id)
    project = project_of(state_path)
    session = shift_counts.session_of(os.path.basename(state_path)[:-len(".md")])
    for line in bad:
        print(line)
    if not complete:
        print("the shift's transcripts were not found: guard blocks are not in this list")
    have = journaled(project)
    todo = [e for e in found if e["symptom"] not in have]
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
            code, said = add(project, session, e)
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
    args = [a for a in argv if a != "--write"]
    if len(args) not in (1, 2) or args[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    if not os.path.isfile(args[0]):
        print(f"incidents.py: no state file: {args[0]}", file=sys.stderr)
        return 2
    return run(args[0], args[1] if len(args) > 1 else None, "--write" in argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
