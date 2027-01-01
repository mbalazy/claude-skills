#!/usr/bin/env python3
"""recorder.py - the record of one orchestrated run: what happened, written when it happens.

usage: recorder.py open <run folder> --topic <words> [--session <id>] [--task <id>] [--project <slug>]
       recorder.py open <run folder> --resume [--session <id>] [--task <id>] [--project <slug>]
       recorder.py note <kind> [--piece <name>] [--agent <name>] [--n <number>] [--key <id>] <<'EOF'
       the text, any characters, on standard input
       EOF
       recorder.py ledger
       recorder.py close [--dry-run] [--journal <name>] [--journal-project <slug>]
       recorder.py show [<how many>]

open    starts the run: creates the folder (the agents' report files go there
        too) and registers it. A folder that holds a run is refused: one
        folder, one run. --resume continues that run, after a break or from
        another session taking over; the topic stays, a task or a project
        given now replaces the old one.
note    stores one event; `note --help` lists the kinds. What does not fit is
        refused whole and the right form is shown.
ledger  prints the state of the run. Read it after a compaction and before the
        final report.
close   the run's numbers into one row of runs.jsonl, summary.md into the run
        folder, its incidents into a pm journal. Running it again (a report the
        Stop hook sent back, more work) adds a newer row that replaces the
        older one for every reader, and journals nothing twice. One at a time:
        while a close works, another one says so and writes nothing.
        The numbers cover the time from the first open to the last event of
        any kind, this close included. A note made later moves that end, and
        the run is open again until the next close. A session that took over is
        counted from its first event here.
show    the last runs as a table.

note, ledger and close act on the run this session opened last; --run <folder>
names another. The session is $CLAUDE_CODE_SESSION_ID unless --session is given.
Every time is taken from the clock here, never from an argument.

$ORCHESTRATING_DIR (else ~/.claude/orchestrating) holds opened.jsonl (every
opening, so a run is found by its session after the transcript is gone),
runs.jsonl and, written by the user, config.json:
  {"journal": "<name>", "journal_project": "<pm project that declares it>"}
"""
import argparse
import contextlib
import fcntl
import json
import os
import re
import secrets
import select
import subprocess
import sys
import tempfile
import time
from datetime import datetime

LABELS = {"incident": ("symptom", "assumed", "cause"), "decision": ("chosen", "rejected", "why")}
# kind: (options it needs, options it may have, what to write). Transcripts
# give the rest: agents, messages, tokens, times.
KINDS = {
    "piece": (("piece",), ("agent",), "a piece of the plan and where it stands: who does it, its check artifact, what is under test. A newer note replaces it"),
    "check": (("piece",), ("agent",), "your own check of a returned step: what you ran and the positive trace you saw"),
    "round": (("piece", "n"), ("agent",), "a review round came back, --n = number of findings; where they are"),
    "redesign": (("piece",), (), "the piece hit the round limit and its design changed: what the new design is"),
    "refuted": (("agent",), ("piece",), "an agent's claim your own check contradicted: the claim, and what you saw"),
    "inline": ((), ("piece",), "work you did yourself that an agent should have done, and why"),
    "decision": ((), ("piece",), "taken for the user"),
    "gate": ((), ("piece", "agent"), "a step only the human can do, as you asked for it"),
    "gate-lifted": (("key",), (), "the human did it; --key = the id the gate got"),
    "dropin": ((), (), "a new request of the user while the run goes on"),
    "dropin-done": (("key",), (), "it is done; --key = the id the drop-in got"),
    "promise": ((), (), "something the user was told that the final report must answer"),
    "veto": ((), (), "a prohibition or condition of the user, word for word"),
    "incident": ((), ("piece", "agent", "n"), "anything else that went wrong, --n = minutes lost"),
}
# An option nobody gave, by its type.
NONE = {"piece": "", "agent": "", "key": "", "n": 0}
CLOSES = {"gate-lifted": "gate", "dropin-done": "dropin"}
JOURNALED = ("incident", "refuted", "inline", "redesign")
NAME = re.compile(r"[\w.]+(?:-[\w.]+)*")
REMINDER_NOTE = "each may be new work sent at that moment and not a reminder; only reading the message tells."
# Together, so a journal that hangs cannot hold the close.
PM_BUDGET_S = 60
# No close works this long: a lock this old belongs to one that was killed.
LOCK_S = 600
# Between two events of a run: nobody worked on it all that time.
IDLE_S = 6 * 3600
NO_WINDOW = "run.json does not say when the run was opened"
NO_TRANSCRIPT = "a transcript of the run is not on disk"


class Refused(Exception):
    pass


# ---- storage

def home():
    return os.environ.get("ORCHESTRATING_DIR") or os.path.expanduser("~/.claude/orchestrating")


def append(path, row):
    """One write() on an O_APPEND descriptor, so lines of two sessions never mix."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        size = os.fstat(fd).st_size
        # a line cut short by a full disk must not swallow this one
        torn = size and os.pread(fd, 1, size - 1) != b"\n"
        line = (b"\n" if torn else b"") + json.dumps(row, ensure_ascii=False).encode("utf-8", "replace") + b"\n"
        if os.write(fd, line) != len(line):
            raise OSError(f"{path}: short write")
    finally:
        os.close(fd)


def write_whole(path, text):
    """The file is there whole or not at all, also when two commands write it at once."""
    fd, part = tempfile.mkstemp(prefix=os.path.basename(path) + ".", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as f:
            f.write(text)
        os.chmod(part, 0o644)
        os.replace(part, path)
    except BaseException:
        os.unlink(part)
        raise


def read_lines(path, fits):
    """([row], [number of a line that is not one])"""
    good, bad = [], []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    ok = isinstance(row, dict) and fits(row)
                except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                    ok = False
                if ok:
                    good.append(row)
                else:
                    bad.append(n)
    except FileNotFoundError:
        pass
    return good, bad


def is_epoch(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < 1e11


def is_event(e):
    if not is_epoch(e["epoch"]) or not isinstance(e["id"], str) or not isinstance(e["session"], str):
        return False
    if e["kind"] in ("open", "close"):
        return all(isinstance(e.get(k) or "", str) for k in ("topic", "task", "project"))
    need, may, _ = KINDS[e["kind"]]
    labels = LABELS.get(e["kind"])
    said = (isinstance(e["fields"][labels[0]], str) and all(isinstance(e["fields"].get(k) or "", str) for k in labels)) if labels else isinstance(e["text"], str)
    return (said and all(e.get(k) is not None for k in need)
            and all(isinstance(e.get(k) or NONE[k], type(NONE[k])) for k in need + may))


def read_events(folder):
    """What a kind does not have is left out here, so no reader meets it."""
    events, bad = read_lines(os.path.join(folder, "events.jsonl"), is_event)
    own = lambda kind: ("topic", "task", "project") if kind in ("open", "close") else KINDS[kind][0] + KINDS[kind][1] + (("fields",) if kind in LABELS else ("text",))
    return [{k: e[k] for k in ("id", "epoch", "kind", "session", *own(e["kind"])) if k in e} for e in events], bad


def openings():
    return read_lines(os.path.join(home(), "opened.jsonl"),
                      lambda r: is_epoch(r["epoch"]) and isinstance(r["session"], str) and isinstance(r["run"], str))[0]


def every_row():
    return read_lines(os.path.join(home(), "runs.jsonl"), lambda r: isinstance(r["run"], str) and is_epoch(r["closed"]))[0]


def rows():
    """The row of every run's newest close, oldest first. Of two closes at once the
    older may write its row last."""
    last = {}
    for r in every_row():
        if r["run"] not in last or r["closed"] >= last[r["run"]]["closed"]:
            last.pop(r["run"], None)
            last[r["run"]] = r
    return list(last.values())


def holds_run(folder):
    """An `open` cut off between its writes leaves one of the two: that is a run to resume, not a stranger's folder."""
    return any(os.path.isfile(os.path.join(folder, name)) for name in ("run.json", "events.jsonl"))


def stored_meta(folder):
    try:
        with open(os.path.join(folder, "run.json"), encoding="utf-8") as f:
            found = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(found, dict):
        return {}
    sessions = found.get("sessions")
    return {**{k: found[k] for k in ("topic", "task", "project") if isinstance(found.get(k), str)},
            "opened": found.get("opened") if is_epoch(found.get("opened")) else None,
            "sessions": [x for x in sessions if isinstance(x, str)] if isinstance(sessions, list) else []}


def meta_of(folder, events):
    """What the run is called, when it was opened and who held it: run.json, and
    what it does not say from the open events and the registry. The opening
    alone is never rebuilt: a later one taken for it would make every number wrong."""
    run = os.path.realpath(folder)
    stored = stored_meta(folder)
    opens = sorted([e for e in events if e["kind"] == "open"] + [o for o in openings() if o["run"] == run], key=lambda e: e["epoch"])
    said = lambda k: [e[k] for e in opens if isinstance(e.get(k), str) and e[k]]
    return {"run": run, "topic": stored.get("topic") or (said("topic") or [""])[0],
            **{k: stored.get(k) or (said(k) or [""])[-1] for k in ("task", "project")}, "opened": stored.get("opened"),
            "sessions": list(dict.fromkeys(stored.get("sessions", []) + [e["session"] for e in opens]))}


def window_of(meta, events):
    """(start, end) of the run: its opening in run.json and its last event, of
    any kind. Never until now: what a session does after its last note may
    belong to something else. None when run.json does not hold the opening."""
    if meta["opened"] is None:
        return None
    return meta["opened"], max([meta["opened"]] + [e["epoch"] for e in events])


def lock_of(folder):
    return os.path.join(folder, "close.lock")


def closing_since(folder):
    """(epoch the lock of a close was taken at or None, whether that close still counts as at work)"""
    path = lock_of(folder)
    try:
        since = int(os.stat(path).st_mtime)
        with open(path, encoding="utf-8", errors="replace") as f:
            said = f.read().split()
    except OSError:
        return None, False
    # cut off while it was written: the file's own time
    since = int(said[1]) if len(said) == 2 and re.fullmatch(r"[0-9]{1,10}", said[1]) else since
    return since, 0 <= time.time() - since < LOCK_S


@contextlib.contextmanager
def only_close(folder):
    """Yields None when this is the one close at work, else the epoch the other started at."""
    path, mine = lock_of(folder), f"{os.getpid()} {int(time.time())}"
    guard = None
    try:
        guard = os.open(folder, os.O_RDONLY)
        # Two that find the same old lock would each remove it, the second one
        # the lock the first has just taken: looking and taking is one step.
        fcntl.flock(guard, fcntl.LOCK_EX)
        since, at_work = closing_since(folder)
        if not at_work:
            if since is not None:
                os.unlink(path)
                print(f"the lock of a close that started {clock(since)} and never ended: taken over")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            try:
                os.write(fd, mine.encode())
            finally:
                os.close(fd)
    except OSError as e:
        # a lock that cannot be had must not cost the run its row
        print(f"the lock: {e}; closing without it")
        at_work, mine = False, None
    finally:
        if guard is not None:
            os.close(guard)
    try:
        yield since if at_work else None
    finally:
        if not at_work and mine:
            release(path, mine)


def release(path, mine):
    """Not the lock of a close that took this one over."""
    try:
        with open(path, encoding="utf-8") as f:
            own = f.read() == mine
        if own:
            os.unlink(path)
    except OSError as e:
        print(f"the lock: {e}")


def standing(run, events):
    last = events[-1] if events else None
    # the event is written before the work of the close, the row at its end
    closed = last and last["kind"] == "close"
    if closed and any(r["run"] == run and r.get("close") == last["id"] for r in every_row()):
        return "closed"
    since, at_work = closing_since(run)
    if at_work:
        return f"a close is running since {clock(since)}"
    if closed:
        return "closed without a row: that close was cut off, and another one writes it"
    return "open since its last event" + (f" at {clock(last['epoch'])}" if last else "")


def members(meta, events):
    """[(session, counted from)]: the one that opened the run from the opening,
    one that joined later from its first event here. None = nothing says when."""
    times = {}
    for e in events + [o for o in openings() if o["run"] == meta["run"]]:
        times[e["session"]] = min(e["epoch"], times.get(e["session"], e["epoch"]))
    return [(s, times.get(s) if n else meta["opened"]) for n, s in enumerate(meta["sessions"])]


def joined(meta, events):
    """What is counted of a run that more than one session wrote to, said next to the numbers, or None."""
    others = [f"{s[:8]} joined at {clock(since)}, counted from there" if since else
              f"{s[:8]} joined at ?, its earlier activity inside the window is counted" for s, since in members(meta, events)[1:]]
    guests = [s for s in dict.fromkeys(e["session"] for e in events) if s and s not in meta["sessions"]]
    others += [f"{s[:8]} wrote here without joining, not counted" for s in guests]
    return "; ".join([f"sessions: {len(meta['sessions']) + len(guests)}", *others]) if others else None


def idle_time(meta, events):
    """What the one window costs, said next to the numbers, or None."""
    times = sorted([meta["opened"]] * (meta["opened"] is not None) + [e["epoch"] for e in events])
    gaps = sum(b - a > IDLE_S for a, b in zip(times, times[1:]))
    closes = sum(e["kind"] == "close" for e in events)
    if not gaps and closes < 2:
        return None
    return (f"includes idle time: {gaps} gap(s) over {IDLE_S // 3600} h" + (f", closed {closes} times" if closes > 1 else "")
            + "; the wall time and anything the session did in between are inside the numbers")


def find_run(given, session):
    """(folder, events, malformed line numbers) of the run a command is about."""
    if given:
        folder = os.path.realpath(given)
    else:
        if not session:
            raise Refused("no session id: $CLAUDE_CODE_SESSION_ID is not set - give --session <id> or --run <folder>")
        own = [o for o in openings() if o["session"] == session]
        if not own:
            raise Refused(f"this session ({session}) opened no run: `recorder.py open <run folder> --topic <words>` first; "
                          "a run another session started is taken over with `recorder.py open <its folder> --resume`")
        folder = own[-1]["run"]
    if not holds_run(folder):
        raise Refused(f"no run in {folder}: there is no run.json and no events.jsonl")
    return (folder, *read_events(folder))


# ---- note: the text and its form

def stdin_text():
    # Nothing attached, or a pipe nobody writes to, must not hang the session.
    if sys.stdin.isatty() or not select.select([sys.stdin], [], [], 5)[0]:
        return ""
    return sys.stdin.buffer.read().decode("utf-8", "replace")


def flat(text):
    """One line without control characters: for a list item and for pm, which takes no NUL."""
    text = re.sub(r"[\s\x00-\x1f\x7f]+", " ", text).strip()
    return "" if text == "-" else text


def read_text(kind, text):
    """{"text": ...} or {"fields": {label: text}}; Refused says what is wrong.
    What is stored is what was given, without the newline the here-document
    ends with: a quoted command must read back as it was run."""
    lines = text.replace("\r\n", "\n").split("\n")
    if any(line.strip() == "EOF" for line in lines):
        raise Refused("the shell did not see the end of the text: EOF has spaces around it, and what followed it did not run")
    if kind not in LABELS:
        if not flat(text):
            raise Refused("the text is missing")
        return {"text": text[:-1] if text.endswith("\n") else text}
    labels, fields = LABELS[kind], {}
    named = ", ".join(f"'{label}:'" for label in labels)
    for line in lines:
        if not line.strip():
            continue
        m = re.match(rf"\s*[-*]?\s*({'|'.join(labels)})\s*:(.*)$", line, re.I | re.S)
        if not m:
            raise Refused(f"not one of the lines {named}: {flat(line)[:80]}")
        label = m.group(1).lower()
        if label in fields:
            raise Refused(f"'{label}:' stands there twice")
        fields[label] = m.group(2).lstrip(" \t")
    if not flat(fields.get(labels[0], "")):
        raise Refused(f"the '{labels[0]}:' line is missing")
    return {"fields": {k: v for k, v in fields.items() if flat(v)}}


def form(kind):
    need, may, what = KINDS[kind]
    shown = {"piece": "--piece <name>", "agent": "--agent <name>", "n": "--n <number>", "key": "--key <id>"}
    head = " ".join(["recorder.py note", kind, *(shown[o] for o in need), *(f"[{shown[o]}]" for o in may)])
    body = {"incident": "symptom: what it looked like before you knew the cause\n"
                        "assumed: what you wrongly concluded (no such thing: leave the line out)\n"
                        "cause: the verified cause (not verified: leave the line out)",
            "decision": "chosen: what you took\nrejected: the other option (none: leave the line out)\nwhy: one line"}.get(kind, "the text")
    return f"{head} <<'EOF'\n{body}\nEOF\n({what})"


def kinds_help():
    return ("The text comes on standard input through a quoted here-document, EOF at the left margin with nothing after it:\n\n"
            + form("check") + "\n" + form("decision") + "\n" + form("incident") + "\n\nkinds:\n"
            + "\n".join(f"  {k} {' '.join([f'--{o}' for o in need] + [f'[--{o}]' for o in may])}".rstrip() + f" - {what}"
                        for k, (need, may, what) in KINDS.items()))


def cmd_note(a, extra):
    if a.kind not in KINDS:
        raise Refused(f"unknown kind '{a.kind or ''}' - one of: {', '.join(KINDS)}")
    if extra:
        raise Refused(f"does not take {' '.join(extra)[:80]!r}; the text comes on standard input, never as an argument")
    need, may, _ = KINDS[a.kind]
    given = {k: getattr(a, k) for k in ("piece", "agent", "n", "key") if getattr(a, k) is not None}
    for k in need:
        if k not in given:
            raise Refused(f"'{a.kind}' needs --{k}")
    for k, value in given.items():
        if k not in need + may:
            raise Refused(f"'{a.kind}' takes no --{k}")
        if k == "n" and not re.fullmatch(r"[0-9]{1,6}", value):
            raise Refused(f"--n must be a whole number, got '{value}'")
        if k in ("piece", "agent") and not NAME.fullmatch(value):
            raise Refused(f"--{k} is a name without spaces, got '{value}'")
    said = read_text(a.kind, stdin_text())
    folder, events, _ = find_run(a.run, a.session)
    if a.kind in CLOSES:
        waiting = {e["id"] for e in still_open(events, CLOSES[a.kind])}
        if a.key not in waiting:
            raise Refused(f"no open {CLOSES[a.kind]} has the id '{a.key}' - open now: {', '.join(sorted(waiting)) or 'none'}")
    if "n" in given:
        given["n"] = int(given["n"])
    e = {"id": secrets.token_hex(4), "epoch": int(time.time()), "kind": a.kind, "session": a.session or "", **given, **said}
    append(os.path.join(folder, "events.jsonl"), e)
    follow = next((k for k, v in CLOSES.items() if v == a.kind), None)
    print(f"{a.kind} {e['id']} noted in {folder}" + (f"; when it is over: note {follow} --key {e['id']}" if follow else ""))
    return 0


# ---- open

def cmd_open(a, extra):
    if extra:
        raise Refused(f"does not take {' '.join(extra)[:80]!r}")
    if not a.session:
        raise Refused("no session id: $CLAUDE_CODE_SESSION_ID is not set - give --session <id>")
    folder = os.path.realpath(a.folder)
    known = holds_run(folder)
    if known and not a.resume:
        raise Refused(f"{folder} holds a run already: {meta_of(folder, read_events(folder)[0])['topic'] or '(no topic)'}. Nothing was written. "
                      "To continue that run: the same command with --resume. For a new run: another folder, of its own")
    if a.resume and not known:
        raise Refused(f"{folder} holds no run to resume. Nothing was written. For a new run leave --resume out")
    # run.json.<anything> is what an open that was cut off left behind
    if not known and os.path.isdir(folder) and any(not name.startswith("run.json.") for name in os.listdir(folder)):
        raise Refused(f"{folder} holds files of something else: name a folder of this run only")
    events, _ = read_events(folder)
    meta = meta_of(folder, events)
    topic = flat(a.topic or "")
    if not meta["topic"] and not topic:
        raise Refused("a new run needs --topic <words>" if not known else "the topic of this run is lost: give --topic <words>")
    if meta["topic"] and topic and topic != meta["topic"]:
        print(f"the topic stays: {meta['topic']}")
    now = int(time.time())
    meta.update(topic=meta["topic"] or topic, opened=meta["opened"] if known else now, sessions=list(dict.fromkeys(meta["sessions"] + [a.session])),
                **{k: flat(getattr(a, k) or "") or meta[k] for k in ("task", "project")})
    os.makedirs(folder, exist_ok=True)
    # run.json first and whole: cut off anywhere from here on, the folder is a run that --resume continues.
    write_whole(os.path.join(folder, "run.json"), json.dumps(meta, indent=1, ensure_ascii=False))
    append(os.path.join(folder, "events.jsonl"), {"id": secrets.token_hex(4), "epoch": now, "kind": "open", "session": a.session,
                                                  **{k: meta[k] for k in ("topic", "task", "project")}})
    append(os.path.join(home(), "opened.jsonl"), {"epoch": now, "session": a.session, "run": folder,
                                                  "topic": meta["topic"], "project": meta["project"]})
    events, bad = read_events(folder)
    print(f"run {'resumed' if known else 'opened'}: {meta['topic']} in {folder} ({len(events)} events so far)\n\n"
          + (ledger(folder, events, bad) if known else kinds_help()))
    return 0


# ---- ledger

def clock(epoch):
    return datetime.fromtimestamp(epoch).strftime("%m-%d %H:%M")


def still_open(events, kind):
    over = {e["key"] for e in events if CLOSES.get(e["kind"]) == kind}
    return [e for e in events if e["kind"] == kind and e["id"] not in over]


def words(e, limit=400):
    """An event's text on one line; the whole of it stays in events.jsonl."""
    f = e.get("fields")
    text = flat(e["text"] if f is None else "; ".join([f[LABELS[e["kind"]][0]]] + [f"{k}: {f[k]}" for k in LABELS[e["kind"]][1:] if f.get(k)]))
    return text if len(text) <= limit else text[:limit] + " [...]"


def pieces(events):
    """{piece: its events}, in the order they came up."""
    out = {}
    for e in events:
        if e.get("piece"):
            out.setdefault(e["piece"], []).append(e)
    return out


def ledger(folder, events, bad):
    meta = meta_of(folder, events)
    about = ", ".join(f"{k} {meta[k]}" for k in ("project", "task") if meta[k])
    out = [f"# Run: {meta['topic']}" + (f" ({about})" if about else ""),
           f"{folder} - opened {clock(meta['opened']) if meta['opened'] else '?'}, {len(events)} events, {len(meta['sessions'])} session(s); {standing(meta['run'], events)}"]
    if bad:
        out.append(f"{len(bad)} malformed line(s) of events.jsonl skipped: {', '.join(map(str, bad[:10]))}")

    def group(title, items):
        out.extend(["", f"## {title}" + ("" if items else ": none"), *items])

    vetoes = [f"- {clock(e['epoch'])}: " + e["text"].replace("\n", "\n  ") for e in events if e["kind"] == "veto"]
    group("The user's vetoes, word for word", vetoes)
    lines = []
    for name, own in pieces(events).items():
        last = {e["kind"]: e for e in own}
        found = [str(e["n"]) for e in own if e["kind"] == "round"]
        who = next((e["agent"] for e in reversed(own) if e.get("agent") and e["kind"] == "piece"), None)
        lines.append(f"- {name}" + (f" ({who})" if who else "") + (f": {words(last['piece'])}" if "piece" in last else ""))
        lines.append(f"  - last check: {clock(last['check']['epoch'])} {words(last['check'])}" if "check" in last else "  - not checked yet")
        if found:
            lines.append(f"  - {len(found)} review round(s), findings: {' -> '.join(found)}; last {clock(last['round']['epoch'])} {words(last['round'])}")
        if "redesign" in last:
            lines.append(f"  - redesigned {clock(last['redesign']['epoch'])}: {words(last['redesign'])}")
    group("Pieces", lines)
    for title, kind in (("Gates still open", "gate"), ("Drop-ins still open", "dropin")):
        group(title, [f"- [{e['id']}] {clock(e['epoch'])}: {words(e)}" for e in still_open(events, kind)])
    for title, kind in (("Promises: each is answered in the final report", "promise"), ("Decisions taken for the user", "decision")):
        group(title, [f"- {clock(e['epoch'])}: {words(e)}" for e in events if e["kind"] == kind])
    wrong = [f"- {clock(e['epoch'])} {e['kind']}{' ' + (e.get('piece') or e.get('agent') or '')}: {words(e)}" for e in events
             if e["kind"] in ("incident", "refuted", "inline")]
    group("What went wrong", wrong)
    return "\n".join(out)


# ---- close

def attempt(what, otherwise, do, *args):
    """One part that cannot be computed must not cost the run its row."""
    try:
        return do(*args)
    except Exception as e:
        print(f"{what}: not computed: {type(e).__name__}: {e}")
        return otherwise


def transcript_numbers(meta, events):
    """(numbers, None) or (None, why they are unknown)"""
    window = window_of(meta, events)
    if not window:
        return None, NO_WINDOW
    try:
        # Here and not at the top: a solo skill that is missing or broken must not stop a note.
        import run_numbers
        found = run_numbers.collect([(s, since or window[0]) for s, since in members(meta, events)], *window)
    except Exception as e:
        return None, f"not computed: {type(e).__name__}: {e}"
    return found, None if found else NO_TRANSCRIPT


def names_known(numbers):
    """Whether every round of a reviewer shows in the numbers, or the row, of a run."""
    return bool(numbers) and not numbers.get("numbers_unknown") and not numbers.get("agents_without_a_name")


def reviewers_told(numbers):
    """The count of reviewers, None when unknown."""
    n = numbers.get("reviewers")
    return f"at least {n}" if n is not None and numbers.get("agents_without_a_name") else n


def rounds_told(rounds, names):
    """The count of rounds on one line."""
    if rounds is None:
        return "?"
    n = f"{sum(len(p['findings']) for p in rounds.values())} in {len(rounds)}"
    return n if names else f"at least {n} (reviewer names not known)"


def rounds_of(events, numbers):
    """{piece: {findings: [per round], from: [per round]}}: every round that was
    noted or that a reviewer's name shows, in the order they came back. from:
    note, reviewer (the count is from the reviewer's own text) or name (nobody
    gave a count: None). None when no round was noted and no name was read or given."""
    notes, named = [e for e in events if e["kind"] == "round"], (numbers or {}).get("rounds_by_name")
    if named is None and not notes:
        return None
    named = named or {}
    out = {}
    for piece in dict.fromkeys([e["piece"] for e in notes] + list(named)):
        seen, left, place = [], [dict(r, place=r["returned"] or float("inf")) for r in named.get(piece, [])], float("inf")
        for r, later in reversed(list(zip(left, left[1:]))):
            r["place"] = min(r["place"], later["place"])
        # The newest note first, each takes the last reviewer that had returned by
        # then: a round nobody noted stays over, whichever one it was.
        for e in reversed([e for e in notes if e["piece"] == piece]):
            own = [r for r in left if r["name"] == e.get("agent")] or [r for r in left if r["returned"] and r["returned"] <= e["epoch"] + 1][-1:]
            if own:
                left.remove(own[0])
            place = own[0]["place"] if own else min(e["epoch"], place)
            seen.append((place, e["n"], "note"))
        seen += [(r["place"], r["findings"], "name" if r["findings"] is None else "reviewer") for r in reversed(left)]
        seen = sorted(reversed(seen), key=lambda r: r[0])
        out[piece] = {"findings": [n for _, n, _ in seen], "from": [source for _, _, source in seen]}
    return out


def rounds_since(rounds, events):
    """The rounds of a row with what was noted after its close. A late note is
    about the last round of its piece nobody had noted when it fits that one's
    count, else about a round the row does not have: never more than there were."""
    out = {p: {k: list(v[k]) for k in ("findings", "from")} for p, v in (rounds or {}).items()}
    for e in events:
        if e["kind"] != "round":
            continue
        piece = out.setdefault(e["piece"], {"findings": [], "from": []})
        if piece["from"] and piece["from"][-1] != "note" and piece["findings"][-1] in (None, e["n"]):
            piece["findings"].pop()
            piece["from"].pop()
        piece["findings"].append(e["n"])
        piece["from"].append("note")
    return out if out or rounds is not None else None


def encodable(text):
    """A line from elsewhere can hold half a character, which no program takes as an argument."""
    return text.encode("utf-8", "replace").decode("utf-8")


def incidents(meta, events, numbers):
    """What the journal gets: what was noted, and the reports the Stop hook sent back.
    Late reminders stay out: some are new work, and a journal that holds
    uncertain entries stops being read. Each entry carries the key it was born with, so a second close knows it again."""
    def entry(key, kind, epoch, about, what, false="", cause="", cost=0):
        when = datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M")
        session = (meta["sessions"] or ["unknown"])[0]
        said = {"key": key, "kind": kind, "symptom": " ".join(x for x in (when, meta["project"], about) if x) + f": {what}",
                "false": false, "cause": cause, "mark": f"[{session[:8]}:{key}]", "session": session}
        return {**{k: encodable(v) for k, v in said.items()}, "cost": cost}

    out = []
    for e in events:
        if e["kind"] in JOURNALED:
            f = e.get("fields") or {}
            out.append(entry(e["id"], e["kind"], e["epoch"], e.get("piece") or e.get("agent") or "run", flat(f.get("symptom") or e.get("text") or ""),
                             flat(f.get("assumed", "")), flat(f.get("cause", "")), e.get("n") or 0))
    for r in (numbers or {}).get("sent_back") or []:
        out.append(entry(r["key"], "report-sent-back", r["ts"], "run", "the Stop hook sent a report back: "
                         + re.sub(r"^Stop hook feedback:\s*", "", r["text"])[:300]))
    return list({e["key"]: e for e in out}.values())


def journal_of(a):
    config = {}
    try:
        with open(os.path.join(home(), "config.json"), encoding="utf-8") as f:
            config = json.load(f)
        config = config if isinstance(config, dict) else {}
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        print(f"config.json cannot be read: {e}")
    return a.journal or config.get("journal"), a.journal_project or config.get("journal_project")


def pm_root():
    return os.environ.get("PM_DATA_DIR") or os.path.expanduser("~/.claude/pm")


def project_folder(project):
    return os.path.join(pm_root(), project)


def journaled(name, project):
    """The marks the journal's entries end with."""
    found, _ = read_lines(os.path.join(project_folder(project), ".journal", f"{name}.jsonl"), lambda r: isinstance(r["symptom"], str))
    return {r["symptom"].split(" ")[-1] for r in found}


def write_journal(name, project, entries, work, dry):
    """How many of the entries are in the journal now, None without a journal."""
    if not name or not project:
        print(f"journal: none is set (config.json, or --journal and --journal-project): {len(entries)} incident(s) found, nothing written")
        return None
    until = time.time() + PM_BUDGET_S

    def pm(*args):
        r = subprocess.run(["pm", "journal", *args], capture_output=True, text=True, timeout=max(1, min(20, until - time.time())))
        said = (r.stderr or r.stdout).strip()
        return r.returncode, said.splitlines()[0] if said else f"pm exited {r.returncode}"

    have = journaled(name, project)
    todo = [e for e in entries if e["mark"] not in have]
    written = 0
    try:
        code, said = pm("show", name, "-p", project, "--limit", "1")
        if code:
            print(f"journal: {name} in {project} cannot be used ({said}): {len(entries)} incident(s) found, nothing written")
            return None
        for e in [] if dry else todo:
            args = ["add", name, "-p", project, f"--symptom={e['symptom']} {e['mark']}", f"--tag={e['kind']}", f"--session={e['session']}"]
            args += [f"--tag={work}"] if work else []
            args += [f"--{flag}={e[flag]}" for flag in ("false", "cause", "cost") if e[flag]]
            code, said = pm(*args)
            written += not code
            if code:
                print(f"NOT journaled: {e['symptom']}: {said}")
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"journal: pm could not be used: {e}")
    print(f"journal {name} in {project}: {len(entries)} incident(s) found, {len(entries) - len(todo)} already there, "
          + (f"{len(todo)} to write" if dry else f"{written} written"))
    return len(entries) - len(todo) + written


FROM_TRANSCRIPTS = (
    "wall_min", "agent_running_min", "agents", "agents_without_a_name", "roles", "reviewers", "main_weighted_k", "agents_weighted_k", "main_peak_ctx_k",
    "compactions_main", "compactions_agents", "messages", "messages_to_busy", "busy_wait_median_min", "busy_wait_max_min", "deliveries_not_seen",
    "user_messages", "user_messages_agent_running", "returns", "returns_then_own_command")


def make_row(meta, events, numbers, unknown, closing):
    got, window = numbers or {}, window_of(meta, events)
    return {**meta, "closed": closing["epoch"], "close": closing["id"], **{k: got.get(k) for k in FROM_TRANSCRIPTS},
            "wall_min": round((window[1] - window[0]) / 60) if window else None, "numbers_unknown": unknown,
            "idle_time": idle_time(meta, events), "joined": joined(meta, events),
            "late_reminders": len(got["late_reminders"]) if numbers else None,
            "reports_sent_back": len(got["sent_back"]) if numbers else None,
            "rounds": rounds_of(events, numbers),
            "recorded": {k: sum(e["kind"] == k for e in events) for k in KINDS}}


def found_by(agent):
    return agent["findings"] if agent["findings"] is not None else "unknown" if agent["reviewer"] is not False else ""


def remarks(row):
    """What belongs next to the numbers wherever they are shown."""
    return [x for x in (row.get("numbers_unknown") and f"numbers unknown: {row['numbers_unknown']}", row.get("idle_time"), row.get("joined")) if x]


def no_wait(key, row):
    """A median of nothing: the messages are known, and none of them waited."""
    return key.startswith("busy_wait") and row.get(key) is None and row.get("messages_to_busy") is not None


def summary(row, numbers, entries, state):
    show_ = lambda v: "unknown" if v is None else json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
    out = [f"# {row['topic']}: the run in numbers", "", f"Closed {datetime.fromtimestamp(row['closed']):%Y-%m-%d %H:%M}. "
           "Tokens are weighted (input 1, cache write 1.25, cache read 0.1, output 5), in thousands.",
           *(f"- {r}" for r in remarks(row)), "", "| | |", "|---|---|"]
    out += [f"| {k} | {'none' if no_wait(k, row) else show_(v)} |" for k, v in {**row, "reviewers": reviewers_told(row), "rounds": rounds_told(row["rounds"], names_known(row))
            + (f": {show_(row['rounds'])}" if row["rounds"] else "")}.items() if k not in ("closed", "close", "topic", "numbers_unknown", "idle_time", "joined")]
    if numbers:
        out += ["", "## Agents", "", "| agent | weighted k | calls | running min | compactions | peak context k | findings |", "|---|---|---|---|---|---|---|"]
        out += [f"| {a['name']} | {a['weighted_k']} | {a['calls']} | {a['running_min']} | {a['compactions']} | {a['peak_ctx_k']} | "
                f"{found_by(a)} |" for a in numbers["agent_list"]]
        out += ["", "## Messages whose delivery was not seen", "",
                *([f"- {clock(m['ts'])} to {m['to']}" + (", working then" if m["busy"] else "") for m in numbers["not_seen"]] or ["none"])]
        out += ["", "## Late reminders", "", f"The close journals none of these: {REMINDER_NOTE}", "",
                *([f"- {clock(r['ts'])} to {r['to']}, after the one from {clock(r['first_ts'])}, read {clock(r['delivered'])}" for r in numbers["late_reminders"]] or ["none"])]
    out += ["", "## Incidents", "", *([f"- [{e['kind']}] {e['symptom']}" + (f"; cause: {e['cause']}" if e["cause"] else "") for e in entries] or ["none"])]
    return "\n".join(out) + "\n\n" + state.replace("\n## ", "\n### ").replace("# Run: ", "## The ledger: ", 1) + "\n"


def cmd_close(a, extra):
    if extra:
        raise Refused(f"does not take {' '.join(extra)[:80]!r}")
    folder, events, bad = find_run(a.run, a.session)
    if a.dry_run:
        return close(a, folder, events, bad)
    with only_close(folder) as since:
        if since is None:
            return close(a, folder, events, bad)
        print(f"a close is already running since {clock(since)}: nothing was written")
        return 0


def close(a, folder, events, bad):
    closing = {"id": secrets.token_hex(4), "epoch": int(time.time()), "kind": "close", "session": a.session or ""}
    if not a.dry_run:
        # Before the slow part: a note made meanwhile stands after the close, and
        # the run is open again instead of closed with a note that is in no row.
        attempt("the close event", None, append, os.path.join(folder, "events.jsonl"), closing)
        events, bad = read_events(folder)
    upto = next((i for i, e in enumerate(events) if e["id"] == closing["id"]), len(events))
    events = events[:upto] + [closing]
    meta = meta_of(folder, events)
    numbers, unknown = transcript_numbers(meta, events)
    row = make_row(meta, events, numbers, unknown, closing)
    for remark in remarks(row):
        print(remark if remark.startswith("numbers") else f"numbers of the run: {remark}")
    entries = attempt("incidents", [], incidents, meta, events, numbers)
    name, project = attempt("the journal's name", (None, None), journal_of, a)
    written = attempt("the journal", None, write_journal, name, project, entries, encodable(meta["project"]), a.dry_run)
    row.update(incidents_found=len(entries) if numbers else None, incidents_written=written, malformed_events=len(bad))
    if a.dry_run:
        print("\nthe row:\n" + json.dumps(row, indent=1, ensure_ascii=False))
        print("\nthe incidents:\n" + ("\n".join(f"[{e['kind']}] {e['symptom']} {e['mark']}" for e in entries) or "none"))
        print(f"\ndry run: nothing was written; the close writes this row to {os.path.join(home(), 'runs.jsonl')} and {os.path.join(folder, 'summary.md')}")
        return 0
    append(os.path.join(home(), "runs.jsonl"), row)
    print(f"run recorded in {os.path.join(home(), 'runs.jsonl')}")

    def write_summary():
        write_whole(os.path.join(folder, "summary.md"), summary(row, numbers, entries, ledger(folder, events, bad)))
        print(f"summary: {os.path.join(folder, 'summary.md')}")
    attempt("summary.md", None, write_summary)
    return 0


# ---- show

def state_of(row):
    if not holds_run(row["run"]):
        return "closed, run folder gone"
    return standing(row["run"], read_events(row["run"])[0])


def line_of(row):
    v = lambda k: "?" if row.get(k) is None else row[k]
    return [datetime.fromtimestamp(row["closed"]).strftime("%Y-%m-%d %H:%M"), str(v("project"))[:18] or "-", str(v("topic")).replace("|", "/")[:30],
            f"{v('wall_min')}/{v('agent_running_min')}", f"{v('agents')} ({'?' if reviewers_told(row) is None else reviewers_told(row)})", rounds_told(row.get("rounds"), names_known(row)),
            f"{v('main_weighted_k')}+{v('agents_weighted_k')}", f"{v('compactions_main')}+{v('compactions_agents')}",
            f"{v('messages')} ({v('messages_to_busy')})", f"{v('user_messages')} ({v('user_messages_agent_running')})", str(v("reports_sent_back")),
            f"{v('incidents_found')}/{v('incidents_written')}", "; ".join([state_of(row), *remarks({**row, "idle_time": (row.get("idle_time") or "").split(";")[0]})])]


HEAD = ["closed", "project", "topic", "min wall/agents", "agents (rev.)", "rounds in pieces", "weighted k", "compactions",
        "messages (busy)", "user (mid-run)", "sent back", "incidents found/journaled", "state"]


def cmd_show(a, extra):
    if extra or not re.fullmatch(r"[0-9]+", a.count):
        raise Refused("takes one whole number")
    found = rows()
    shown = [line_of(r) for r in found[max(0, len(found) - int(a.count)):]]
    if not shown:
        print("no runs recorded yet")
        return 0
    for cells in [HEAD, ["---"] * len(HEAD), *shown]:
        print("| " + " | ".join(cells) + " |")
    return 0


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused(message)


def parser():
    top = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    sub = top.add_subparsers(dest="command", required=True, parser_class=Parser)
    raw = dict(formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    which = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    which.add_argument("--session", default=os.environ.get("CLAUDE_CODE_SESSION_ID"))
    run = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    run.add_argument("--run", help="the run folder, when it is not the one this session opened last")
    p = sub.add_parser("open", parents=[which], **raw)
    p.add_argument("folder")
    for option in ("--topic", "--task", "--project"):
        p.add_argument(option)
    p.add_argument("--resume", action="store_true", help="continue the run this folder holds")
    p = sub.add_parser("note", parents=[which, run], description=kinds_help(), **raw)
    p.add_argument("kind")
    for option in ("--piece", "--agent", "--n", "--key"):
        p.add_argument(option)
    sub.add_parser("ledger", parents=[which, run], **raw)
    p = sub.add_parser("close", parents=[which, run], **raw)
    p.add_argument("--journal")
    p.add_argument("--journal-project")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("show", **raw)
    p.add_argument("count", nargs="?", default="20")
    return top


def cmd_ledger(a, extra):
    if extra:
        raise Refused(f"does not take {' '.join(extra)[:80]!r}")
    print(ledger(*find_run(a.run, a.session)))
    return 0


def print_anything():
    """A character the output cannot hold must not cost the whole of it."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


def main(argv):
    print_anything()
    try:
        a, extra = parser().parse_known_args(argv)
        return {"open": cmd_open, "note": cmd_note, "ledger": cmd_ledger, "close": cmd_close, "show": cmd_show}[a.command](a, extra)
    except Refused as why:
        print(f"recorder.py: {why}", file=sys.stderr)
        if argv[:1] == ["note"]:
            kind = next((x for x in argv[1:] if x in KINDS), None)
            print("Nothing was noted. The form:\n" + (form(kind) if kind else kinds_help()), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
