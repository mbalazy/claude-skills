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
comes after that and is in no number.
`latest` is the run opened last, and with no recorded run the newest session
that loaded the skill. --last-message prints the last text the session wrote in
the run: its final report. "unknown" = the source is gone.
How the approximate numbers are made: run_numbers.py of the orchestrating skill.
"""
import argparse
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
    """The last text a session of the run wrote up to the end of the window, or in
    the turn of its own last event: the report comes after the close, so no number
    holds it. A session that only wrote here is no session of the run, and what
    follows the load of reviewing-runs or the opening of another run is not its work."""
    own = [e for e in found["events"] if e["session"] in found["meta"]["sessions"]]
    texts = []
    for session in found["meta"]["sessions"]:
        mine = [e["epoch"] for e in own if e["session"] == session]
        noted = max([e["epoch"] for e in own if e["session"] == session and e["kind"] != "close"] or [found["window"][0]])
        ends = [o["epoch"] for o in recorder.openings() if o["session"] == session and o["run"] != found["folder"] and o["epoch"] > noted]
        for path in shift_counts.transcripts(session):
            turn_over, last = not own or own[-1]["session"] != session, None
            for r, ts, _, _ in shift_counts.records([(path, "coordinator", found["window"][0], min(ends, default=ALWAYS))]):
                human = r.get("type") == "user" and (r.get("origin") or {}).get("kind") == "human" and not r.get("isMeta")
                turn_over = turn_over or human and ts > mine[-1] + 1
                if ts > found["window"][1] + 1 and turn_over or ts > noted and run_numbers.loads_skill(r, "reviewing-runs"):
                    break
                if r.get("type") == "assistant" and run_numbers.text_of(r).strip():
                    last = (ts, run_numbers.text_of(r).strip())
            texts += [last] if last else []
    return max(texts)[1] if texts else None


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


def find(target, project):
    """What `target` means, or None."""
    rows = {r["run"] for r in recorder.rows()}
    if recorder.holds_run(target) or os.path.realpath(target) in rows:
        return recorded(os.path.realpath(target))
    known = [o for o in recorder.openings() if (not project or o.get("project") == project)
             and (o["run"] in rows or recorder.holds_run(o["run"]))]
    if target == "latest":
        if known:
            return recorded(known[-1]["run"])
        for path in every_transcript():
            if project and project not in os.path.basename(os.path.dirname(path)):
                continue
            start, person = first_load(path)
            if start and person:
                return transcript_only(session_of(path))
        return None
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
        f"nothing: {found['lost']}" if found["lost"] else f"the row of the close at {clock(row['closed'])}{empty}" if row else "nothing: the transcripts are gone and the run was never closed")
    got = {k: (numbers or row or {}).get(k) for k in recorder.FROM_TRANSCRIPTS}
    lists = numbers or {}
    out = {"mode": found["mode"], "folder": found["folder"], "topic": found["meta"]["topic"], "project": found["meta"]["project"],
           "sessions": sessions, "start": window[0] if window else (row or {}).get("opened"),
           "end": window[1] if window else (row or {}).get("closed"), "numbers_from": source, "numbers": got,
           "sent_back": lists.get("sent_back"), "agents": lists.get("agent_list"), "last_message": lists.get("last_text")}
    counts = {"reports_sent_back": len(lists["sent_back"]) if numbers else (row or {}).get("reports_sent_back"),
              "late_reminders": len(lists["late_reminders"]) if numbers else (row or {}).get("late_reminders")}
    got.update(counts)
    if found["mode"] == "session":
        got.pop("late_reminders")
        return out
    out["late_reminders"], out["not_seen"] = lists.get("late_reminders"), lists.get("not_seen")
    out["rounds"] = recorder.rounds_of(events or [], numbers) if numbers or not row and events else (row or {}).get("rounds")
    out["rounds_told"] = recorder.rounds_told(out["rounds"], numbers or row and not row.get("numbers_unknown"))
    out["reviewers_without_round"] = lists.get("reviewers_without_round")
    if events and numbers:
        out["last_message"] = final_report(found)
    for k, remark in (("idle_time", recorder.idle_time), ("joined", recorder.joined)):
        out[k] = remark(found["meta"], events) if events and window else (row or {}).get(k)
    if events is None:
        out["state"] = FOLDER_GONE if row else None
        gone = GONE if found["mode"] == "recorded" else "not recorded"
        out.update(dict.fromkeys(("recorded", "dropins", "promises", "incidents"), gone))
        if row:
            out["recorded"] = row.get("recorded")
            out["incidents"] = {"found": row.get("incidents_found"), "journaled": row.get("incidents_written"), "list": []}
        return out
    done = {e["key"]: e["epoch"] for e in events if e["kind"] == "dropin-done"}
    out.update(
        state=recorder.standing(found["folder"], events), never_closed=not row, malformed_events=found["malformed"],
        recorded={k: sum(e["kind"] == k for e in events) for k in recorder.KINDS},
        dropins=[{"id": e["id"], "at": e["epoch"], "text": recorder.words(e),
                  "minutes_to_done": round((done[e["id"]] - e["epoch"]) / 60) if e["id"] in done else None} for e in events if e["kind"] == "dropin"],
        promises=[recorder.words(e) for e in events if e["kind"] == "promise"],
        incidents={"found": (row or {}).get("incidents_found"), "journaled": (row or {}).get("incidents_written"),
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
        if r["state"] not in ("closed", FOLDER_GONE):
            out.append(("Never closed: no row, its incidents are not in the journal." if r["never_closed"] else
                        "The row of its last close and its journal entries are older than that.")
                       + f" Only if the user asks for it: python3 {shlex.quote(os.path.realpath(recorder.__file__))} close --run {shlex.quote(r['folder'])}")
    if r["folder"] and r["promises"] == GONE:
        out.append("The run folder is gone: of what was noted only the counts in the row are left.")
    if r.get("malformed_events"):
        out.append(f"{r['malformed_events']} malformed line(s) of events.jsonl skipped.")
    hidden = ("returns", "returns_then_own_command") if r["mode"] == "session" else ()
    out += ["", *table(("number", "value"), [(k, "none" if recorder.no_wait(k, r["numbers"]) else known(v)) for k, v in r["numbers"].items() if k not in hidden])]
    if r["mode"] != "session":
        out += ["", "## Review rounds", ""]
        rounds = r["rounds"]
        if rounds is None:
            out.append("not known: no round was noted, and the reviewers' names were not read")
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
        out += ["", "## Incidents", "", *([found] if isinstance(found, str) else [f"At the close: {known(found['found'])} found, {known(found['journaled'])} in the journal. Now:"]
                                         + ([f"- {i}" for i in found["list"]] or ["- none"]))]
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
