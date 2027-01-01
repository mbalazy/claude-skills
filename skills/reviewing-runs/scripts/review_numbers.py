#!/usr/bin/env python3
"""review_numbers.py - the numbers of one finished run or session, for its review. Read-only.

usage: review_numbers.py [latest | <session id or name> | <run folder>] [--project <slug>] [--json | --last-message]

The kind of run is decided here, in this order:
  recorded    the orchestrating skill's recorder knows it ($ORCHESTRATING_DIR,
              else ~/.claude/orchestrating): numbers from the transcripts while
              they are on disk, else from the row written at its close, and
              everything that was noted while it ran
  unrecorded  the session loaded the orchestrating skill and recorded nothing:
              transcripts only, and what only a note could tell is printed as
              "not recorded", never as zero
  session     any other session: transcript numbers only
A recorded run is counted from its opening to its last event; its final report
comes after that and is in no number. Numbers from a row are those of its close:
what was noted later is listed on its own, and a round noted later is counted.
`latest` is the run opened last, and with no recorded run the newest session
that loaded the skill. --last-message prints the last text of the turn in which
the run was first closed: its final report. "unknown" = the source is gone.
How the approximate numbers are made: run_numbers.py of the orchestrating skill.
"""
import argparse
import contextlib
import io
import json
import os
import re
import shlex
import sys
from datetime import datetime

# realpath: the skill is installed as a link, its sibling is found in the repo.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "orchestrating", "scripts"))
import recorder
import run_numbers
import shift_counts

ALWAYS = float("inf")
GONE = "unknown: the run folder is gone"
FOLDER_GONE = "closed, run folder gone"


def every_transcript():
    """All sessions, newest first. An empty id is the pattern that fits every name."""
    return shift_counts.transcripts("")


def session_of(path):
    return os.path.basename(path)[:-len(".jsonl")]


def first_load(path):
    """(epoch the orchestrating skill was loaded at, whether a person ran the session)"""
    for r, ts, _, _ in shift_counts.records([(path, "coordinator", 0, ALWAYS)], lambda line: run_numbers.SKILL in line):
        if run_numbers.loads_skill(r):
            return ts, "sdk" not in str(r.get("entrypoint"))
    return None, False


def by_name(name):
    """The newest session with this /rename name."""
    for path in every_transcript():
        for r in lines_with(path, json.dumps(name, ensure_ascii=False)):
            if name in (r.get("customTitle"), r.get("agentName")):
                return session_of(path)
    return None


def lines_with(path, needle):
    # Title records carry no timestamp, so shift_counts.records skips them.
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if needle in line:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict):
                    yield r


def last_time(session):
    """Epoch of the session's last record, None without a transcript."""
    return max((ts for path in shift_counts.transcripts(session) for _, ts, _, _ in shift_counts.records([(path, "coordinator", 0, ALWAYS)])), default=None)


def final_report(found):
    """The last text of the turn in which the run was closed for the first time,
    never closed: of the turn of its last other event. Whoever closes it again
    later does not move it. A close is the run's own only when one of its sessions
    made it before going on to something else: a review, or another run."""
    sessions = found["meta"]["sessions"]
    own = [e for e in found["events"] if e["session"] in sessions]
    work = [e for e in own if e["kind"] != "close"]
    first = next((n for n, e in enumerate(found["events"]) if e["kind"] == "close"), None)
    if first is not None and found["events"][first] in own:
        closing = found["events"][first]
        before = [e["epoch"] for e in found["events"][:first] if e["session"] == closing["session"]]
        if went_on(closing["session"], max(before, default=found["window"][0]), found["folder"]) > closing["epoch"] + 1:
            work = [closing]
    at, session = (work[-1]["epoch"], work[-1]["session"]) if work else (found["window"][0], sessions[0])
    end, last = went_on(session, at, found["folder"]), None
    for path in shift_counts.transcripts(session):
        for r, ts, _, _ in shift_counts.records([(path, "coordinator", 0, end)]):
            # Events have whole seconds.
            if ts > at + 1 and by_a_person(r):
                break
            said = run_numbers.text_of(r).strip() if r.get("type") == "assistant" else ""
            if said and (not last or ts >= last[0]):
                last = ts, said
            elif by_a_person(r):
                last = None
    return last[1] if last else None


def by_a_person(r):
    return r.get("type") == "user" and (r.get("origin") or {}).get("kind") == "human" and not r.get("isMeta")


def went_on(session, since, folder):
    """Epoch the session loaded reviewing-runs or opened another run, the first after `since`."""
    loads = [ts for path in shift_counts.transcripts(session) for r, ts, _, _ in shift_counts.records(
        [(path, "coordinator", since + 1, ALWAYS)], lambda line: "reviewing-runs" in line) if run_numbers.loads_skill(r, "reviewing-runs")]
    return min(loads + [o["epoch"] for o in recorder.openings() if o["session"] == session and o["run"] != folder and o["epoch"] > since], default=ALWAYS)


def in_journal(found, numbers):
    """How many of the run's incidents the journal holds, None when it cannot be read."""
    try:
        # its words about a broken config.json are for a close
        with contextlib.redirect_stdout(io.StringIO()):
            name, project = recorder.journal_of(argparse.Namespace(journal=None, journal_project=None))
        if not name or not project:
            return None
        # A journal has no file before its first entry; without its project there is none to read.
        os.stat(recorder.project_folder(project))
        have = recorder.journaled(name, project)
    except (OSError, TypeError, ValueError):
        return None
    return sum(e["mark"] in have for e in recorder.incidents(found["meta"], found["events"], numbers))


def recorded(folder):
    row = next((r for r in recorder.rows() if r["run"] == folder), None)
    if not recorder.holds_run(folder):
        meta = {k: row.get(k) or default for k, default in (("topic", ""), ("project", ""), ("sessions", []))}
        return {"mode": "recorded", "folder": folder, "meta": meta, "events": None, "malformed": 0, "row": row, "window": None, "lost": None}
    events, bad = recorder.read_events(folder)
    meta = recorder.meta_of(folder, events)
    window = recorder.window_of(meta, events)
    return {"mode": "recorded", "folder": folder, "meta": meta, "events": events, "malformed": len(bad), "row": row, "window": window,
            "lost": None if window else recorder.NO_WINDOW}


def transcript_only(session):
    paths = shift_counts.transcripts(session)
    if not paths:
        return None
    session, start = session_of(paths[0]), first_load(paths[0])[0]
    mode = "session" if start is None else "unrecorded"
    if start is None:
        start = next((ts for _, ts, _, _ in shift_counts.records([(paths[0], "coordinator", 0, ALWAYS)])), None)
    if start is None:
        return None
    return {"mode": mode, "folder": None, "meta": {"topic": "", "project": "", "sessions": [session]}, "events": None, "malformed": 0,
            "row": None, "window": (start, last_time(session)), "lost": None}


def known_openings(project):
    """The openings of runs that are still there: as a folder or as a row."""
    rows = {r["run"] for r in recorder.rows()}
    return [o for o in recorder.openings() if (not project or o.get("project") == project)
            and (o["run"] in rows or recorder.holds_run(o["run"]))]


def transcripts_of(project):
    return (path for path in every_transcript() if not project or project in os.path.basename(os.path.dirname(path)))


def run_by_a_person(path):
    return next(("sdk" not in str(r["entrypoint"]) for r, _, _, _ in shift_counts.records([(path, "coordinator", 0, ALWAYS)]) if r.get("entrypoint")), True)


def title_of(session):
    """The /rename name of a session, else its folder."""
    path = next(iter(shift_counts.transcripts(session)), None)
    if not path:
        return ""
    title = None
    for r in lines_with(path, '"customTitle"'):
        title = r.get("customTitle") or title
    return title or os.path.basename(os.path.dirname(path)).strip("-")


def newest_of_each(project, other_kind):
    """[recorded, unrecorded, plain], each the newest one or None. Plain is no
    session that `other_kind` knows, nor the one that asks: it is not finished."""
    known, taken = known_openings(project), {o["session"] for o in recorder.openings()}
    unrecorded = plain = None
    for path in transcripts_of(project):
        session = session_of(path)
        if session in taken:
            continue
        start, person = first_load(path)
        if start and person and not unrecorded:
            unrecorded = transcript_only(session)
        if not start and not plain and session != os.environ.get("CLAUDE_CODE_SESSION_ID") and run_by_a_person(path) and not other_kind(session):
            plain = transcript_only(session)
        if unrecorded and plain:
            break
    return [recorded(known[-1]["run"]) if known else None, unrecorded, plain]


def find(target, project):
    """What `target` means, or None."""
    rows = {r["run"] for r in recorder.rows()}
    if recorder.holds_run(target) or os.path.realpath(target) in rows:
        return recorded(os.path.realpath(target))
    known = known_openings(project)
    if target == "latest":
        if known:
            return recorded(known[-1]["run"])
        return next((transcript_only(session_of(path)) for path in transcripts_of(project) if all(first_load(path))), None)
    sid = target if re.fullmatch(r"[0-9a-f]{8}[0-9a-f-]*", target) else by_name(target)
    own = [o for o in known if sid and o["session"].startswith(sid)]
    return recorded(own[-1]["run"]) if own else transcript_only(sid) if sid else None


def review(found):
    """Everything the review reads, as one dict. None = unknown, "not recorded" = nobody could have noted it."""
    window, sessions, events, row = found["window"], found["meta"]["sessions"], found["events"], found["row"]
    since = recorder.members(found["meta"], events) if events is not None else [(s, None) for s in sessions]
    numbers = run_numbers.collect([(s, start or window[0]) for s, start in since], *window) if window else None
    empty = f", which has no numbers: {row['numbers_unknown']}" if row and row.get("numbers_unknown") else ""
    source = "transcripts" if numbers else (
        f"the row written at {clock(row['closed'])}{empty}; the window cannot be recomputed: {found['lost']}" if row and found["lost"] else
        f"nothing: {found['lost']}" if found["lost"] else f"the row of the close at {clock(row['closed'])}{empty}" if row else "nothing: the transcripts are gone and no close left a row")
    got = {k: (numbers or row or {}).get(k) for k in recorder.FROM_TRANSCRIPTS}
    lists = numbers or {}
    # What came after the close whose row gives the numbers is in none of them.
    place = next((n for n, e in enumerate(events or []) if row and e["id"] == row.get("close")), None)
    later = [] if numbers or not row else [e for n, e in enumerate(events or []) if (n > place if place is not None else e["epoch"] > row["closed"])]
    out = {"mode": found["mode"], "folder": found["folder"], "topic": found["meta"]["topic"], "project": found["meta"]["project"],
           "sessions": sessions, "start": window[0] if window else (row or {}).get("opened"),
           "end": window[1] if window and (numbers or not row) else (row or {}).get("closed"), "numbers_from": source, "numbers": got,
           "sent_back": lists.get("sent_back"), "agents": lists.get("agent_list"), "last_message": lists.get("last_text")}
    counts = {"reports_sent_back": len(lists["sent_back"]) if numbers else (row or {}).get("reports_sent_back"),
              "late_reminders": len(lists["late_reminders"]) if numbers else (row or {}).get("late_reminders")}
    got.update(counts)
    if found["mode"] == "session":
        got.pop("late_reminders")
        return out
    out["late_reminders"], out["not_seen"] = lists.get("late_reminders"), lists.get("not_seen")
    out["rounds"] = recorder.rounds_since(row.get("rounds"), later) if row and not numbers else recorder.rounds_of(events or [], numbers)
    out["rounds_told"] = recorder.rounds_told(out["rounds"], recorder.names_known(numbers or row) and not later)
    out["reviewers_without_round"] = lists.get("reviewers_without_round")
    if events and numbers:
        out["last_message"] = final_report(found)
    for k, remark in (("idle_time", recorder.idle_time), ("joined", recorder.joined)):
        out[k] = (row or {}).get(k) if row and not numbers else remark(found["meta"], events) if events and window else None
    out["after_last_close"] = [f"{recorder.clock(e['epoch'])} {e['kind']}: {e['session'][:8] if e['kind'] in ('open', 'close') else recorder.words(e)}" for e in later]
    if events is None:
        out["state"] = FOLDER_GONE if row else None
        gone = GONE if found["mode"] == "recorded" else "not recorded"
        out.update(dict.fromkeys(("recorded", "dropins", "promises", "incidents"), gone))
        if row:
            out["recorded"] = row.get("recorded")
            out["incidents"] = {"found": row.get("incidents_found"), "journaled": row.get("incidents_written"), "in_journal": None, "list": None}
        return out
    done = {e["key"]: e["epoch"] for e in events if e["kind"] == "dropin-done"}
    out.update(
        state=recorder.standing(found["folder"], events), malformed_events=found["malformed"],
        recorded={k: sum(e["kind"] == k for e in events) for k in recorder.KINDS},
        dropins=[{"id": e["id"], "at": e["epoch"], "text": recorder.words(e),
                  "minutes_to_done": round((done[e["id"]] - e["epoch"]) / 60) if e["id"] in done else None} for e in events if e["kind"] == "dropin"],
        promises=[recorder.words(e) for e in events if e["kind"] == "promise"],
        incidents={"found": (row or {}).get("incidents_found"), "journaled": (row or {}).get("incidents_written"), "in_journal": in_journal(found, numbers),
                   "list": [f"[{e['kind']}] {e['symptom']}" for e in recorder.incidents(found["meta"], events, numbers)]})
    return out


def table(head, lines):
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(str(c) for c in line) + " |" for line in lines]


def known(value):
    return "unknown" if value is None else ", ".join(f"{k} {n}" for k, n in value.items()) if isinstance(value, dict) else value


def clock(t):
    return "?" if t is None else datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")


def show(r):
    title = {"recorded": "orchestrated run, recorded", "unrecorded": "orchestrated run, not recorded", "session": "plain session"}[r["mode"]]
    out = [f"# {r['topic'] or ', '.join(s[:8] for s in r['sessions'])}: {title}", "",
           f"{clock(r['start'])} to {clock(r['end'])}; session(s) {', '.join(r['sessions'])}" + (f"; folder {r['folder']}" if r["folder"] else ""),
           f"Numbers from: {r['numbers_from']}. Tokens are weighted, in thousands.",
           *(f"The numbers: {x}." for x in recorder.remarks(r))]
    if r.get("state"):
        out.append(f"State: {r['state']}.")
        if r["state"] not in ("closed", FOLDER_GONE) and not r["state"].startswith("a close is running"):
            out.append(f"Only if the user asks for it: python3 {shlex.quote(os.path.realpath(recorder.__file__))} close --run {shlex.quote(r['folder'])}")
    if r["folder"] and r["promises"] == GONE:
        out.append("The run folder is gone: of what was noted only the counts in the row are left.")
    if r.get("malformed_events"):
        out.append(f"{r['malformed_events']} malformed line(s) of events.jsonl skipped.")
    if r.get("after_last_close"):
        out += ["", f"after the last close: {len(r['after_last_close'])} event(s)", *(f"- {x}" for x in r["after_last_close"])]
    hidden = ("returns", "returns_then_own_command") if r["mode"] == "session" else ()
    out += ["", *table(("number", "value"), [(k, "none" if recorder.no_wait(k, r["numbers"]) else known(v)) for k, v in {**r["numbers"], "reviewers": recorder.reviewers_told(r["numbers"])}.items() if k not in hidden])]
    if r["mode"] != "session":
        out += ["", "## Review rounds", ""]
        rounds = r["rounds"]
        if rounds is None:
            out.append("not known: no round was noted, and no name of an agent tells one")
        elif not rounds:
            out.append("none seen")
        else:
            out += table(("piece", "findings per round", "from"), [(p, " -> ".join(str(known(n)) for n in v["findings"]), " -> ".join(v["from"])) for p, v in rounds.items()])
            if any(None in v["findings"] for v in rounds.values()):
                out += ["", "unknown: the reviewer's final message has no line `FINDINGS: <n>`, and no round was noted"]
            last = [v["findings"][-1] for v in rounds.values() if len(v["findings"]) > 1]
            out += ["", f"{r['rounds_told']}: rounds in pieces." if r["rounds_told"].startswith("at least") else f"{len(rounds)} piece(s) reviewed, {len(last)} went to a second round, {sum(bool(n) for n in last)} of those still had findings in the last one, unknown for {last.count(None)}."]
        if r["reviewers_without_round"]:
            out.append(f"Reviewers whose name gives no round, not in the table: {', '.join(r['reviewers_without_round'])}")
        again = [a for a in r["agents"] or [] if re.search(r"-v\d+(?:-|$)", a["name"])]
        if again:
            out.append(f"Agents named for a redesign (-v<n>): {len(again)}, {sum(a['weighted_k'] for a in again)}k")
        out += ["", "## Noted while it ran", "", known(r["recorded"])]
        for name, key in (("Drop-ins", "dropins"), ("Promises: compare with the last message", "promises")):
            items = r[key]
            out += ["", f"## {name}", "", *([items] if isinstance(items, str) else ["none noted"] if not items else
                    [f"- {clock(i['at'])} {i['text']} - " + ("no done noted" if i["minutes_to_done"] is None else f"done after {i['minutes_to_done']} min")
                     if isinstance(i, dict) else f"- {i}" for i in items])]
        out += ["", "## Messages: delivery not seen", "", *(["unknown"] if r["not_seen"] is None else
                [f"- {clock(m['ts'])} to {m['to']}" + (", working then: counted in messages_to_busy, without a wait" if m["busy"] else "")
                 for m in r["not_seen"]] or ["none"])]
        out += ["", "## Late reminders", "", f"The close journals none of these: {recorder.REMINDER_NOTE}", "", *(["unknown"] if r["late_reminders"] is None else [f"- {clock(m['ts'])} to {m['to']}: the message it follows was sent {clock(m['first_ts'])[11:]}, read {clock(m['delivered'])[11:]}"
                                                 for m in r["late_reminders"]] or ["none"])]
        found = r["incidents"]
        out += ["", "## Incidents", "", *([found] if isinstance(found, str) else [f"At the close: {known(found['found'])} found, {known(found['journaled'])} in the journal."]
                                         + ([GONE] if found["list"] is None else [
                                             f"Now {len(found['list'])}, of which {'not known' if found['in_journal'] is None else found['in_journal']} in the journal:",
                                             *([f"- {i}" for i in found["list"]] or ["- none"])]))]
    out += ["", "## Reports the Stop hook sent back", "", *(["unknown"] if r["sent_back"] is None else [f"- {clock(s['ts'])} {s['text'][:200]}" for s in r["sent_back"]] or ["none"])]
    if r["agents"]:
        out += ["", "## Agents, the most expensive first", "", *table(
            ("agent", "weighted k", "calls", "running min", "compactions", "peak context k", "findings"),
            [(a["name"], a["weighted_k"], a["calls"], a["running_min"], a["compactions"], a["peak_ctx_k"], recorder.found_by(a))
             for a in sorted(r["agents"], key=lambda a: -a["weighted_k"])])]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?", default="latest")
    ap.add_argument("--project")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--last-message", action="store_true")
    a = ap.parse_args()
    recorder.print_anything()
    found = find(a.target, a.project)
    if not found:
        print(f"nothing found for {a.target!r}" + (f" in project {a.project}" if a.project else "")
              + ": no recorded run and no transcript on disk (Claude Code removes old ones)", file=sys.stderr)
        return 2
    r = review(found)
    print(json.dumps(r, indent=1, ensure_ascii=False) if a.json else r["last_message"] or "unknown" if a.last_message else show(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
