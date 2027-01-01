#!/usr/bin/env python3
"""The open entries of every project's `solo` journal, in one view. Read-only.

usage: journals.py [--tag <tag>] [--project <slug>] [--list] [--json]

`pm journal` answers for one project at a time; a rule of the skill that fails
in three projects shows only across them. Open, as pm counts it: the entry has
no `fix` of its own and no other entry of the same journal names it in
`resolves`. Prints one row per tag (an entry with two tags is in two rows) and
one per project; projects archived in their project.yaml come apart, since
nothing will run there again. --list adds the entries with the ids `resolves`
takes. --tag and --project repeat; an entry needs one of the tags given.
PM_DATA_DIR overrides ~/.claude/pm, as in pm itself.
"""
import argparse
import glob
import json
import os
import re
import sys

JOURNAL = "solo"


def is_archived(project_dir):
    try:
        with open(os.path.join(project_dir, "project.yaml"), encoding="utf-8") as f:
            return bool(re.search(r"^archived:\s*true\s*(#.*)?$", f.read(), re.M | re.I))
    except OSError:
        return False


def read(root):
    """([project], [unreadable line]) - project: {project, archived, total, open: [entry]}."""
    projects, bad = [], []
    for path in sorted(glob.glob(os.path.join(root, "*", ".journal", f"{JOURNAL}.jsonl"))):
        folder = os.path.dirname(os.path.dirname(path))
        entries = []
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    e = json.loads(line)
                    e["symptom"]
                except (ValueError, KeyError, TypeError):
                    bad.append(f"{path}:{n}")
                    continue
                entries.append(e)
        closed = {i for e in entries for i in e.get("resolves") or []}
        still = [dict(e, project=os.path.basename(folder)) for e in entries
                 if not (e.get("fix") or "").strip() and e.get("id") not in closed]
        projects.append({"project": os.path.basename(folder), "archived": is_archived(folder),
                         "total": len(entries), "open": still})
    return projects, bad


def summary(entries):
    days = sorted(e["ts"][:10] for e in entries if e.get("ts"))
    return {"open": len(entries), "cost_min": sum(e.get("cost_min") or 0 for e in entries),
            "oldest": days[0] if days else None, "newest": days[-1] if days else None}


def by_tag(entries):
    groups = {}
    for e in entries:
        for tag in e.get("tags") or ["(no tag)"]:
            groups.setdefault(tag, []).append(e)
    rows = []
    for tag, own in groups.items():
        per = {}
        for e in own:
            per[e["project"]] = per.get(e["project"], 0) + 1
        rows.append({"tag": tag, **summary(own), "projects": per})
    return sorted(rows, key=lambda r: (-r["open"], r["tag"]))


def view(projects, tags):
    """One half of the answer: the live projects, or the archived ones."""
    kept = [dict(p, open=[e for e in p["open"] if not tags or set(tags) & set(e.get("tags") or [])]) for p in projects]
    entries = sorted((e for p in kept for e in p["open"]), key=lambda e: e.get("ts") or "")
    return {**summary(entries), "total": sum(p["total"] for p in kept), "tags": by_tag(entries),
            "projects": [{"project": p["project"], "total": p["total"], **summary(p["open"])} for p in kept],
            "entries": entries}


def show(title, v, listed):
    print(f"## {title}: {v['open']} open of {v['total']} entries, {v['cost_min']} min")
    if not v["projects"]:
        return
    print("\n| tag | open | cost (min) | oldest | newest | projects |\n|---|---|---|---|---|---|")
    for r in v["tags"]:
        print(f"| {r['tag']} | {r['open']} | {r['cost_min']} | {r['oldest']} | {r['newest']} | "
              f"{', '.join(f'{p} {n}' for p, n in sorted(r['projects'].items(), key=lambda x: -x[1]))} |")
    print("\n| project | open | entries | cost (min) | oldest | newest |\n|---|---|---|---|---|---|")
    for p in v["projects"]:
        print(f"| {p['project']} | {p['open']} | {p['total']} | {p['cost_min']} | {p['oldest'] or '-'} | {p['newest'] or '-'} |")
    if listed:
        print()
        for e in v["entries"]:
            print(f"- {e['project']} {e.get('id', '(no id)')} [{', '.join(e.get('tags') or [])}] {e['symptom'][:200]}"
                  + (f" · cause: {e['cause'][:200]}" if e.get("cause") else ""))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", action="append", default=[])
    ap.add_argument("--project", action="append", default=[])
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    root = os.environ.get("PM_DATA_DIR") or os.path.expanduser("~/.claude/pm")
    projects, bad = read(root)
    if a.project:
        projects = [p for p in projects if p["project"] in a.project]
    live = view([p for p in projects if not p["archived"]], a.tag)
    old = view([p for p in projects if p["archived"]], a.tag)
    if a.json:
        print(json.dumps({"live": live, "archived": old, "unreadable": bad}, indent=2, ensure_ascii=False))
        return 0
    for line in bad:
        print(f"unreadable entry, not counted: {line}")
    print(f"solo journals: {live['open'] + old['open']} open of {live['total'] + old['total']} entries in {len(projects)} projects"
          + (f" (tag {', '.join(a.tag)})" if a.tag else "") + "\n")
    show("Live projects", live, a.list)
    print()
    show("Archived projects", old, a.list)
    return 0


if __name__ == "__main__":
    sys.exit(main())
