#!/usr/bin/env python3
"""Tests for journals.py. Run: python3 test_journals.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))


def entry(i, day, tags, cost=0, **more):
    return {"id": i, "ts": f"{day}T10:00:00Z", "symptom": f"symptom {i}", "tags": tags, "cost_min": cost, **more}


class Journals(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.journal("vega", [entry("a", "2030-01-01", ["hang"], 10), entry("b", "2030-01-02", ["hang", "gate"], 5),
                              entry("c", "2030-01-03", ["gate"], 7, fix="a timeout in note.sh:3"),
                              entry("d", "2030-01-04", ["gate"], 9),
                              entry("e", "2030-01-05", ["review"], fix="see x", resolves=["d"])])
        self.journal("lyra", [entry("d", "2030-02-01", ["hang"], 3), entry("blank", "2030-02-02", [], fix="  ")], tail="{broken\n")
        self.journal("orion", [entry("o", "2029-01-01", ["hang"], 100)], yaml="name: orion\narchived: true\n")

    def tearDown(self):
        self.tmp.cleanup()

    def journal(self, project, entries, yaml="name: x\narchived: false\n", tail=""):
        folder = os.path.join(self.tmp.name, project)
        os.makedirs(os.path.join(folder, ".journal"))
        with open(os.path.join(folder, "project.yaml"), "w") as f:
            f.write(yaml)
        with open(os.path.join(folder, ".journal", "solo.jsonl"), "w") as f:
            f.write("".join(json.dumps(e) + "\n" for e in entries) + tail)

    def run_(self, *args):
        r = subprocess.run([sys.executable, os.path.join(HERE, "journals.py"), *args], capture_output=True, text=True,
                           env=dict(os.environ, PM_DATA_DIR=self.tmp.name))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def ids(self, half, *args):
        return [(e["project"], e["id"]) for e in json.loads(self.run_("--json", *args))[half]["entries"]]

    def test_open_is_no_fix_and_not_resolved_in_its_own_journal(self):
        # vega's "d" is resolved there; lyra's entry with the same id is not
        self.assertEqual(self.ids("live"), [("vega", "a"), ("vega", "b"), ("lyra", "d"), ("lyra", "blank")])

    def test_archived_apart(self):
        self.assertEqual(self.ids("archived"), [("orion", "o")])
        out = self.run_()
        self.assertIn("5 open of 8 entries in 3 projects", out)
        self.assertIn("## Live projects: 4 open of 7 entries, 18 min", out)
        self.assertIn("## Archived projects: 1 open of 1 entries, 100 min", out)

    def test_groups(self):
        live = json.loads(self.run_("--json"))["live"]
        self.assertEqual(live["tags"][0], {"tag": "hang", "open": 3, "cost_min": 18, "oldest": "2030-01-01",
                                           "newest": "2030-02-01", "projects": {"vega": 2, "lyra": 1}})
        self.assertEqual([t["tag"] for t in live["tags"]], ["hang", "(no tag)", "gate"])

    def test_filters(self):
        self.assertEqual(self.ids("live", "--tag", "gate"), [("vega", "b")])
        self.assertEqual(self.ids("live", "--project", "lyra", "--tag", "hang"), [("lyra", "d")])
        self.assertEqual(self.ids("archived", "--project", "lyra"), [])

    def test_list_and_unreadable(self):
        out = self.run_("--list")
        self.assertIn("- vega b [hang, gate] symptom b", out)
        self.assertRegex(out, r"unreadable entry, not counted: .*lyra/\.journal/solo\.jsonl:3\n")


if __name__ == "__main__":
    unittest.main()
