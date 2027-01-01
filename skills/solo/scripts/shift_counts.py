#!/usr/bin/env python3
"""shift_counts.py - what ONE shift left in the transcripts: compactions, guard blocks, API calls.

usage: shift_counts.py <state-file> [--json]

Prints compactions and guard blocks, each for the coordinator (the session
itself) and for its agents (every transcript under <session>/subagents/:
workers, reviewers). Exit 2 when they cannot be known: no transcript, or a
state file whose stamps do not give the whole window.
runlog.py, incidents.py, shift-close.sh and solo-retro's retro.py read the
transcripts only through this module, token totals included, so the run log and
the retro cannot disagree.

Only what lies inside the shift's window counts, because a session lives long
before and after a shift and can run several:

  opened   the Log line "shift open(ed)", else the stamp in the Status line,
           else the first Log line
  closed   the "## Status: closed <ts>" stamp, else the Log line "shift closed"
  no close stamp: MAX_HOURS + 2h after the shift was opened or last resumed,
           the age at which the guard calls a marker stale
  armed    "guard armed: <session>", which shift-open.sh writes at the open and
           at every resume: from there on that session's transcript is read.
           The "resume: <session>" line counts the same; files older than the
           armed line have only that one
  a session's stretch ends where the next armed line of this shift, or the same
           session's start on another shift, begins
  closer   "guard off: <session>", written by shift-close.sh. A close outside
           the last stretch, or by another session, means a stamp is missing:
           the whole shift is then unknown, never a low number
"""
import glob
import json
import os
import re
import sys
from datetime import datetime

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

# A stamp as state files carry it: ISO with or without an offset, or the Log's
# "2026-09-11 00:48". One without an offset is the machine's local time.
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?")
TIME_ONLY = re.compile(r"\b(\d{2}:\d{2})\b")
LOG_LINE = re.compile(r"^- (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) (.*)$", re.M)

CARRIED_BY = re.compile(rf"(?:guard armed|resume): (?:session )?({UUID})")
CLOSED_BY = re.compile(rf"guard off: ({UUID})")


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


def open_close(text):
    """(opened, closed) epochs as the state file states them, each None when it does not."""
    m = re.search(r"^## Status: (.*)$", text, re.M)
    status = m.group(1) if m else ""
    log = LOG_LINE.findall(text)
    closed = parse_stamp(status) if status.lower().startswith("closed") else None
    if closed is None:
        closed = next((parse_stamp(s) for s, rest in reversed(log)
                       if rest.lower().startswith(("shift clos", "shift-end"))), None)
    opened = next((parse_stamp(s) for s, rest in log if rest.lower().startswith(("shift open", "shift-open"))), None)
    if opened is None:
        m = re.search(r"\((?:otwarta|opened|open)\s+([^)]*)\)", status, re.I)
        if m:
            opened = parse_stamp(m.group(1))
            hm = TIME_ONLY.search(m.group(1))
            if opened is None and closed and hm:        # "(opened 09:32)": the date is the close's
                opened = parse_stamp(f"{datetime.fromtimestamp(closed):%Y-%m-%d} {hm.group(1)}")
        elif status.lower().startswith("open"):
            opened = parse_stamp(status)
    if opened is None and log:
        opened = parse_stamp(log[0][0])
    return opened, closed


def same_session(a, b):
    """Some state files are named by the first 8 characters of the id."""
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def starts(path, text):
    """[(session id, epoch)] in time order: each moment a session began to carry
    the shift. The first is the open, by the session the file is named after."""
    opened = open_close(text)[0]
    if opened is None:
        return []
    name = os.path.basename(path)[:-len(".md")]
    first = session_of(name) if re.match(r"\d{4}-\d{2}-\d{2}-", name) else ""
    return sorted([(first, opened)] + [(m.group(1), parse_stamp(stamp)) for stamp, rest in LOG_LINE.findall(text)
                                       for m in [CARRIED_BY.match(rest)] if m], key=lambda s: s[1])


def other_shifts(state_path):
    """starts() of every other state file, in any project."""
    pm_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(state_path))))
    out = []
    for path in glob.glob(os.path.join(pm_root, "*", ".shift", "*.md")):
        if path.endswith(SIDECARS) or os.path.realpath(path) == os.path.realpath(state_path):
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            out += starts(path, f.read())
    return out


def segments(state_path, shift_id=None):
    """[(session id, start, end)] - the shift's window, one piece per stretch a
    session carried it; [] when the state file's stamps do not give the whole.

    Everything comes from the file, so every reader gets the same answer:
    shift_id is accepted for callers that have one and changes nothing."""
    with open(state_path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    begun = starts(state_path, text)
    if not begun:
        return []
    closed = open_close(text)[1]
    if closed:
        end = closed + 60           # stamps have no seconds: the closing minute belongs to the shift
    else:
        hours = re.search(r"^flags:.*--max-hours[ =](\d+)", text, re.M)
        end = begun[-1][1] + (int(hours.group(1)) if hours else 4) * 3600 + 2 * 3600
    others = other_shifts(state_path)
    out = []
    for i, (session, start) in enumerate(begun):
        stop = min([end] + [t for _, t in begun[i + 1:i + 2]]
                   + [t for s, t in others if t > start and same_session(s, session)])
        if out and out[-1][0] == session and out[-1][2] == start:
            out[-1] = (session, out[-1][1], stop)
        else:
            out.append((session, start, stop))
    # The close must lie in the last piece and be its session's. Otherwise a
    # stamp is missing, and part of the shift would be left out without a word.
    if closed:
        session, start, stop = out[-1]
        closer = next((m.group(1) for _, rest in reversed(LOG_LINE.findall(text)) for m in [CLOSED_BY.match(rest)] if m), session)
        if not start < end or stop < closed or (closer != session and not same_session(closer, session)):
            return []
    return out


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


def task_of_transcript(path):
    """The task a subagent transcript worked for, from its .meta.json: a worker
    is named `w-<task-id>`, and an agent it started (its reviewer) names the
    worker as its parent. None when the file says neither.

    Time windows cannot do this: task-end is stamped to the minute, so a
    worker's last calls fell outside its own task."""
    def meta(p):
        try:
            with open(p[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}
    m = meta(path)
    if not str(m.get("name") or "").startswith("w-") and m.get("parentAgentId"):
        m = meta(os.path.join(os.path.dirname(path), f"agent-{m['parentAgentId']}.jsonl"))
    name = str(m.get("name") or "")
    return name[2:] if name.startswith("w-") else None


def sources(state_path, shift_id=None, transcript=None):
    """[(path, by, start, end)] - every transcript of the shift with the part of
    its window to read there, the coordinator's first. None when a transcript
    or the window is missing: an unknown number must never read as zero.

    `transcript` names the file to read instead of looking the session up."""
    pieces = segments(state_path, shift_id)
    if transcript and pieces:
        pieces = [(None, pieces[0][1], pieces[-1][2])]
    out = []
    for session, start, end in pieces:
        mains = [transcript] if transcript else transcripts(session) if session else []
        if not mains:
            return None
        out += [(p, "coordinator", start, end) for p in mains]
        out += [(a, "agents", start, end) for p in mains for a in agent_transcripts(p)]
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
    [{kind, ts, by: coordinator|agents, path, text}]; None for unknown sources."""
    if places is None:
        return None
    found, seen = [], set()
    for record, ts, by, path in records(places, lambda line: "compact_boundary" in line or "solo guard (" in line):
        for kind, key, text in kinds_of(record):
            if (kind, key) not in seen:
                seen.add((kind, key))
                found.append({"kind": kind, "ts": ts, "by": by, "path": path, "text": text})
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


def main(argv):
    args = [a for a in argv if a != "--json"]
    if len(args) != 1 or args[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    if not os.path.isfile(args[0]):
        print(f"shift_counts.py: no state file: {args[0]}", file=sys.stderr)
        return 2
    t = totals(events(sources(args[0])))
    if "--json" in argv:
        print(json.dumps(t))
    elif None not in t.values():
        pieces = segments(args[0])
        clock = lambda ts: datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
        print(f"compactions: {t[NUMBERS[0]]} in the coordinator, {t[NUMBERS[1]]} in its agents; "
              f"guard blocks: {t[NUMBERS[2]]} in the coordinator, {t[NUMBERS[3]]} in its agents "
              f"(from {clock(pieces[0][1])} to {clock(pieces[-1][2] - 1)})")
    if None in t.values():
        print("shift_counts.py: unknown - no transcript of the shift, or an open, armed or close stamp is missing in its state file", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
