#!/usr/bin/env python3
"""Tests for find_run.py, open_overview.py and the texts they lead to. Run: python3 test_find_run.py"""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

from test_review_numbers import ID_A, ID_B, LOADED, T0, Helpers, human, says
from test_recorder import stamp
import find_run

SKILL = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..")
SKILLS = os.path.join(SKILL, "..")
SIBLING = re.compile(r"<skill>/(\.\./[\w./-]*\w)")
ID_C, ID_D = "cccccccc-0000-4000-8000-000000000003", "dddddddd-0000-4000-8000-000000000004"
ID_E = "eeeeeeee-0000-4000-8000-000000000005"
MODES = {find_run.SOLO: "modes/solo.md", find_run.EXECUTOR: "modes/executor.md", find_run.RECORDED: "modes/orchestrated.md",
         find_run.UNRECORDED: "modes/orchestrated.md", find_run.PLAIN: "modes/session.md"}


def read(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return f.read()


def quoted(skill):
    """The trigger phrases of a skill's description."""
    return set(re.findall(r'"([^"]+)"', re.search(r"^description: (.*)$", read(SKILLS, skill, "SKILL.md"), re.M).group(1).lower()))


class Find(Helpers):
    def setUp(self):
        super().setUp()
        # solo-retro looks under the home folder, the executor's journal is pm's: here one folder
        self.pm = os.path.join(self.home, ".claude", "pm")
        self.env["PM_DATA_DIR"] = os.environ["PM_DATA_DIR"] = self.pm
        self.env.pop("CLAUDE_CODE_SESSION_ID")

    def find(self, *args, code=0):
        """[(kind, file, argument)] and the last line"""
        r = self.script("find_run.py", *args)
        self.assertEqual((r.returncode, r.stderr), (code, ""), r.stdout)
        lines = [x.split(" | ") for x in r.stdout.splitlines() if " | " in x]
        for x in lines:
            self.assertEqual((len(x), x[3]), (5, MODES[x[1]]))
        return [(x[1], x[4][len("argument: "):]) for x in lines], r.stdout

    def shift(self, name, project="vega", start=100, sessions=(), heading="## Status: closed 2020-09-13 15:00 (opened 2020-09-13 14:00)"):
        path = self.write(os.path.join(self.pm, project, ".shift", f"2020-09-13-{name}.md"), f"# solo {name}\n\n{heading}\nproject: {project}\n\n## Log\n")
        for s in sessions:
            with open(self.write(os.path.join(self.home, ".claude", "solo", "events.jsonl"), self.solo_log()), "a") as f:
                f.write(json.dumps({"ev": "armed", "state": path, "session": s, "epoch": T0 + start, "max_hours": 8}) + "\n")
        return path

    def solo_log(self):
        path = os.path.join(self.home, ".claude", "solo", "events.jsonl")
        return read(path) if os.path.exists(path) else ""

    def executor(self, *events, project="orbit"):
        self.write(os.path.join(self.pm, project, ".executor", "journal.jsonl"), "".join(json.dumps({"project": project, "kind": "run-epic", **e}) + "\n" for e in events))

    def epic(self, start=50):
        self.executor({"event": "start", "ts": stamp(start), "task_id": "orbit-1", "run_id": ID_D, "pid": 1},
                      {"event": "end", "ts": stamp(start + 9), "task_id": "orbit-1", "run_id": ID_D, "pid": 1, "subs": [{"id": "orbit-2", "session": ID_C}]})

    def test_a_solo_shift(self):
        path = self.shift(ID_A, sessions=[ID_A])
        self.transcript([human(0, "go"), says(5, "on it", end=True)])
        expected = [(find_run.SOLO, f"{ID_A} --project vega")]
        for target in (path, ID_A, ID_A[:8], f"2020-09-13-{ID_A}", "latest"):
            with self.subTest(target):
                found, said = self.find(target)
                self.assertEqual(found, expected)
                self.assertIn("Read and follow modes/solo.md.", said)
        self.assertEqual(self.find(ID_A, "--project", "vega")[0], expected)

    def test_the_argument_is_one_solo_retro_takes(self):
        path = self.shift(ID_A)
        elsewhere = self.write(os.path.join(self.home, "copy", "2020-09-13-x.md"), read(path))
        for target in path, elsewhere:
            [(_, argument)], _ = self.find(target)
            r = self.run_retro(*argument.split())
            self.assertIn(f"\nstate: {target}\n", r)
        self.assertTrue(argument.startswith("--state "))

    def run_retro(self, *args):
        r = subprocess.run([sys.executable, os.path.join(SKILLS, "solo-retro", "scripts", "retro.py"), *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_a_session_with_several_shifts(self):
        self.shift(ID_A, start=100, sessions=[ID_A])
        self.shift(f"{ID_A}-2", start=900, sessions=[ID_A])
        self.assertEqual(self.find(ID_A)[0], [(find_run.SOLO, f"{ID_A}-2 --project vega")])
        self.assertEqual(self.find(f"{ID_A}-2")[0], [(find_run.SOLO, f"{ID_A}-2 --project vega")])
        # taken over by a session whose id is in no file name
        self.shift(ID_C, start=2000, sessions=[ID_C, ID_B])
        self.assertEqual(self.find(ID_B)[0], [(find_run.SOLO, f"{ID_C} --project vega")])

    def test_files_next_to_a_state_file_are_no_shift(self):
        path = self.shift(ID_A)
        report = self.write(path[:-3] + "-report.md", read(path))
        other = self.write(os.path.join(self.home, "notes.md"), "# notes\n")
        for target in (report, other, self.home, os.path.join(self.home, "nothing.md")):
            self.assertIn("Nothing found for", self.find(target, code=2)[1])

    def test_other_files_of_the_folder_are_skipped(self):
        path = self.shift(ID_A)
        folder = os.path.dirname(path)
        self.write(os.path.join(folder, "takeover-decisions.md"), "# decisions\n")
        self.write(os.path.join(folder, f"2020-09-13-{ID_A}-notes.md"), "# notes\n")
        with open(os.path.join(folder, "odd.md"), "wb") as f:
            f.write(b"\xff\xfe## Status: closed\n")
        os.utime(path, (T0, T0))
        expected = [(find_run.SOLO, f"{ID_A} --project vega")]
        for args in ((), ("latest",), ("latest", "--project", "vega"), (ID_A,), (ID_A[:8],)):
            with self.subTest(args):
                self.assertEqual(self.find(*args)[0], expected)
        # of two shifts still the newer one
        second = self.shift(f"{ID_A}-2")
        os.utime(second, (T0 + 9, T0 + 9))
        for args in ((), ("latest",), (ID_A[:8],)):
            self.assertEqual(self.find(*args)[0], [(find_run.SOLO, f"{ID_A}-2 --project vega")], args)

    def test_another_pm_folder(self):
        # what lies in the usual folder must not be seen, by any way to it
        self.shift(ID_A, sessions=[ID_A, ID_B])
        self.epic()
        self.env["PM_DATA_DIR"] = self.pm = os.path.join(self.home, "elsewhere")
        for args in ((), ("latest",), (ID_A,), (ID_B,), ("orbit-1",)):
            with self.subTest(args):
                self.assertIn("No run of any kind is on disk", self.find(*args, code=2)[1])
        # solo-retro's script looks in the usual folder only, so it is given the file
        path = self.shift(ID_C)
        for args in ((), ("latest",), (ID_C,), (ID_C[:8], "--project", "vega"), (path,)):
            with self.subTest(args):
                self.assertEqual(self.find(*args)[0], [(find_run.SOLO, f"--state {path}")])
        self.assertIn(f"\nstate: {path}\n", self.run_retro("--state", path))
        self.epic()
        self.assertEqual(self.find("orbit-1")[0], [(find_run.EXECUTOR, "orbit")])

    def test_an_executor_run(self):
        self.epic()
        for target in ("orbit-1", "orbit-2", ID_D, ID_D[:8], ID_C, "latest"):
            with self.subTest(target):
                found, said = self.find(target)
                self.assertEqual(found, [(find_run.EXECUTOR, "orbit")])
                self.assertIn("orbit, run-epic orbit-1", said)
        self.find("orbit-1", "--project", "vega", code=2)
        # from before the journal: only the state file of the task
        self.write(os.path.join(self.pm, "orbit", ".executor", "orbit-7.json"), json.dumps({"task_id": "orbit-7", "kind": "run-epic", "started": stamp(-900)}))
        self.write(os.path.join(self.pm, "orbit", ".executor", "odd.json"), "[1")
        self.assertIn("orbit-7, not in the journal", self.find("orbit-7")[1])
        self.assertIn("run-epic orbit-1", self.find()[1])

    def test_an_orchestrated_run(self):
        self.transcript([LOADED, says(60, "end", end=True)])
        self.assertEqual(self.find(ID_A)[0], [(find_run.UNRECORDED, ID_A)])
        self.assertEqual(self.find("latest")[0], [(find_run.UNRECORDED, ID_A)])
        self.open_("--session", ID_A)
        for target in ID_A, self.folder, "latest":
            self.assertEqual(self.find(target)[0], [(find_run.RECORDED, self.folder)])
        shutil.rmtree(self.folder)
        self.assertEqual(self.find(ID_A)[0], [(find_run.UNRECORDED, ID_A)])

    def test_a_plain_session(self):
        # a word of its name is a part of a state file's name
        self.shift(ID_A)
        self.transcript([{"type": "custom-title", "customTitle": "0000"}, human(0, "hi"), says(5, "yes", end=True)], sid=ID_B)
        for target in (ID_B, "0000"):
            found, said = self.find(target)
            self.assertEqual(found, [(find_run.PLAIN, ID_B)])
            self.assertIn("Read and follow modes/session.md.", said)

    def test_latest_is_a_plain_session_only_without_another_run(self):
        self.transcript([human(9000, "hi"), says(9005, "yes", end=True)], sid=ID_B)
        self.assertEqual(self.find("latest")[0], [(find_run.PLAIN, ID_B)])
        self.epic(start=50)
        self.assertEqual(self.find("latest")[0], [(find_run.EXECUTOR, "orbit")])

    def test_two_kinds_in_one_session(self):
        self.transcript([{"type": "custom-title", "customTitle": "my run"}, LOADED, says(5000, "end", end=True)])
        self.shift(ID_A, start=100, sessions=[ID_A])
        for target in ID_A, "my run", "latest":
            with self.subTest(target):
                found, said = self.find(target)
                self.assertEqual([k for k, _ in found], [find_run.SOLO, find_run.UNRECORDED])
                self.assertIn("2 kinds of run in one session: ask which one. Recommended: solo shift, it started last.", said)
        self.open_("--session", ID_A)
        found, said = self.find(ID_A)
        self.assertEqual([k for k, _ in found], [find_run.RECORDED, find_run.SOLO])
        self.assertIn("Recommended: orchestrated run, recorded", said)
        # a path names one of them
        self.assertEqual([k for k, _ in self.find(self.folder)[0]], [find_run.RECORDED])

    def test_no_argument_lists_the_newest_of_each(self):
        self.assertIn("No run of any kind is on disk", self.find(code=2)[1])
        self.shift(ID_C)
        self.epic()
        self.transcript([LOADED, says(60, "end", end=True)], sid=ID_B)
        self.transcript([human(0, "hi"), says(5, "yes", end=True)], sid=ID_E)
        self.transcript([LOADED, says(60, "end", end=True)])
        self.open_("--session", ID_A)
        found, said = self.find()
        self.assertEqual([k for k, _ in found], list(MODES))
        self.assertNotIn("Read and follow", said)
        found, said = self.find("no such name", code=2)
        self.assertEqual([k for k, _ in found], list(MODES))
        self.assertIn("Nothing found for 'no such name'.", said)
        self.assertEqual([k for k, _ in self.find("--project", "orbit")[0]], [find_run.EXECUTOR])
        # a session that holds another kind of run is no plain one
        self.shift(ID_E)
        self.assertNotIn(find_run.PLAIN, [k for k, _ in self.find()[0]])
        os.remove(os.path.join(self.pm, "vega", ".shift", f"2020-09-13-{ID_E}.md"))
        self.assertIn(find_run.PLAIN, [k for k, _ in self.find()[0]])
        # the session that asks is not a finished one
        self.env["CLAUDE_CODE_SESSION_ID"] = ID_E
        self.assertNotIn(find_run.PLAIN, [k for k, _ in self.find()[0]])


class Overview(Helpers):
    def test_one_line_per_journal(self):
        def journal(project, name, *days, archived=False):
            self.write(os.path.join(self.pm, project, ".journal", f"{name}.jsonl"), "".join(
                json.dumps({"id": str(n), "ts": f"2020-01-{d:02}T00:00:00Z", "symptom": "s", "fix": "x" if d == 1 else ""}) + "\n" for n, d in enumerate(days)))
            self.write(os.path.join(self.pm, project, "project.yaml"), f"archived: {str(archived).lower()}\n")
        journal("orbit", "solo", 1, 5, 3)
        journal("old", "solo", 2, archived=True)
        journal("vega", "method", 9)
        r = self.script("open_overview.py", "solo", "method", "nope")
        self.assertEqual((r.returncode, r.stdout.splitlines()), (0, [
            "solo: 2 open, oldest 2020-01-03; archived projects: 1 open, oldest 2020-01-02", "method: 1 open, oldest 2020-01-09",
            "nope: no project has entries in a journal of this name"]))


class Texts(unittest.TestCase):
    def test_the_files_the_hand_over_names(self):
        self.assertEqual(find_run.FILES, MODES)
        text = read(SKILL, "SKILL.md")
        for kind, mode in MODES.items():
            self.assertIn(f"`{mode}`", text)
            self.assertIn(kind.split(",")[0], text)
        for mode, sibling in (("solo", "../solo-retro/SKILL.md"), ("executor", "../executor-retro/SKILL.md")):
            named = SIBLING.findall(read(SKILL, "modes", f"{mode}.md"))
            self.assertIn(sibling, named)
            for path in named:
                self.assertTrue(os.path.exists(os.path.join(SKILL, path)), path)
        # the placeholders are the ones that text uses
        for name in ("<retro>/scripts/retro.py", "<solo>/"):
            self.assertIn(name, read(SKILLS, "solo-retro", "SKILL.md"))

    def test_no_trigger_of_the_other_two_is_taken(self):
        own = quoted("reviewing-runs")
        self.assertLessEqual({"sprawdź run", "jak poszedł run", "retro", "review the run"}, own)
        for other in "solo-retro", "executor-retro":
            self.assertGreater(len(quoted(other)), 3)
            self.assertEqual(own & quoted(other), set())


# Only its helpers are wanted here.
del Helpers

if __name__ == "__main__":
    unittest.main()
