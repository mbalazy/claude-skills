#!/usr/bin/env python3
"""find_run.py - which finished run is meant, what kind it is, and which file to follow. Read-only.

usage: find_run.py [--project <slug>] [latest | <target>]

target: a solo state file or shift id, an executor task or run id, the folder of
a recorded run, or a session id or /rename name. No target, or a target
nothing is found for: the newest run of each kind, one line each, to choose
from. `latest` is the one of these that started last; a plain session only when
there is no run of another kind, however new it is.

A line is: start | kind | topic | file to follow | argument to pass on. The
kinds, each told by what is on disk:
  solo shift       a state file (it has a "## Status:" heading), found by
                   solo-retro's own lookup, by being the newest one, or by
                   the sessions solo's event log names for it
  executor run     a line of a project's .executor/journal.jsonl, or the state
                   file of a task from before there was a journal
  orchestrated     the recorder knows it, else the session loaded the skill
                   (review_numbers.py decides, as it does for the numbers)
  plain session    none of these
Several kinds in one session: every one is printed, and the one that started
last is the recommendation. Exit 2 = nothing found.
PM_DATA_DIR overrides ~/.claude/pm, as in pm itself.
"""
import argparse
import glob
import json
import os
import re
import sys

# realpath: the skill is installed as a link, its siblings are found in the repo.
HERE = os.path.dirname(os.path.realpath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "solo-retro", "scripts")]
import review_numbers
import retro
from review_numbers import recorder, shift_counts

SOLO, EXECUTOR, RECORDED, UNRECORDED, PLAIN = KINDS = (
    "solo shift", "executor run", "orchestrated run, recorded", "orchestrated run, not recorded", "plain session")
FILES = dict(zip(KINDS, ("modes/solo.md", "modes/executor.md", "modes/orchestrated.md", "modes/orchestrated.md", "modes/session.md")))
# retro.py as a command looks only here; read from this module its lookup follows PM_DATA_DIR, as pm does.
RETRO_ROOT, retro.PM_ROOT = retro.PM_ROOT, recorder.pm_root()
# retro.find_state takes any part of a file name; a word of a session's name must not hit one.
SHIFT_ID = re.compile(r"(?:\d{4}-\d\d-\d\d-)?[0-9a-f]{8}[0-9a-f-]*(?:-\w{1,2})?")


def run(kind, start, topic, argument, session=None):
    return {"kind": kind, "start": start, "topic": topic or "(no topic)", "argument": argument, "session": session}


# ---- solo

def solo_run(path):
    """The shift of a state file, None when the file is not one."""
    if not path or not os.path.isfile(path) or path.endswith(shift_counts.SIDECARS) or not path.endswith(".md"):
        return None
    path = os.path.realpath(path)
    try:
        state = retro.read_state(path)
    except (OSError, ValueError):
        return None
    if state["status"] == "?":
        return None
    window = shift_counts.window(path)
    shift = re.sub(r"^\d{4}-\d\d-\d\d-", "", os.path.basename(path)[:-len(".md")])
    project = os.path.basename(os.path.dirname(os.path.dirname(path)))
    found = retro.find_state(shift, project)
    own = found and os.path.realpath(found) == path and os.path.realpath(RETRO_ROOT) == os.path.realpath(retro.PM_ROOT)
    # a shift that is still open, or whose window is unknown, has at least its Log
    start = window.stretches[0].start if window.stretches else shift_counts.parse_stamp(shift_counts.log_start(state["text"]))
    return run(SOLO, start or os.path.getmtime(path), f"{project}, {len(state['tasks'])} task(s), {state['status'].split(' ')[0]}",
               f"{shift} --project {project}" if own else f"--state {path}", shift_counts.session_of(shift))


def newest_shift(project, part=""):
    """The state file written last whose name holds `part`. Other files lie in
    the same folder, and retro.find_state takes the newest whatever it is."""
    files = glob.glob(os.path.join(retro.PM_ROOT, project or "*", ".shift", f"*{part}*.md"))
    return next((r for r in map(solo_run, sorted(files, key=os.path.getmtime, reverse=True)) if r), None)


def solo_of(target, project):
    """The newest shift a shift id or a session names."""
    if not SHIFT_ID.fullmatch(target):
        return None
    # a second shift of one session on one day is <session>-2, and a resumed one may carry another session's name
    exact = solo_run(retro.find_state(target, project)) or newest_shift(project, target)
    if exact and target != exact["session"]:
        return exact
    resumed = {e["state"] for e in shift_counts.read_events()[0] or [] if e["session"].startswith(target)
               and e["state"].startswith(os.path.realpath(retro.PM_ROOT) + os.sep)
               and (not project or os.path.basename(os.path.dirname(os.path.dirname(e["state"]))) == project)}
    return newest([exact, newest_shift(project, f"{target}-"), *map(solo_run, sorted(resumed))])


# ---- executor

def executor_runs(project):
    """Every run the executor's journals hold: {..., names: what it can be asked for by}."""
    root = recorder.pm_root()
    runs = {}
    for path in glob.glob(os.path.join(root, project or "*", ".executor", "journal.jsonl")):
        slug = os.path.basename(os.path.dirname(os.path.dirname(path)))
        for e in recorder.read_lines(path, lambda e: isinstance(e["task_id"], str) and shift_counts.parse_ts(e["ts"]))[0]:
            at = shift_counts.parse_ts(e["ts"])
            r = runs.setdefault((slug, str(e.get("run_id") or (e["task_id"], e.get("pid")))),
                                {**run(EXECUTOR, at, f"{slug}, {e.get('kind') or 'run'} {e['task_id']}", slug), "names": {e["task_id"]}})
            r["start"] = min(r["start"], at)
            r["names"].update(str(x) for x in [e.get("run_id")] + [s.get(k) for s in e.get("subs") or [] if isinstance(s, dict) for k in ("id", "session")] if x)
    journaled = {(slug, n) for (slug, _), r in runs.items() for n in r["names"]}
    for path in glob.glob(os.path.join(root, project or "*", ".executor", "*.json")):
        slug = os.path.basename(os.path.dirname(os.path.dirname(path)))
        try:
            with open(path, encoding="utf-8") as f:
                e = json.load(f)
            task, at = e["task_id"], shift_counts.parse_ts(e["started"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if at and isinstance(task, str) and (slug, task) not in journaled:
            runs[path] = {**run(EXECUTOR, at, f"{slug}, {e.get('kind') or 'run'} {task}, not in the journal", slug), "names": {task}}
    return list(runs.values())


def executor_of(target, project):
    whole_id = re.fullmatch(r"[0-9a-f]{8}[0-9a-f-]*", target)
    return newest([r for r in executor_runs(project) if target in r["names"] or whole_id and any(n.startswith(target) for n in r["names"])])


# ---- the rest: review_numbers.py knows them

def session_run(found):
    if not found:
        return None
    kind = {"recorded": RECORDED, "unrecorded": UNRECORDED, "session": PLAIN}[found["mode"]]
    session = (found["meta"]["sessions"] or [None])[0]
    start = found["window"][0] if found["window"] else (found["row"] or {}).get("opened")
    topic = ", ".join(x for x in (found["meta"]["project"], found["meta"]["topic"]) if x) if kind == RECORDED else review_numbers.title_of(session)
    return run(kind, start, topic, found["folder"] or session, session)


def newest(runs):
    return max((r for r in runs if r), key=lambda r: r["start"] or 0, default=None)


def newest_of_each(project):
    other_kind = lambda session: solo_of(session, None) or executor_of(session, None)
    return [r for r in (newest_shift(project), newest(executor_runs(project)),
                        *map(session_run, review_numbers.newest_of_each(project, other_kind))) if r]


def of_session(session, project):
    """Every kind of run this session holds; "plain" only when it holds no other."""
    runs = [solo_of(session, project), executor_of(session, project), session_run(review_numbers.find(session, project))]
    runs = [r for r in runs if r]
    return [r for r in runs if r["kind"] != PLAIN] or runs


def detect(target, project):
    if target == "latest":
        each = newest_of_each(project)
        last = newest([r for r in each if r["kind"] != PLAIN] or each)
        if not last or not last["session"]:
            return [last] if last else []
        return [last] + [r for r in of_session(last["session"], project) if r["kind"] not in (last["kind"], PLAIN)]
    # A path names one thing, whatever else its session did.
    if os.path.exists(target) or os.sep in target:
        path = os.path.realpath(target)
        known = recorder.holds_run(path) or any(r["run"] == path for r in recorder.rows())
        found = solo_run(path) or (session_run(review_numbers.recorded(path)) if known else None)
        return [found] if found else []
    if re.fullmatch(r"[0-9a-f]{8}[0-9a-f-]*", target):
        return of_session(target, project)
    named = [r for r in (solo_of(target, project), executor_of(target, project)) if r]
    session = None if named else review_numbers.by_name(target)
    return of_session(session, project) if session else named


def line(r):
    return " | ".join((review_numbers.clock(r["start"]), r["kind"], " ".join(r["topic"].split()), FILES[r["kind"]], f"argument: {r['argument']}"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?")
    ap.add_argument("--project")
    a = ap.parse_args()
    recorder.print_anything()
    found = detect(a.target, a.project) if a.target else []
    if found:
        found.sort(key=lambda r: -(r["start"] or 0))
        print("\n".join(map(line, found)))
        print(f"{len(found)} kinds of run in one session: ask which one. Recommended: {found[0]['kind']}, it started last." if len(found) > 1
              else f"Read and follow {FILES[found[0]['kind']]}.")
        return 0
    each = newest_of_each(a.project)
    print((f"Nothing found for {a.target!r}. " if a.target else "") + (
        "The newest run of each kind, to choose from:" if each else "No run of any kind is on disk" + (f" for project {a.project}." if a.project else ".")))
    print("\n".join(map(line, each)), end="\n" if each else "")
    return 2 if a.target or not each else 0


if __name__ == "__main__":
    sys.exit(main())
