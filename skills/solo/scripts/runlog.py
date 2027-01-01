#!/usr/bin/env python3
"""runlog.py <state-file> <shift-id>   append one line about a closed shift to ~/.claude/solo/runs.jsonl
runlog.py --show [N]                  print the last N lines as a table

The line is derived from the state file and the session's transcripts, never
from what a model remembers, so the record of how the coordinator + workers shape
behaves accumulates without anyone writing it. Compactions and guard blocks are
shift_counts.py's numbers, null when they cannot be known; `source` is the
header line shift-open.sh wrote. shift-close.sh calls it; a failure here never
fails the close.

--show prints both numbers as <coordinator>+<agents>. Lines are only ever
appended: one written before a field existed shows "?" there. SOLO_DIR
overrides ~/.claude/solo."""
import glob, json, os, re, sys, time

import shift_counts
import state as state_file

LOG = os.path.join(os.environ.get("SOLO_DIR") or os.path.expanduser("~/.claude/solo"), "runs.jsonl")


def opened_at(text):
    """Where the token counts start: two minutes before the shift opened, for
    the calls that wrote the state file. 0 when nothing says when it opened."""
    opened = shift_counts.open_close(text)[0]
    return opened - 120 if opened else 0


def usage(path, since=0):
    seen, peak = {}, 0
    try:
        for line in open(path, errors="replace"):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get("message") or {}
            u = m.get("usage")
            if d.get("type") == "assistant" and u and m.get("id"):
                if since and (shift_counts.parse_ts(d.get("timestamp")) or since) < since:
                    continue
                seen[m["id"]] = u
    except OSError:
        return None
    w = 0.0
    for u in seen.values():
        i, cw, cr, o = (u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                "cache_read_input_tokens", "output_tokens"))
        w += i + 1.25 * cw + 0.1 * cr + 5 * o
        peak = max(peak, i + cw + cr)
    return {"calls": len(seen), "weighted_k": round(w / 1000), "peak_ctx_k": round(peak / 1000)}


def section(text, name):
    m = re.search(rf"(?ms)^## {re.escape(name)}[^\n]*\n(.*?)(?=^## |\Z)", text)
    return [l.strip() for l in (m.group(1) if m else "").splitlines() if l.strip().startswith("-")]


def record(state, shift):
    text = open(state, encoding="utf-8").read()
    head = text.split("## Queue")[0]
    field = lambda k: (re.search(rf"(?m)^{k}:[ \t]*(.*)$", head) or [None, ""])[1].strip()
    first = lambda k: (re.search(rf"{k}:\s*([^·\n]+)", head) or [None, ""])[1].strip()
    # One entry per task: its LAST Progress line that carries an outcome word,
    # wherever in the line the word stands ("parked: why", "parked (why)").
    final = {}
    for l in section(text, "Progress"):
        parts = [p.strip() for p in re.sub(r"^(-\s+)+", "", l).split("·")]
        outcome = next((m.group(1) for p in parts[1:] for m in [re.match(r"(done|parked|untouched)\b", p)] if m), None)
        if outcome:
            mins = next((int(m.group(1)) for p in parts for m in [re.search(r"(\d+) min", p)] if m), None)
            final[parts[0]] = {"id": parts[0], "outcome": outcome, "min": mins}
    tasks = list(final.values())
    log = section(text, "Log")
    workers = [l for l in log if re.search(r"\d\d:\d\d worker ", l)] or section(text, "Workers")
    resumes = [l for l in log if " resume: " in l]
    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "shift": shift,
        "project": first("project"), "repo": first("repo"),
        "runtime": first("runtime"), "mode": (field("mode").split() or [""])[0], "window": field("window"),
        "flags": field("flags"), "source": state_file.source_of(text.splitlines()),
        "tasks": tasks,
        "done": sum(t["outcome"] == "done" for t in tasks),
        "parked": sum(t["outcome"] == "parked" for t in tasks),
        "untouched": sum(t["outcome"] == "untouched" for t in tasks),
        "workers_started": len(workers),
        "shape": "launch" if "workers: subagents" in head else "session",
        "resumes": len(resumes) or sum("resumed" in w for w in workers),
        "worker_lost": sum("task-end" in l and "WORKER-LOST" in l for l in log),
        "review_missing": sum("task-end" in l and "REVIEW-MISSING" in l for l in log),
        "user_stop": sum("task-end" in l and "USER-STOP" in l for l in log),
        "recoveries": sum("recover" in l.lower() for l in section(text, "Decisions")),
        **shift_counts.totals(shift_counts.events(state, shift)),
        "first_log": log[0][2:18] if log else "", "last_log": log[-1][2:18] if log else "",
        "state": state,
    }
    tr = glob.glob(os.path.expanduser(f"~/.claude*/projects/*/{shift}.jsonl"))
    if tr:
        since = opened_at(text)
        rec["coordinator"] = usage(tr[0], since)
        subs = glob.glob(os.path.join(tr[0][:-6], "subagents", "*.jsonl"))
        us = [(os.path.basename(f), usage(f, since)) for f in subs]
        us = [(n, u) for n, u in us if u and u["calls"]]
        rec["agents"] = len(us)
        rec["workers_weighted_k"] = sum(u["weighted_k"] for n, u in us if u and "-aw-" in n)
        rec["other_agents_weighted_k"] = sum(u["weighted_k"] for n, u in us if u and "-aw-" not in n)
        rec["worker_peak_ctx_k"] = max([u["peak_ctx_k"] for n, u in us if u and "-aw-" in n] or [0])
    return rec


def show(n):
    try:
        lines = open(LOG).read().splitlines()[-n:]
    except OSError:
        print("no runs recorded yet")
        return 0
    def pair(r, name):
        a, b = (r.get(f"{name}_{by}") for by in ("coordinator", "agents"))
        return "?" if a is None or b is None else f"{a}+{b}"

    for l in lines:
        r = json.loads(l)
        m = r.get("coordinator") or r.get("mother") or {}
        print(f"{r['ts'][:16]} {r['project'][:18]:18} {r['mode'][:6]:6} {r.get('source', '?'):12} done {r['done']} parked {r['parked']} untouched {r['untouched']}"
              f" | lost {r['worker_lost']} resumes {r.get('resumes', r.get('workers_resumed', '?'))} no-review {r['review_missing']} blocks {pair(r, 'guard_blocks')} compactions {pair(r, 'compactions')} recoveries {r.get('recoveries', '?')}"
              f" | coordinator {m.get('weighted_k', '?')}k peak {m.get('peak_ctx_k', '?')}k workers {r.get('workers_weighted_k', '?')}k others {r.get('other_agents_weighted_k', '?')}k"
              f" | {r['shift'][:8]}")
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--show":
        return show(int(sys.argv[2]) if len(sys.argv) > 2 else 20)
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    rec = record(sys.argv[1], sys.argv[2])
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"run recorded in {LOG}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
