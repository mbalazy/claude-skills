#!/usr/bin/env python3
"""open_overview.py - how much is still open in the journals of the methods, one line per journal. Read-only.

usage: open_overview.py <journal> [<journal> ...]

Reads through open_entries.py, and that through solo-retro's journals.py: what
counts as open is decided there. The executor has a run history and no journal
of problems, so nothing of it can be open.
"""
import argparse
import sys

import open_entries
from open_entries import journals


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("journal", nargs="+")
    for name in ap.parse_args().journal:
        projects, bad = open_entries.read(name)
        if not projects:
            print(f"{name}: no project has entries in a journal of this name")
            continue
        live, old = (journals.view([p for p in projects if p["archived"] == archived], []) for archived in (False, True))
        print(f"{name}: {live['open']} open, oldest {live['oldest'] or '-'}"
              + (f"; archived projects: {old['open']} open, oldest {old['oldest'] or '-'}" if old["projects"] else "")
              + (f"; {len(bad)} unreadable line(s) not counted" if bad else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
