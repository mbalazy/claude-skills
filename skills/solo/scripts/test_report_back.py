#!/usr/bin/env python3
"""Tests for report_to.py and shot.sh. Run: python3 test_report_back.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
ID_A = "aaaaaaaa-0000-4000-8000-000000000001"
ID_B = "bbbbbbbb-0000-4000-8000-000000000002"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        os.makedirs(os.path.join(self.dir, "sessions"))
        self.env = dict(os.environ, SOLO_SESSIONS_GLOB=os.path.join(self.dir, "sessions", "*.json"),
                        HOME=self.dir, PM_DATA_DIR=os.path.join(self.dir, "pm"))
        self.env.pop("CLAUDE_CONFIG_DIR", None)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            p.kill()
            p.wait()
        self.tmp.cleanup()

    def session(self, sid, name, pid=None):
        """A session file; without a pid it gets a live process of its own."""
        if pid is None:
            p = subprocess.Popen(["sleep", "60"])
            self.procs.append(p)
            pid = p.pid
        with open(os.path.join(self.dir, "sessions", f"{pid}.json"), "w") as fh:
            json.dump({"pid": pid, "sessionId": sid, "name": name, "cwd": "/x"}, fh)

    def state(self, *header):
        path = os.path.join(self.dir, "state.md")
        with open(path, "w") as fh:
            fh.write("# solo x\n\n## Status: open now\n" + "\n".join(header) + "\n\n## Queue\n\n## Log\n")
        return path

    def run_(self, script, *args):
        cmd = [os.path.join(HERE, script), *args]
        return subprocess.run(cmd, capture_output=True, text=True, env=self.env)


class ReportTo(Base):
    def resolve(self, value):
        r = self.run_("report_to.py", "resolve", self.state(f"report-to: {value}"))
        return r.returncode, r.stdout.strip()

    def test_id_finds_a_renamed_session(self):
        self.session(ID_A, "new name")
        self.assertTrue(self.resolve(f"{ID_A} old name")[1].startswith("send: new name   ("))

    def test_name_finds_a_resumed_session(self):
        self.session(ID_B, "lead one")
        self.assertTrue(self.resolve(f"{ID_A} lead one")[1].startswith("send: lead one   ("))

    def test_id_wins_over_a_namesake(self):
        self.session(ID_A, "renamed")
        self.session(ID_B, "lead")
        self.assertTrue(self.resolve(f"{ID_A} lead")[1].startswith("send: renamed   ("))

    def test_skips(self):
        self.session(ID_B, "lead", pid=99999999)  # dead process
        self.assertEqual(self.resolve(f"{ID_A} lead"), (0, "skip: session 'lead' is not running"))
        self.assertEqual(self.resolve("off"), (0, "skip: off"))
        r = self.run_("report_to.py", "resolve", self.state("rig: OK"))
        self.assertEqual(r.stdout.strip(), "skip: the state file has no report-to line")

    def test_two_namesakes_are_never_guessed(self):
        self.session("cccccccc-0000-4000-8000-000000000003", "lead")
        self.session(ID_B, "lead")
        self.assertTrue(self.resolve(f"{ID_A} lead")[1].startswith("skip: 2 running sessions"))

    def test_own_session_gets_no_message(self):
        self.session(ID_A, "me", pid=os.getpid())
        self.assertEqual(self.resolve(f"{ID_A} me")[1], "skip: this session is the one that does the acceptance")

    def test_malformed_is_an_error(self):
        self.assertEqual(self.resolve("lead")[0], 1)

    def test_line(self):
        self.session(ID_A, "me", pid=os.getpid())
        self.session(ID_B, "other one")
        self.assertEqual(self.run_("report_to.py", "line").stdout.strip(), f"report-to: {ID_A} me")
        self.assertEqual(self.run_("report_to.py", "line", "other one").stdout.strip(),
                         f"report-to: {ID_B} other one")
        self.assertEqual(self.run_("report_to.py", "line", "nobody").returncode, 1)


class Shot(Base):
    def setUp(self):
        super().setUp()
        self.img = os.path.join(self.dir, "in.jpg")
        with open(self.img, "w") as fh:
            fh.write("x")

    def test_copy_names_and_never_overwrites(self):
        out = os.path.join(self.dir, "my shots")
        st = self.state(f"shots: {out}")
        for _ in range(2):
            r = self.run_("shot.sh", st, "ACME-1", "home: after/fix", self.img)
            self.assertEqual(r.returncode, 0, r.stderr)
        files = sorted(os.listdir(out))
        self.assertEqual(len(files), 2)
        self.assertRegex(files[1], r"^\d{4}-ACME-1-home-after-fix(-2)?\.jpg$")
        self.assertEqual(self.run_("shot.sh", "--count", st).stdout.strip(), f"2 in {out}")

    def test_off_and_missing_line_do_nothing(self):
        for header in ("shots: off", "rig: OK"):
            r = self.run_("shot.sh", self.state(header), "ACME-1", "x", self.img)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, "shots: off"))

    def test_errors(self):
        self.assertEqual(self.run_("shot.sh", self.state("shots: rel/dir"), "A", "x", self.img).returncode, 1)
        self.assertEqual(self.run_("shot.sh", self.state(f"shots: {self.dir}/s"), "A", "x", "/nope.png").returncode, 1)

    def test_default_dir_uses_the_group(self):
        for slug, body in (("orbit-ios", "name: x\ngroup: orbit\n"), ("vega", "name: y\n")):
            os.makedirs(os.path.join(self.dir, "pm", slug))
            with open(os.path.join(self.dir, "pm", slug, "project.yaml"), "w") as fh:
                fh.write(body)
        self.assertRegex(self.run_("shot.sh", "--dir", "orbit-ios", "oi-1").stdout, r"/Documents/orbit/solo-[\d-]{10}/oi-1\n$")
        self.assertRegex(self.run_("shot.sh", "--dir", "vega", "vega-2").stdout, r"/Documents/vega/solo-[\d-]{10}/vega-2\n$")
        self.assertRegex(self.run_("shot.sh", "--dir", "none", "n-1").stdout, r"/Documents/none/solo-[\d-]{10}/n-1\n$")


if __name__ == "__main__":
    sys.exit(unittest.main())
