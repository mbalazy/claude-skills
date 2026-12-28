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

    def test_project_session(self):
        self.assertEqual(self.suggested(self.evidence("vega")), self.root("vega"))

    def test_no_project(self):
        self.assertEqual(self.suggested("nothing"), os.path.join(self.home, ".claude/session-digest"))

    def test_no_project_with_another_config_dir(self):
        cfg = os.path.join(self.home, "cfg")
        os.symlink(os.path.join(self.home, ".claude"), cfg)
        self.assertEqual(self.suggested("nothing", CLAUDE_CONFIG_DIR=cfg),
                         os.path.join(self.home, ".claude/session-digest"))

    def test_an_earlier_fallback_digest_is_not_a_project(self):
        old = os.path.join(self.home, ".claude/session-digest/digest-2026-01-01-x/digest.md")
        os.makedirs(os.path.dirname(old))
        with open(old, "w") as fh:
            fh.write("x\n")
        self.assertEqual(self.suggested("~/.claude/session-digest/digest-2026-01-01-x/digest.md", self.evidence("vega")),
                         self.root("vega"))

    def test_two_projects_first_by_name(self):
        self.assertEqual(self.suggested(self.evidence("vega"), self.evidence("alpha")), self.root("alpha"))


if __name__ == "__main__":
    unittest.main()
