#!/usr/bin/env python3
"""Tests for the output directory inventory.py suggests. Run: python3 -m unittest test_inventory

Runs on made-up transcripts in a temporary HOME; reads nothing outside it.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inventory.py")
SID = "11111111-2222-3333-4444-555555555555"


class SuggestedDirTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)

    def evidence(self, project):
        """An existing evidence file of `project`, as a session would mention it."""
        rel = ".claude/pm/%s/.shift/evidence/topic-2026-01-01/record.md" % project
        path = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write("x\n")
        return "~/" + rel

    def suggested(self, *mentions, **env):
        logs = os.path.join(self.home, ".claude", "projects", "p")
        os.makedirs(logs, exist_ok=True)
        with open(os.path.join(logs, SID + ".jsonl"), "w") as fh:
            fh.write(json.dumps({"type": "user", "timestamp": "2026-01-02T10:00:00.000Z",
                                 "message": {"role": "user", "content": "see " + " ".join(mentions)}}) + "\n")
        clean = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "PM_DATA_DIR")}
        p = subprocess.run([sys.executable, "-B", SCRIPT, "--session", SID, "--out", os.path.join(self.home, "out")],
                           env=dict(clean, HOME=self.home, **env), capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        line = next(x for x in p.stdout.splitlines() if x.startswith("suggested output dir: "))
        return os.path.dirname(line.split(": ", 1)[1])

    def root(self, project):
        return os.path.join(self.home, ".claude/pm", project, ".shift/evidence")

    def test_project_wins_over_a_misc_mention(self):
        # one name on each side of "misc": the choice must not come from sorting
        for project in ("alpha", "vega"):
            with self.subTest(project):
                self.assertEqual(self.suggested(self.evidence("misc"), self.evidence(project)), self.root(project))

    def test_no_project(self):
        self.assertEqual(self.suggested("nothing"), self.root("misc"))
        self.assertEqual(self.suggested(self.evidence("misc")), self.root("misc"))

    def test_pm_data_dir_behind_a_symlink(self):
        misc, vega = self.evidence("misc"), self.evidence("vega")
        link = os.path.join(self.home, "pm-link")
        os.symlink(os.path.join(self.home, ".claude/pm"), link)
        self.assertEqual(self.suggested(misc, vega, PM_DATA_DIR=link), self.root("vega"))


if __name__ == "__main__":
    unittest.main()
