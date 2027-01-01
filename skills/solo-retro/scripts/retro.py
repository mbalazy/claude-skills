#!/usr/bin/env python3
"""Numbers for a solo retro - from the artifacts a shift leaves behind.

usage: retro.py [<shift-id> | latest] [--project <slug>] [--state <file>]
                [--transcript <file>] [--json]

Finds the state file (~/.claude/pm/<slug>/.shift/<date>-<shift-id>.md), the
report next to it, the transcripts of every session that carried the shift and
of their agents (solo's shift_counts.py: inside the shift's window only) and the project's
solo journal, then prints:

  - per task: minutes (from note.sh task-start / task-end stamps), API calls,
    tokens, estimated cost, compactions that fell INSIDE the task
  - the shift: calls, tokens, cost, wall clock (from the state file's open and
    close stamps; the transcript only as a marked fallback - a resumed session
    makes it lie), compactions with their position relative to the tasks,
    guard blocks, over-budget ticks, journal entries
    (compactions and guard blocks come from solo's shift_counts.py, the
    module the run log takes them from, as coordinator + agents; so do the calls
    and tokens)
  - a "procedure trace": which steps left a mark (task-start/task-end lines,
    reviewer spawns, brief updates, journal writes, shift-close)

A number taken from the transcripts is "?" (null in --json), never 0, when the
shift's window is unknown or a transcript is missing. --transcript replaces the
lookup of a session's file, so a shift of several sessions refuses it.

Cost uses the rates the CLI's own cost_usd matches (per 1M tokens): input 5,
cache write 6.25, cache read 0.5, output 25. Tokens are the metric that
matters on a subscription; dollars are the yardstick.
"""
import argparse
import glob
import json
import os
import re
import sys
import time
from datetime import datetime

# realpath: the skill is installed as a link, its sibling is found in the repo.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "solo", "scripts"))
import incidents
import shift_counts
import state as state_file
from shift_counts import SIDECARS, parse_ts

RATES = dict(inp=5.0, cw=6.25, cr=0.5, out=25.0)
HOME = os.path.expanduser("~")
PM_ROOT = os.path.join(HOME, ".claude", "pm")


def find_state(shift_id, project):
    pat = os.path.join(PM_ROOT, project or "*", ".shift", "*.md")
    files = [f for f in glob.glob(pat) if not f.endswith(SIDECARS)]
    if shift_id and shift_id != "latest":
        # the state file is `<date>-<shift-id>.md` - an exact tail match wins;
        # a loose substring match is the fallback for a shortened id only.
        exact = [f for f in files if f.endswith(f"-{shift_id}.md")]
        files = exact or [f for f in files if shift_id in os.path.basename(f)]
    if not files:
        return None
    return max(files, key=os.path.getmtime)


def wall_of(shift_window):
    """(minutes, source) the shift's guard was in force, else (None, None).

    The transcript's first and last message are NOT the shift: a session
    resumed the next morning reported 700 minutes for a shift that ran
    21:45-00:52 (vega d2847400). The transcript is only the fallback."""
    seconds = sum(max(0, min(s.end, time.time()) - s.start) if shift_window.origin == "events" else s.end - s.start
                  for s in shift_window.stretches)
    return (round(seconds / 60), shift_window.origin) if seconds else (None, None)


def read_state(path):
    text = open(path).read()
    tasks = []  # ordered list of dicts: id, start, end, outcome
    for e in state_file.log_entries(text):
        ms = e.word == "task-start" and re.match(r"(\S+) epoch=(\d+)", e.rest)
        if ms:
            # A second task-start with no task-end between is the same task
            # picked up after a resume, not a second task.
            if any(t["id"] == ms.group(1) and t["end"] is None for t in tasks):
                continue
            tasks.append({"id": ms.group(1), "start": int(ms.group(2)), "end": None, "outcome": None, "detail": ""})
            continue
        me = e.word == "task-end" and re.match(r"(\S+)\s*(\S*)\s*(.*)", e.rest)
        if me:
            epoch = shift_counts.parse_stamp(e.stamp)
            if epoch is None:           # typed by hand, a time that does not exist
                continue
            epoch += 30                 # the stamp has no seconds: take mid-minute
            for t in reversed(tasks):
                if t["id"] == me.group(1) and t["end"] is None:
                    t["end"], t["outcome"], t["detail"] = epoch, me.group(2), me.group(3)
                    break
    status = re.search(r"^## Status: (.*)$", text, re.M)
    header = {}
    for key in ("project", "source", "runtime", "flags", "window", "budget", "rig", "base"):
        mm = re.search(rf"^{key}: (.*)$", text, re.M)
        if mm:
            header[key] = mm.group(1).strip()
    return {"tasks": tasks, "status": status.group(1) if status else "?", "header": header, "text": text}


def read_transcripts(places):
    """What the shift's transcripts show, inside its window only: a session may
    hold talk before the shift and other shifts. Calls are (ts, cache read,
    cache write, input, output, task)."""
    reviewer_spawns = 0
    brief_updates = 0
    journal_writes = 0
    over_budget = 0
    shift_close = 0
    tools = {}
    first = last = None
    # A shift with workers (/solo launch) does its tasks in subagents. Each is
    # assigned to its task by name, the session's own calls by time.
    workers = {path for path, by, _, _ in places if by == "agents"}
    for d, ts, by, path in shift_counts.records(places):
        t = d.get("type")
        if t not in ("user", "assistant"):
            continue
        m = d.get("message") or {}
        # with its number: the words alone also stand in tick.sh, which a worker may print
        if t == "user" and re.search(r"TASK \S+: \d+ min - OVER BUDGET", json.dumps(m, ensure_ascii=False)):
            over_budget += 1
        if by == "coordinator":
            first = first or ts
            last = ts
        if t != "assistant":
            continue
        for b in m.get("content", []) if isinstance(m.get("content"), list) else []:
            if b.get("type") != "tool_use":
                continue
            name = b.get("name", "")
            tools[name] = tools.get(name, 0) + 1
            inp = b.get("input") or {}
            if name == "Agent":
                reviewer_spawns += 1
            if name.endswith("pm_update_task") and inp.get("brief"):
                brief_updates += 1
            if name.endswith("pm_journal_add") and inp.get("name") == incidents.JOURNAL:
                journal_writes += 1
            if name == "Bash" and "shift-close.sh" in str(inp.get("command", "")):
                shift_close += 1
    api = shift_counts.api_calls(places)
    tags = {path: shift_counts.task_of_transcript(path) for path in workers}
    calls = [(c["ts"], c["cache_read"], c["cache_write"], c["input"], c["output"], tags.get(c["path"])) for c in api]
    worker_calls = sum(c["by"] == "agents" for c in api)
    return {"calls": calls, "reviewer_spawns": reviewer_spawns,
            "brief_updates": brief_updates, "journal_writes": journal_writes, "over_budget": over_budget,
            "shift_close": shift_close, "tools": tools, "first": first, "last": last,
            "worker_transcripts": len({c["path"] for c in api if c["by"] == "agents"}), "worker_calls": worker_calls}


def cost_of(cr, cw, inp, out):
    return (inp * RATES["inp"] + cw * RATES["cw"] + cr * RATES["cr"] + out * RATES["out"]) / 1e6


def spent(p):
    """A task's numbers from its [calls, cache read, cache write, input, output], each null when nobody knows them."""
    return dict(zip(("calls", "cache_read", "cache_write", "output", "cost_usd"),
                    (p[0], p[1], p[2], p[4], round(cost_of(*p[1:]), 2)) if p else (None,) * 5))


def shown(n, unit=1, digits=0, suffix=""):
    return "?" if n is None else f"{n / unit:.{digits}f}{suffix}"


def window_of(ts, tasks):
    for i, t in enumerate(tasks):
        end = t["end"] or (tasks[i + 1]["start"] if i + 1 < len(tasks) else float("inf"))
        if t["start"] <= ts < end:
            return t
    return None


def read_journal(project, state_path, first, last):
    """The journal entries of this shift, None without a journal. The close marks
    the ones it writes. One without any mark was written by hand, or before there
    were marks: its time says where it belongs, and with no time to compare the
    session in it does, which cannot tell two shifts of one session apart."""
    mine = incidents.mark_start(state_path)
    shift_id = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", os.path.basename(state_path)[:-3])
    path = os.path.join(PM_ROOT, project, ".journal", "solo.jsonl")
    if not os.path.exists(path):
        return None
    rows = []
    for line in open(path):
        try:
            d = json.loads(line)
        except Exception:
            continue
        ts = parse_ts(d.get("ts", "") or "")
        mark = (d.get("symptom") or "").split(" ")[-1]
        near = ts and first - 3600 <= ts <= last + 6 * 3600 if first and last else d.get("session") == shift_id
        if mark.startswith(mine) or (near and not incidents.MARK.match(mark)):
            rows.append(d)
    return rows


def fmt_min(sec):
    return f"{int(sec // 60)} min" if sec is not None else "?"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("shift", nargs="?", default="latest")
    ap.add_argument("--project")
    ap.add_argument("--state")
    ap.add_argument("--transcript")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    state_path = a.state or find_state(a.shift, a.project)
    if not state_path:
        print("no state file found (looked under ~/.claude/pm/*/.shift/)", file=sys.stderr)
        return 1
    shift_id = a.shift if a.shift != "latest" else re.sub(r"^\d{4}-\d{2}-\d{2}-", "", os.path.basename(state_path)[:-3])
    project = a.project or os.path.basename(os.path.dirname(os.path.dirname(state_path)))
    state = read_state(state_path)
    tasks = state["tasks"]
    window = shift_counts.window(state_path)
    if a.transcript and len({s.session for s in window.stretches}) > 1:
        print("--transcript names one file and this shift ran in several sessions, so its numbers would be partial: run without it", file=sys.stderr)
        return 1
    places = shift_counts.sources(window, a.transcript)
    tr = read_transcripts(places) if places else None
    found = shift_counts.events(places)
    counts = shift_counts.totals(found)
    compactions = [e for e in found or [] if e["kind"] == "compaction"]
    transcript = ", ".join(dict.fromkeys(path for path, by, _, _ in places or [] if by == "coordinator")) or None
    report = state_path[:-3] + "-report.md"

    def task_at(e):
        """The task a compaction fell in: a worker's by its name, else by time."""
        tag = shift_counts.task_of_transcript(e["path"]) if e["by"] == "agents" else None
        return next((t for t in tasks if t["id"] == tag), None) or window_of(e["ts"], tasks)

    out = {"shift": shift_id, "project": project, "state_file": state_path, "report": report if os.path.exists(report) else None,
           "transcript": transcript, "status": state["status"], "header": state["header"], "tasks": [], "shift_totals": {},
           "counts": counts, "shift_window": shift_counts.basis(window), "malformed_events": window.malformed, "compactions": [] if tr else None,
           "procedure": {}, "journal": read_journal(project, state_path, tr and tr["first"], tr and tr["last"])}

    # per task
    per = {}
    if tr:
        ids = {t["id"] for t in tasks}
        for ts, cr, cw, inp, o, tag in tr["calls"]:
            t = window_of(ts, tasks)
            key = tag if tag in ids else (t["id"] if t else "(outside tasks)")
            p = per.setdefault(key, [0, 0, 0, 0, 0])
            p[0] += 1; p[1] += cr; p[2] += cw; p[3] += inp; p[4] += o
    for t in tasks:
        p = per.get(t["id"], [0, 0, 0, 0, 0]) if tr else None
        dur = (t["end"] - t["start"]) if t["end"] else ((tr["last"] - t["start"]) if tr and tr["last"] else None)
        inside = [e["ts"] for e in compactions if task_at(e) is t]
        out["tasks"].append({"id": t["id"], "minutes": round(dur / 60) if dur else None, "outcome": t["outcome"] or "(no task-end line)",
                             "detail": t["detail"], **spent(p),
                             "compactions_inside": [round((c - t["start"]) / 60) for c in inside] if tr else None})
    if "(outside tasks)" in per:
        out["tasks"].append({"id": "(outside tasks: step 0 / close)", "minutes": None, "outcome": "", "detail": "",
                             **spent(per["(outside tasks)"]), "compactions_inside": []})
    # The close journals through a script, so no tool call shows it.
    left = incidents.numbers(state_path, window, places)
    out["procedure"] = {"tasks_started": len(tasks), "tasks_with_end_line": sum(1 for t in tasks if t["end"]), **left, "state_status": state["status"],
                        **dict.fromkeys(("reviewer_spawns", "brief_updates", "journal_writes", "over_budget_ticks", "shift_close_called", "top_tools"))}
    out["shift_totals"] = dict.fromkeys(("calls", "cache_read", "cache_write", "output", "cost_usd", "wall_minutes", "wall_source", "avg_context_k"))
    if tr:
        cr = sum(c[1] for c in tr["calls"]); cw = sum(c[2] for c in tr["calls"]); inp = sum(c[3] for c in tr["calls"]); o = sum(c[4] for c in tr["calls"])
        wall, wall_source = wall_of(window)
        if wall is None and tr["first"] and tr["last"]:
            wall, wall_source = round((tr["last"] - tr["first"]) / 60), "transcript (fallback: no window)"
        out["shift_totals"] = {"calls": len(tr["calls"]), "cache_read": cr, "cache_write": cw, "output": o, "cost_usd": round(cost_of(cr, cw, inp, o), 2),
                               "wall_minutes": wall, "wall_source": wall_source,
                               "avg_context_k": round(sum(c[1] + c[2] + c[3] for c in tr["calls"]) / max(1, len(tr["calls"])) / 1000)}
        for e in compactions:
            c, t = e["ts"], task_at(e)
            out["compactions"].append({"at": datetime.fromtimestamp(c).strftime("%H:%M"), "by": e["by"],
                                       "where": f"inside {t['id']} at +{round((c - t['start']) / 60)} min" if t else "between tasks / outside"})
        out["procedure"].update({"reviewer_spawns": tr["reviewer_spawns"], "brief_updates": tr["brief_updates"],
                                 "journal_writes": left["incidents_written"] + tr["journal_writes"],
                                 "over_budget_ticks": tr["over_budget"],
                                 # the call falls in the second its own event names, which the window leaves out
                                 "shift_close_called": tr["shift_close"] > 0 or window.stretches[-1].ended in shift_counts.CLOSES,
                                 "top_tools": sorted(tr["tools"].items(), key=lambda x: -x[1])[:8]})

    if a.json:
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
        return 0

    print(f"# solo retro: {shift_id} ({project})")
    print(f"state: {state_path}\nreport: {out['report'] or 'MISSING'}\ntranscript: {transcript or 'NOT FOUND'}\nstatus: {state['status']}\n"
          f"shift window: {', '.join(filter(None, [{'events': 'events', None: 'unknown'}.get(window.origin), shift_counts.label(window)]))}")
    for k, v in state["header"].items():
        print(f"{k}: {v}")
    print("\n## Per task")
    print("| task | min | outcome | calls | cache read | cache write | output | ~$ | compactions inside (min into task) |")
    print("|---|---|---|---|---|---|---|---|---|")
    for t in out["tasks"]:
        print(f"| {t['id']} | {shown(t['minutes'])} | {t['outcome']} {t['detail'][:40]} | {shown(t['calls'])} | "
              f"{shown(t['cache_read'], 1e6, 1, 'M')} | {shown(t['cache_write'], 1e3, 0, 'k')} | {shown(t['output'], 1e3, 0, 'k')} | {shown(t['cost_usd'], 1, 2)} | "
              f"{'?' if t['compactions_inside'] is None else ', '.join(map(str, t['compactions_inside'])) or '-'} |")
    s, p = out["shift_totals"], out["procedure"]
    q = lambda n: "?" if n is None else n
    print(f"\n## Shift\ncalls {q(s['calls'])} · wall {q(s['wall_minutes'])} min ({s['wall_source'] or 'unknown'}) · avg context {shown(s['avg_context_k'], suffix='k')} · "
          f"cache read {shown(s['cache_read'], 1e6, 1, 'M')} · cache write {shown(s['cache_write'], 1e6, 2, 'M')} · output {shown(s['output'], 1e3, 0, 'k')} · ~${q(s['cost_usd'])}")
    said = lambda kind: ", ".join(f"{who} {q(counts[f'{kind}_{who}'])}" for who in ("coordinator", "agents"))
    print(f"\n## Compactions\n- {said('compactions')}")
    for c in out["compactions"] or []:
        print(f"- {c['at']} ({c['by']}): {c['where']}")
    print("\n## Procedure trace")
    print(f"- tasks started {p['tasks_started']}, with a task-end line {p['tasks_with_end_line']}")
    print(f"- reviewer spawns (Agent) {q(p['reviewer_spawns'])} · brief updates {q(p['brief_updates'])} · "
          f"journal writes {q(p['journal_writes'])} (by the close {p['incidents_written']} of {q(p['incidents_found'])} incidents, by hand {tr['journal_writes'] if tr else '?'})")
    if tr and tr["worker_transcripts"]:
        print(f"- subagent transcripts read {tr['worker_transcripts']} (workers and their reviewers), {tr['worker_calls']} of the calls above are theirs")
    print(f"- guard blocks: {said('guard_blocks')} · over-budget ticks {q(p['over_budget_ticks'])} · shift-close called: {q(p['shift_close_called'])} · state status: {p['state_status']}")
    print(f"- top tools: {'?' if p['top_tools'] is None else ', '.join(f'{n} {c}' for n, c in p['top_tools']) or 'none'}")
    print("\n## Journal (solo)")
    if out["journal"] is None:
        print("- no journal file (undeclared or never written)")
    elif not out["journal"]:
        print("- no entries for this shift")
    else:
        for e in out["journal"]:
            print(f"- {e.get('ts', '')[:16]} [{', '.join(e.get('tags') or [])}] {e.get('symptom', '')[:120]} · cost {e.get('cost_min', '?')} min · fix: {'OPEN' if not e.get('fix') else e.get('fix')[:60]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
