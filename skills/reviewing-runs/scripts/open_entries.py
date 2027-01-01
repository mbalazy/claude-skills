#!/usr/bin/env python3
"""open_entries.py - the open entries of one journal in every pm project, in one view. Read-only.

usage: open_entries.py <journal> [--tag <tag>] [--project <slug>] [--list]

Open = the entry has no fix and no later entry of its journal resolves it.
--list adds the entries with the ids `resolves` takes. --tag and --project repeat.
The reading and the tables are solo-retro's journals.py, which knows one
journal by a constant; here the name is an argument. PM_DATA_DIR overrides
~/.claude/pm, as in pm itself.
"""
import argparse
import os
import sys

# realpath: the skill is installed as a link, its sibling is found in the repo.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "solo-retro", "scripts"))
import journals


def read(journal):
    """([project], [unreadable line]) of every project's journal with this name."""
    journals.JOURNAL = journal
    return journals.read(os.environ.get("PM_DATA_DIR") or os.path.expanduser("~/.claude/pm"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("journal")
    ap.add_argument("--tag", action="append", default=[])
    ap.add_argument("--project", action="append", default=[])
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    projects, bad = read(a.journal)
    projects = [p for p in projects if not a.project or p["project"] in a.project]
    for line in bad:
        print(f"unreadable entry, not counted: {line}")
    if not projects:
        print(f"no project has entries in a journal named {a.journal}")
        return 0
    for title, archived in (("Live projects", False), ("Archived projects", True)):
        journals.show(title, journals.view([p for p in projects if p["archived"] == archived], a.tag), a.list)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
