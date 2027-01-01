#!/usr/bin/env python3
"""shift_counts.py - what ONE shift left in the transcripts: compactions, guard blocks, API calls.

One assumption carries all of this: wherever the guard's marker can be written,
so can the event log next to it. An append that fails says so on stderr there and
then. Nothing here looks for a lost event later or makes up for one, so after
such a warning the numbers of that shift may be wrong without a word.

The window of a shift is the time its guard was in force.

usage: shift_counts.py <state-file> [--json]
       shift_counts.py --opening <state-file>                              what arming it now is: first | resume | late | closed
       shift_counts.py --armed <state-file> <session> <epoch> <max-hours>  shift-open.sh: the guard is on
       shift_counts.py --off <state-file> <session> <close|force|stale>    shift-close.sh: a marker goes

The first form prints compactions and guard blocks, each for the coordinator
(the session itself) and for its agents (every transcript under
<session>/subagents/: workers, reviewers). Exit 2 when they cannot be known.
runlog.py, incidents.py and solo-retro's retro.py read the transcripts only
through this module, token totals included.

The scripts keep their own record of the guard, one JSON line per event in
events.jsonl next to the markers ($SOLO_DIR, else ~/.claude/solo). A stretch of
the window starts at an "armed" event of the state file and ends at the first
of these that follows:
  the "off" event of that session for that state file
  the next "armed" event of that state file (a resume takes over)
  the next "armed" event of that session for another state file (one session
  has one marker)
However long that took: a coordinator's marker binds its workers at any age.
Only a stretch none of them follows ends at epoch + max_hours + 2 h, when the
guard calls the marker stale. "Follows" is the order of the lines, the one thing
a clock that steps cannot change. What the state file says about time is never
read for such a shift.

A stretch no close ended (a later arming, the sweep or staleness did) may hold
time the session spent on other things. Its numbers stand, and every output says
"N stretch(es) without a close".

Two things make a shift unknown, never partly counted: a first event that came
when its Log already held lines (armed "late"), and a stretch that ends before it
starts.

A shift that was never armed under this record is older than it and gets a
LEGACY window, crude on purpose and labelled in every output: one stretch, the
session in the file's name, from the opened to the closed stamp of its
"## Status:" heading; no full opened stamp there = the stamp of the first Log
line. No closed stamp, or an empty Log = unknown.
"""
import glob
import itertools
import json
import os
import re
import sys
import time
from collections import namedtuple
from datetime import datetime

import guard
import state as state_file

NUMBERS = ("compactions_coordinator", "compactions_agents", "guard_blocks_coordinator", "guard_blocks_agents")

# Files a shift writes NEXT TO its state file. None of them carries the Log.
SIDECARS = ("-report.md", "-details.md", "-retro.md")

UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"

# What Claude Code writes as the result of a call the PreToolUse hook refused:
# its own prefix, the hook's command in brackets, then guard.py's sentence.
# Anchored at the start, so a file, a log or a test run that quotes the
# sentence never matches: their results start with their own output.
# "run" is the word the guard used before "shift".
GUARD_BLOCK = re.compile(r"PreToolUse:\S+ hook error: \[.*?\]: solo guard \((?:shift|run) [^)]*\): BLOCKED - ", re.S)

# More than any shift asks for, and a date every printer can still show.
MAX_HOURS_LIMIT = 10 ** 6

# A stamp as state files carry it: ISO with or without an offset, or the Log's
# "2026-09-11 00:48". One without an offset is the machine's local time.
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?")
LEGACY_HEADING = re.compile(rf"^## Status: closed ({STAMP.pattern})(?:.*\((?:opened|open|otwarta) ({STAMP.pattern}))?", re.M)

# How an "off" event says that the shift itself ended; "stale" is the sweep.
CLOSES = ("close", "force")

# origin: "events", "legacy", or None for an unknown window
Window = namedtuple("Window", "stretches origin malformed")
# ended: how the "off" event says it ended, "armed" when another arming did (the session died), None while
# nothing has (with end in the past: it died too);
# expired: it went stale and nothing ended it
Stretch = namedtuple("Stretch", "session start end ended expired")


def parse_ts(s):
    """Epoch of a transcript record's timestamp, or None."""
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def parse_stamp(text):
    """Epoch of the first stamp in a piece of a state file, or None."""
    m = STAMP.search(text or "")
    if not m:
        return None
    raw = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", m.group(0).replace(" ", "T").replace("Z", "+00:00"))
    return parse_ts(raw)


def session_of(shift_id):
    """The session id in a state file's name: `<date>-<session>[-<n>]`, where
    -<n> marks a second shift of one session on one day."""
    name = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", shift_id)
    m = re.match(rf"({UUID})-\w{{1,2}}$", name)
    return m.group(1) if m else name


def transcripts(session_id):
    """The session's transcripts, newest first. Every Claude config dir next to
    ~/.claude is searched (a second account, a worker dir); they often share
    one projects folder through a link, hence the realpath."""
    roots = [os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects")] if os.environ.get("CLAUDE_CONFIG_DIR") else []
    roots += glob.glob(os.path.expanduser("~/.claude*/projects"))
    # Some state files are named by the first 8 characters of the id.
    tail = ".jsonl" if re.fullmatch(UUID, session_id) else "*.jsonl"
    hits = {os.path.realpath(f) for root in roots for f in glob.glob(os.path.join(root, "*", session_id + tail))}
    return sorted(hits, key=os.path.getmtime, reverse=True)


def agent_transcripts(transcript):
    return sorted(glob.glob(os.path.join(transcript[:-len(".jsonl")], "subagents", "**", "*.jsonl"), recursive=True))


def events_path():
    return os.path.join(os.environ.get("SOLO_DIR") or os.path.expanduser("~/.claude/solo"), "events.jsonl")


def append_event(**event):
    """One write() on an O_APPEND descriptor: the kernel picks the end of the
    file and writes under one lock, so lines of two shifts never mix."""
    os.makedirs(os.path.dirname(events_path()), exist_ok=True)
    fd = os.open(events_path(), os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        size = os.fstat(fd).st_size
        # a line cut short by a full disk must not swallow this one
        torn = size and os.pread(fd, 1, size - 1) != b"\n"
        line = (b"\n" if torn else b"") + json.dumps(event, ensure_ascii=False).encode() + b"\n"
        if os.write(fd, line) != len(line):
            raise OSError(f"{events_path()}: short write")
    finally:
        os.close(fd)


def read_events():
    """(events in the order they were written, number of malformed lines), (None, None) when unreadable"""
    good, bad = [], 0
    try:
        with open(events_path(), encoding="utf-8", errors="replace") as f:
            lines = [line for line in f if line.strip()]
    except FileNotFoundError:
        return [], 0
    except OSError:
        return None, None
    for line in lines:
        try:
            e = json.loads(line)
            ok = (isinstance(e["state"], str) and isinstance(e["session"], str) and 0 < e["epoch"] < 1e11
                  and (e["ev"] == "off" or e["ev"] == "armed" and 0 <= e["max_hours"] <= MAX_HOURS_LIMIT))
        except (ValueError, KeyError, TypeError):
            ok = False
        if ok:
            good.append(e)
        else:
            bad += 1
    return good, bad


def log_start(text):
    """The stamp of the first line of a state file's Log, None when nothing was noted yet."""
    return next((e.stamp for e in state_file.log_entries(text)), None)


def opening(state_path):
    """What arming this state file now is: "first"; a "resume", the events know it;
    "closed", its shift is over; or "late", the shift was under way before its first event.
    A heading that says closed is enough: shifts from before the events have only that."""
    state = os.path.realpath(state_path)
    text = read_text(state) if os.path.isfile(state) else ""
    heading = re.search(r"(?m)^## Status:[ \t]*(\w*)", text)
    if heading and heading.group(1) == "closed":
        return "closed"
    found = stretches(state)
    if found:
        # Not the last event: the marker a resume left behind may be closed while the shift goes on.
        return "closed" if found[-1].ended in CLOSES else "resume"
    return "late" if log_start(text) else "first"


def read_text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def stretches(state_path, log=None):
    """Every Stretch of the shift, in the order of their arming."""
    state, found = os.path.realpath(state_path), []
    log = log if log is not None else read_events()[0] or []
    for i, e in enumerate(log):
        if e["ev"] != "armed" or e["state"] != state:
            continue
        then = next((x for x in log[i + 1:] if (x["ev"] == "armed" and state == x["state"])
                     or (x["session"] == e["session"] and (x["ev"] == "armed" or x["state"] == state))), None)
        end = then["epoch"] if then else e["epoch"] + (e["max_hours"] + guard.STALE_GRACE_HOURS) * 3600
        ended = then and (then.get("how") if then["ev"] == "off" else "armed")
        found.append(Stretch(e["session"], e["epoch"], end, ended, not then and end <= time.time()))
    return found


def window(state_path):
    """The Window of the shift this state file belongs to; see the top."""
    log, malformed = read_events()
    found = stretches(state_path, log or [])
    late = any(e["state"] == os.path.realpath(state_path) and e.get("open") == "late" for e in log or [])
    if log is None or late or any(s.end < s.start for s in found):
        return Window([], None, malformed)
    if found:
        return Window(found, "events", malformed)
    text = read_text(state_path)
    heading = LEGACY_HEADING.search(text)
    name = os.path.basename(state_path)[:-len(".md")]
    closed = parse_stamp(heading.group(1)) if heading else None
    opened = parse_stamp(heading.group(2) or log_start(text)) if heading else None
    if closed is None or opened is None or opened > closed or not re.match(r"\d{4}-\d{2}-\d{2}-", name):
        return Window([], None, malformed)
    # stamps have no seconds: the closing minute belongs to the shift
    return Window([Stretch(session_of(name), opened, closed + 60, None, False)], "legacy", malformed)


def kinds_of(record):
    """[(kind, key, text)] of the events one transcript record holds. The key is
    the event's own id: a forked agent's transcript repeats its parent's records.
    The text is the guard's reason."""
    if record.get("type") == "system" and record.get("subtype") == "compact_boundary":
        return [("compaction", record.get("uuid") or record.get("timestamp"), "")]
    # Only a "user" record is the call's result; Claude Code can also store the
    # request that carried it, which holds the same text a second time.
    content = (record.get("message") or {}).get("content") if record.get("type") == "user" else None
    out = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict) or block.get("type") != "tool_result" or block.get("is_error") is not True:
            continue
        said = block.get("content")
        if isinstance(said, list):
            said = "".join(b.get("text", "") for b in said if isinstance(b, dict))
        if GUARD_BLOCK.match(said or ""):
            out.append(("guard_block", block.get("tool_use_id") or record.get("uuid"), GUARD_BLOCK.sub("", said, count=1)))
    return out


def agent_meta(path):
    """What Claude Code noted about a subagent next to its transcript, {} without a file."""
    try:
        with open(path[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def task_of_worker(path):
    """The task a worker's transcript is about, None for any other agent. A
    worker is named `w-<task-id>`; the name is the coordinator's to give and was
    left out once, so without it the prompt says it."""
    meta = agent_meta(path)
    name = str(meta.get("name") or "")
    if name.startswith("w-"):
        return name[2:]
    if meta.get("agentType") == "solo-worker":
        with open(path, encoding="utf-8", errors="replace") as f:
            # the prompt is at the top, after what Claude Code puts before it
            for line in itertools.islice(f, 40):
                m = re.search(r'(?:"|\\n)Task: ([^\s"\\]+)\\nState file: ', line)
                if m:
                    return m.group(1)
    return None


def task_of_transcript(path):
    """The task a subagent worked for: a worker its own, an agent it started
    (its reviewer) the one of its parent. None when nothing says it.

    Time windows cannot do this: task-end is stamped to the minute, so a
    worker's last calls fell outside its own task."""
    task, parent = task_of_worker(path), agent_meta(path).get("parentAgentId")
    if task is None and parent:
        path = os.path.join(os.path.dirname(path), f"agent-{parent}.jsonl")
        task = task_of_worker(path) if os.path.isfile(path) else None
    return task


def sources(shift_window, transcript=None):
    """[(path, by, start, end)] - every transcript of the shift with the part of
    its window to read there, the coordinator's first. None when a transcript
    or the window is missing: an unknown number must never read as zero.

    `transcript` names the file to read instead of looking the session up."""
    out = []
    for s in shift_window.stretches:
        mains = [transcript] if transcript else transcripts(s.session) if s.session else []
        if not mains:
            return None
        out += [(p, "coordinator", s.start, s.end) for p in mains]
        out += [(a, "agents", s.start, s.end) for p in mains for a in agent_transcripts(p)]
    return out or None


def records(places, wanted=None):
    """(record, ts, by, path) for everything inside the window; `wanted` may
    skip a line by its text, before the cost of parsing it."""
    for path, by, start, end in places:
        with open(path, errors="replace") as f:
            for line in f:
                if wanted and not wanted(line):
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                ts = parse_ts(record.get("timestamp")) if isinstance(record, dict) else None
                if ts is not None and start <= ts < end:
                    yield record, ts, by, path


def events(places):
    """Every compaction and guard block of the shift, in time order:
    [{kind, key, ts, by: coordinator|agents, path, text}]; None for unknown sources."""
    if places is None:
        return None
    found, seen = [], set()
    for record, ts, by, path in records(places, lambda line: "compact_boundary" in line or "solo guard (" in line):
        for kind, key, text in kinds_of(record):
            if (kind, key) not in seen:
                seen.add((kind, key))
                found.append({"kind": kind, "key": key, "ts": ts, "by": by, "path": path, "text": text})
    return sorted(found, key=lambda e: e["ts"])


def api_calls(places):
    """Every API call of the shift: [{ts, by, path, input, cache_write, cache_read, output}].

    One call is written as one line per content block, each with the usage so
    far: the last one counts, and a fork's copy of its parent's call does not."""
    calls = {}
    for record, ts, by, path in records(places or [], lambda line: '"usage"' in line):
        m = record.get("message") or {}
        u = m.get("usage")
        if record.get("type") != "assistant" or not u or not m.get("id"):
            continue
        if calls.get(m["id"], {}).get("path", path) != path:
            continue
        calls[m["id"]] = {"ts": ts, "by": by, "path": path, "input": u.get("input_tokens") or 0,
                          "cache_write": u.get("cache_creation_input_tokens") or 0,
                          "cache_read": u.get("cache_read_input_tokens") or 0, "output": u.get("output_tokens") or 0}
    return list(calls.values())


def totals(found):
    """The four numbers of NUMBERS, each None when `found` is None."""
    if found is None:
        return dict.fromkeys(NUMBERS)
    n = lambda kind, by: sum(e["kind"] == kind and e["by"] == by for e in found)
    return dict(zip(NUMBERS, (n("compaction", "coordinator"), n("compaction", "agents"),
                              n("guard_block", "coordinator"), n("guard_block", "agents"))))


def unclosed(shift_window):
    """The label of stretches no close ended, "" without any. One still in force is not one of them."""
    n = sum(s.expired or s.ended not in (None, *CLOSES) for s in shift_window.stretches)
    return f"{n} stretch{'es' if n > 1 else ''} without a close" if n else ""


def basis(shift_window):
    """What the numbers rest on, as records carry it: "events", "events, 1 stretch without a close", "legacy", None."""
    return shift_window.origin and ", ".join(filter(None, [shift_window.origin, unclosed(shift_window)]))


def label(shift_window):
    """What a reader must be told about where the numbers come from, "" for the usual case."""
    return ", ".join((["legacy window"] if shift_window.origin == "legacy" else []) + list(filter(None, [unclosed(shift_window)]))
                     + ([f"{shift_window.malformed} malformed line(s) in events.jsonl skipped"] if shift_window.malformed else []))


def describe(shift_window, t):
    """The one line about a shift's numbers, for the state file and the command line."""
    note = label(shift_window)
    if None in t.values():
        return ("shift_counts.py: unknown - no transcript of the shift, no events or stamps, or events that do not add up"
                + (f" ({note})" if note else ""))
    clock = lambda ts: datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    start, end = shift_window.stretches[0].start, shift_window.stretches[-1].end
    until = "now" if shift_window.origin == "events" and end > time.time() else clock(end - 1)
    return (f"compactions: {t[NUMBERS[0]]} in the coordinator, {t[NUMBERS[1]]} in its agents; "
            f"guard blocks: {t[NUMBERS[2]]} in the coordinator, {t[NUMBERS[3]]} in its agents "
            f"(from {clock(start)} to {until}{', ' + note if note else ''})")


def main(argv):
    if len(argv) == 2 and argv[0] == "--opening":
        print(opening(argv[1]))
        return 0
    if len(argv) == 5 and argv[0] == "--armed":
        append_event(ev="armed", state=os.path.realpath(argv[1]), session=argv[2], epoch=int(argv[3]),
                     max_hours=min(int(argv[4]), MAX_HOURS_LIMIT), open=opening(argv[1]))
        return 0
    if len(argv) == 4 and argv[0] == "--off":
        append_event(ev="off", state=argv[1] and os.path.realpath(argv[1]), session=argv[2], epoch=int(time.time()), how=argv[3])
        return 0
    args = [a for a in argv if a != "--json"]
    if len(args) != 1 or args[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    if not os.path.isfile(args[0]):
        print(f"shift_counts.py: no state file: {args[0]}", file=sys.stderr)
        return 2
    w = window(args[0])
    t = totals(events(sources(w)))
    unknown = None in t.values()
    if "--json" in argv:
        print(json.dumps({**t, "shift_window": basis(w), "malformed_events": w.malformed}))
    if unknown or "--json" not in argv:
        print(describe(w, t), file=sys.stderr if unknown else sys.stdout)
    return 2 if unknown else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except OSError as err:
        sys.exit(f"shift_counts.py: {err}")
