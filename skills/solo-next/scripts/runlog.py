#!/usr/bin/env python3
"""runlog.py <state-file> <shift-id>   append one line about a closed shift to ~/.claude/solo-next/runs.jsonl
runlog.py --show [N]                  print the last N lines as a table

The line is derived from the state file and the session's transcripts, never
from what a model remembers, so the record of how the mother + workers shape
behaves accumulates without anyone writing it. shift-close.sh calls it; a
failure here never fails the close."""
import glob, json, os, re, sys, time

LOG = os.path.expanduser("~/.claude/solo-next/runs.jsonl")


def usage(path):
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
    field = lambda k: (re.search(rf"(?m)^{k}:\s*(.+)$", head) or [None, ""])[1].strip()
    first = lambda k: (re.search(rf"{k}:\s*([^·\n]+)", head) or [None, ""])[1].strip()
    tasks = []
    for l in section(text, "Progress"):
        parts = [p.strip() for p in l.lstrip("- ").split("·")]
        if len(parts) < 2 or re.match(r"\d\d:\d\d$", parts[1]):
            continue  # a step line, not a final one
        mins = next((int(m.group(1)) for p in parts for m in [re.search(r"(\d+) min", p)] if m), None)
        tasks.append({"id": parts[0], "outcome": parts[1].split(" ")[0], "min": mins})
    log = section(text, "Log")
    workers = section(text, "Workers")
    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "shift": shift,
        "project": first("project"), "repo": first("repo"),
        "runtime": first("runtime"), "mode": field("mode"), "window": field("window"),
        "flags": field("flags"),
        "tasks": tasks,
        "done": sum(t["outcome"] == "done" for t in tasks),
        "parked": sum(t["outcome"] == "parked" for t in tasks),
        "untouched": sum(t["outcome"] == "untouched" for t in tasks),
        "workers_started": len(workers),
        "workers_resumed": sum("resumed" in w for w in workers),
        "worker_lost": len(re.findall(r"WORKER-LOST", text)),
        "review_missing": len(re.findall(r"REVIEW-MISSING", text)),
        "guard_blocks": sum("BLOCKED" in l for l in log),
        "mother_decisions": len(section(text, "Decisions")),
        "compactions": " ".join(section(text, "Compactions noticed"))[:160],
        "first_log": log[0][2:18] if log else "", "last_log": log[-1][2:18] if log else "",
        "state": state,
    }
    tr = glob.glob(os.path.expanduser(f"~/.claude*/projects/*/{shift}.jsonl"))
    if tr:
        rec["mother"] = usage(tr[0])
        subs = glob.glob(os.path.join(tr[0][:-6], "subagents", "*.jsonl"))
        us = [(os.path.basename(f), usage(f)) for f in subs]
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
    for l in lines:
        r = json.loads(l)
        m = r.get("mother") or {}
        print(f"{r['ts'][:16]} {r['project'][:18]:18} {r['mode'][:6]:6} done {r['done']} parked {r['parked']} untouched {r['untouched']}"
              f" | lost {r['worker_lost']} resumed {r['workers_resumed']} no-review {r['review_missing']} blocks {r['guard_blocks']} mother-decisions {r['mother_decisions']}"
              f" | mother {m.get('weighted_k', '?')}k peak {m.get('peak_ctx_k', '?')}k workers {r.get('workers_weighted_k', '?')}k others {r.get('other_agents_weighted_k', '?')}k"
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
