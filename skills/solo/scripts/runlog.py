#!/usr/bin/env python3
"""runlog.py <state-file> <shift-id>          append one line about a shift to ~/.claude/solo/runs.jsonl
runlog.py --close <state-file> <shift-id>  the same after the rest of the close: the shift's numbers
                                           into the state file, its incidents into the journal
runlog.py --show [N]                       print the last N lines as a table

The line is derived from the state file, the guard's events and the session's
transcripts, never from what a model remembers, so the record of how the
coordinator + workers shape behaves accumulates without anyone writing it.
Compactions, guard blocks and the token totals are shift_counts.py's, over one
window; shift_window says what it rests on (shift_counts.basis). `source` is
the header line shift-open.sh wrote; incidents_found / incidents_written are
incidents.py's (found, and of those in the project's journal). What could not
be computed is null, and the line is written all the same.

--show prints both numbers as <coordinator>+<agents> and "?" for what is not
known or was not recorded yet when the line was written. Lines are only ever
appended, one at every close and one when the sweep takes a dead shift, so a shift
resumed after a sweep has two and --show prints both. SOLO_DIR overrides ~/.claude/solo."""
import json, os, re, subprocess, sys, time

import incidents
import shift_counts
import state as state_file

LOG = os.path.join(os.environ.get("SOLO_DIR") or os.path.expanduser("~/.claude/solo"), "runs.jsonl")


def usage(calls):
    weigh = lambda c: c["input"] + 1.25 * c["cache_write"] + 0.1 * c["cache_read"] + 5 * c["output"]
    return {"calls": len(calls), "weighted_k": round(sum(map(weigh, calls)) / 1000),
            "peak_ctx_k": round(max([c["input"] + c["cache_write"] + c["cache_read"] for c in calls] or [0]) / 1000)}


def section(text, name):
    m = re.search(rf"(?ms)^## {re.escape(name)}[^\n]*\n(.*?)(?=^## |\Z)", text)
    return [l.strip() for l in (m.group(1) if m else "").split("\n") if l.strip().startswith("-")]


STATE_KEYS = ("project", "repo", "runtime", "mode", "window", "flags", "source", "tasks", "done", "parked", "untouched",
              "workers_started", "shape", "resumes", "worker_lost", "review_missing", "user_stop", "recoveries",
              "first_log", "last_log")
TOKEN_KEYS = ("coordinator", "agents", "workers_weighted_k", "other_agents_weighted_k", "worker_peak_ctx_k")


def attempt(what, otherwise, do, *args):
    """One part that cannot be computed must not cost the shift the others."""
    try:
        return do(*args)
    except Exception as e:
        print(f"{what}: not computed: {e!r}", file=sys.stderr)
        return otherwise


# The detail of a task-end shift-close.sh wrote for a task nobody had ended.
FORCED = "shift-close --force"


def task_times(text):
    """Every stretch of work on a task, in order: {id, start, end, minutes, outcome, detail, starts,
    off}, from the stamps note.sh wrote into the Log. end and minutes are None without a task-end.
    The only source of a task's minutes, here and in solo-retro: what a Progress line says was typed.

    minutes run from `start`, the last task-start before the task-end, where tick.sh starts too: a
    task is stamped again after a pause. They run to `end`: the task-end, or the task's last Log line
    when a sweep or --force wrote the task-end, long after the work stopped. Whose a call is, is
    another question: everything from starts[0] to `off`, the task-end's own time, is the task's."""
    tasks, seen = [], {}            # seen: the time of each task's last line
    for e in state_file.log_entries(text):
        ms = e.word == "task-start" and re.match(r"(\S+) epoch=(\d+)", e.rest)
        if ms:
            start = seen[ms.group(1)] = int(ms.group(2))
            # A second task-start with no task-end between is the same task
            # picked up after a resume, not a second task.
            again = next((t for t in tasks if t["id"] == ms.group(1) and t["end"] is None), None)
            if again:
                again["start"] = start
                again["starts"].append(start)
            else:
                tasks.append({"id": ms.group(1), "start": start, "end": None, "minutes": None, "outcome": None, "detail": "",
                              "starts": [start], "off": None})
            continue
        me = e.word == "task-end" and re.match(r"(\S+)\s*(\S*)\s*(.*)", e.rest)
        if me:
            epoch = shift_counts.parse_stamp(e.stamp)
            if epoch is None:           # typed by hand, a time that does not exist
                continue
            epoch += 30                 # the stamp has no seconds: take mid-minute
            for t in reversed(tasks):
                if t["id"] == me.group(1) and t["end"] is None:
                    t["off"], t["outcome"], t["detail"] = epoch, me.group(2), me.group(3)
                    t["end"] = max(t["start"], seen[t["id"]]) if me.group(3) == FORCED else epoch
                    t["minutes"] = round((t["end"] - t["start"]) / 60)
                    break
            continue
        # a gate-proof names no task: only the one at work writes it
        for task in [t["id"] for t in tasks if t["end"] is None]:
            if e.word == "gate-proof" or re.search(rf"(?<![\w-]){re.escape(task)}(?![\w-])", f"{e.word} {e.rest}"):
                seen[task] = (shift_counts.parse_stamp(e.stamp) or seen[task] - 30) + 30
    return tasks


def from_state(state):
    with open(state, encoding="utf-8", errors="replace") as f:
        text = f.read()
    head = text.split("## Queue")[0]
    field = lambda k: (re.search(rf"(?m)^{k}:[ \t]*(.*)$", head) or [None, ""])[1].strip()
    first = lambda k: (re.search(rf"{k}:\s*([^·\n]+)", head) or [None, ""])[1].strip()
    # One entry per task: its LAST Progress line that carries an outcome word,
    # wherever in the line the word stands ("parked: why", "parked (why)").
    final, minutes = {}, {}
    for t in task_times(text):
        if t["minutes"] is not None:
            minutes[t["id"]] = minutes.get(t["id"], 0) + t["minutes"]
    for l in section(text, "Progress"):
        parts = [p.strip() for p in re.sub(r"^(-\s+)+", "", l).split("·")]
        outcome = next((m.group(1) for p in parts[1:] for m in [re.match(r"(done|parked|untouched)\b", p)] if m), None)
        if outcome:
            final[parts[0]] = {"id": parts[0], "outcome": outcome, "min": minutes.get(parts[0])}
    tasks = list(final.values())
    log = state_file.log_entries(text)
    workers = [e.rest for e in log if e.word == "worker"] or section(text, "Workers")
    ended = lambda how: sum(e.word == "task-end" and bool(re.search(rf"(?<![\w-]){how}(?![\w-])", e.rest)) for e in log)
    return {
        "project": first("project"), "repo": first("repo"),
        "runtime": first("runtime"), "mode": (field("mode").split() or [""])[0], "window": field("window"),
        "flags": field("flags"), "source": state_file.source_of(text.splitlines()),
        "tasks": tasks,
        "done": sum(t["outcome"] == "done" for t in tasks),
        "parked": sum(t["outcome"] == "parked" for t in tasks),
        "untouched": sum(t["outcome"] == "untouched" for t in tasks),
        "workers_started": len(workers),
        "shape": "launch" if "workers: subagents" in head else "session",
        "resumes": sum(e.word == "resume:" for e in log) or sum("resumed" in w for w in workers),
        "worker_lost": ended("WORKER-LOST"),
        "review_missing": ended("REVIEW-MISSING"),
        "user_stop": ended("USER-STOP"),
        "recoveries": sum("recover" in l.lower() for l in section(text, "Decisions")),
        "first_log": log[0].stamp if log else "", "last_log": log[-1].stamp if log else "",
    }


def tokens(places):
    if places is None:
        return dict.fromkeys(TOKEN_KEYS)
    calls = shift_counts.api_calls(places)
    agents = {}
    for c in calls:
        if c["by"] == "agents":
            agents.setdefault(c["path"], []).append(c)
    # the file name says it too: older transcripts may have lost their meta file
    us = [("-aw-" in os.path.basename(path) or shift_counts.task_of_worker(path) is not None, usage(own)) for path, own in agents.items()]
    return dict(zip(TOKEN_KEYS, (
        usage([c for c in calls if c["by"] == "coordinator"]), len(us),
        sum(u["weighted_k"] for worker, u in us if worker), sum(u["weighted_k"] for worker, u in us if not worker),
        max([u["peak_ctx_k"] for worker, u in us if worker] or [0]))))


def write_row(state, shift, close):
    unknown = shift_counts.Window([], None, None)
    window = attempt("the shift's window", unknown, shift_counts.window, state)
    places = attempt("the shift's transcripts", None, shift_counts.sources, window)
    counts = attempt("compactions and guard blocks", shift_counts.totals(None),
                     lambda: shift_counts.totals(shift_counts.events(places)))
    if close:
        line = attempt("the state file's line", "shift_counts.py failed", shift_counts.describe, window, counts)
        print(line)
        attempt("the state file's line", None, subprocess.run,
                [os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.py"), state, "append", "Compactions noticed", line])
        # Before the row, which counts what reached the journal.
        if attempt("incidents", 1, incidents.run, state, True, window, places):
            print(f"note: not every incident reached the journal; after a fix: {os.path.abspath(incidents.__file__)} \"{state}\" --write",
                  file=sys.stderr)
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "shift": shift,
           **attempt("the state file", dict.fromkeys(STATE_KEYS), from_state, state),
           **counts, "shift_window": shift_counts.basis(window), "malformed_events": window.malformed,
           **attempt("incidents", {"incidents_found": None, "incidents_written": None}, incidents.numbers, state, window, places),
           "state": state,
           **attempt("tokens", dict.fromkeys(TOKEN_KEYS), tokens, places)}
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"run recorded in {LOG}")
    return 0


def show(n):
    try:
        lines = open(LOG).read().splitlines()[-n:]
    except OSError:
        print("no runs recorded yet")
        return 0
    def pair(r, name):
        a, b = (r.get(f"{name}_{by}") for by in ("coordinator", "agents"))
        return "?" if a is None or b is None else f"{a}+{b}"

    def known(r, *names):
        return next((r[n] for n in names if r.get(n) is not None), "?")

    def rests_on(r):
        said = r.get("shift_window")
        return " (legacy window)" if said == "legacy" else f" ({said})" if said and said != "events" else ""

    for l in lines:
        r = json.loads(l)
        m = r.get("coordinator") or r.get("mother") or {}
        print(f"{r['ts'][:16]} {known(r, 'project')[:18]:18} {known(r, 'mode')[:6]:6} {known(r, 'source'):12} done {known(r, 'done')} parked {known(r, 'parked')} untouched {known(r, 'untouched')}"
              f" | lost {known(r, 'worker_lost')} resumes {known(r, 'resumes', 'workers_resumed')} no-review {known(r, 'review_missing')} blocks {pair(r, 'guard_blocks')} compactions {pair(r, 'compactions')}{rests_on(r)}"
              f" incidents {known(r, 'incidents_found')} journaled {known(r, 'incidents_written')} recoveries {known(r, 'recoveries')}"
              f" | coordinator {known(m, 'weighted_k')}k peak {known(m, 'peak_ctx_k')}k workers {known(r, 'workers_weighted_k')}k others {known(r, 'other_agents_weighted_k')}k"
              f" | {r['shift'][:8]}")
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--show":
        return show(int(sys.argv[2]) if len(sys.argv) > 2 else 20)
    args = [a for a in sys.argv[1:] if a != "--close"]
    if len(args) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    return write_row(*args, close="--close" in sys.argv)


if __name__ == "__main__":
    sys.exit(main())
