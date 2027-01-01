#!/usr/bin/env python3
"""Tests of check-queue.py on a synthetic tracker. Run: python3 test_check_queue.py

pm data, HOME, the code repo and `pm` itself are fakes in a temp directory."""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "check-queue.py")
CONTRACT = os.path.join(HERE, "..", "..", "solo", "prompts", "queue-contract.md")

SHARED = """<!-- solo-prep:shared:start -->
- Internal ids (demo-1) never enter the repo.
<!-- solo-prep:shared:end -->"""
DECIDED = "- DECIDED: runtime --no-runtime, user, 2026-01-02\n- DECIDED: base main, user, 2026-01-02"
HANDOFF = """report-to: off

```
cd /nowhere
claude --autocompact 400k
/solo demo-1 --no-runtime --base main
```"""


def task(task_id, fields, spec):
    head = "\n".join(f"{k}: {v}" for k, v in fields.items())
    return f"---\nid: {task_id}\n{head}\n---\n<!-- spec:start -->\n{spec}\n<!-- spec:end -->\n"


def spec(sections):
    return "\n\n".join(f"## {name}\n{text}" for name, text in sections.items())


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.realpath(tmp.name)
        self.repo = os.path.join(self.dir, "repo")
        self.pm = os.path.join(self.dir, "pm", "demo")
        self.bin = os.path.join(self.dir, "bin")
        for d in (self.repo, self.pm, self.bin, os.path.join(self.dir, "home")):
            os.makedirs(d)
        for args in (["init", "-q", "-b", "main"],
                     ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", "-C", self.repo, *args], check=True)
        self.profile("")
        self.write("project.yaml", f"prefix: demo\npath: {self.repo}\n")
        self.parent()
        self.sub(2, 10)
        self.sub(3, 20, depends_on="[demo-2]")

    def write(self, name, text):
        with open(os.path.join(self.pm, name), "w", encoding="utf-8") as fh:
            fh.write(text)

    def profile(self, text):
        path = os.path.join(self.bin, "pm")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"#!/bin/sh\ncat <<'EOF'\n{text}\nEOF\n")
        os.chmod(path, 0o755)

    def parent(self, context=DECIDED, launch="Gate: make check"):
        self.write("demo-1-parent.md", task("demo-1", {"title": "t", "status": "todo", "brief": "goal"}, spec({
            "Description": "d", "Context": context, "Pinned sources": "none", "Queue and delivery": "q",
            "Shared constraints": SHARED, "Acceptance Criteria": "- [ ] a", "Verification and launch": launch,
            "Open Questions": "none", "Next Steps": "- [ ] n"})))

    def sub(self, n, order, shared=SHARED, branch=None, **fields):
        self.write(f"demo-{n}-sub.md", task(f"demo-{n}", dict({
            "title": "t", "status": "todo", "parent": "demo-1", "brief": "goal", "ac": "make check",
            "order": order, "branch": branch or f"feat/b{n}"}, **fields), spec({
                "Description": "d", "Bug as the user sees it": "b", "Reporter's scenario": "r", "Context": shared,
                "Decided approach": "a", "Acceptance Criteria": "- [ ] a",
                "Verification recipe": "negative control: none needed", "Open Questions": "none",
                "Next Steps": "- [ ] n"})))

    def check(self, *args, script=SCRIPT):
        env = {k: v for k, v in os.environ.items()
               if k not in ("SIM_UDID", "WDA_PORT", "ANDROID_SERIAL", "U2_PORT", "CLAUDE_CONFIG_DIR")}
        env.update(HOME=os.path.join(self.dir, "home"), PM_DATA_DIR=os.path.join(self.dir, "pm"),
                   PATH=self.bin + os.pathsep + os.environ["PATH"])
        p = subprocess.run([sys.executable, script, "demo-1", *args], capture_output=True, text=True, env=env)
        self.assertEqual(p.stderr, "")
        return p.returncode, p.stdout


class StartHere(Base):
    def test_a_tracker_without_launch_block_and_report_to_is_ready(self):
        code, out = self.check("--start-here")
        self.assertEqual(code, 0, out)
        self.assertNotIn("launch", out)
        self.assertNotIn("report-to", out)

    def test_the_same_tracker_is_not_ready_for_a_handoff(self):
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("no launch line '/solo demo-1", out)
        self.assertIn("no launcher line", out)
        self.assertIn("no 'report-to:' line", out)

    def test_a_handoff_tracker_is_ready_both_ways(self):
        self.parent(launch=HANDOFF)
        for args in ((), ("--start-here",)):
            code, out = self.check(*args)
            self.assertEqual(code, 0, out)

    def test_a_named_session_that_is_not_running_is_not_looked_up(self):
        self.parent(launch=HANDOFF.replace("report-to: off", "report-to: nobody"))
        self.assertIn("report-to", self.check()[1])
        self.assertNotIn("report-to", self.check("--start-here")[1])

    def test_every_other_check_stays(self):
        self.sub(3, 10, shared=SHARED.replace("never", "may"), branch="feat/b2")
        code, out = self.check("--start-here")
        self.assertEqual(code, 1)
        for text in ("shared block differs", "share branch feat/b2", "share order 10"):
            self.assertIn(text, out)

    def test_the_runtime_mode_comes_from_the_decided_line(self):
        self.profile("  runtime skill: web-verify")
        self.parent(context=DECIDED.replace("--no-runtime", "--web"))
        code, out = self.check("--start-here")
        self.assertEqual(code, 1)
        self.assertIn(".web-verify/config.md is missing", out)
        os.makedirs(os.path.join(self.repo, ".web-verify"))
        with open(os.path.join(self.repo, ".web-verify", "config.md"), "w", encoding="utf-8") as fh:
            fh.write("x\n")
        self.assertEqual(self.check("--start-here")[0], 0)

    def test_a_runtime_choice_nobody_wrote_down_is_an_error(self):
        self.profile("  runtime skill: web-verify")
        for line in ("", "\n- DECIDED: runtime off, user, 2026-01-02"):       # written down, in a form the runner skips
            self.parent(context="- DECIDED: base main, user, 2026-01-02" + line)
            code, out = self.check("--start-here")
            self.assertEqual(code, 1)
            self.assertIn("no 'DECIDED: runtime", out)
            self.assertEqual("does not count" in out, bool(line))

    def test_the_base_comes_from_the_decided_line(self):
        self.parent(context=DECIDED.replace("base main", "base gone"))
        code, out = self.check("--start-here")
        self.assertEqual(code, 1)
        self.assertIn("base branch gone not found", out)

    def test_of_two_lines_the_last_holds_and_the_first_is_named(self):
        self.parent(context="- DECIDED: runtime --web, user, 2026-01-01\n- DECIDED: base gone, user, 2026-01-01\n" + DECIDED)
        code, out = self.check("--start-here")
        self.assertEqual(code, 0, out)
        for line in ("DECIDED: runtime --web, user, 2026-01-01", "DECIDED: base gone, user, 2026-01-01"):
            self.assertRegex(out, rf"WARN .*the last one holds - remove: - {line}\n")

    # Both stood in a tracker whose launch line settles the two values.
    WITHDRAWN = "- DECIDED: runtime --web, user, 2026-01-01 (withdrawn)"
    HEAD = "- DECIDED: base head 0123abc, user, 2026-01-01"

    # The synthetic tracker itself has two warnings.
    def test_a_line_of_another_form_is_named_and_does_not_count(self):
        for line in (self.WITHDRAWN, self.HEAD, "- DECIDED: runtime `--web`, user, 2026-01-01", "- DECIDED: runtime --web", "see DECIDED: base gone, x, 2026-01-01",
                     "- DECIDED: base: gone, user, 2026-01-02", "- **DECIDED:** base gone, user, 2026-01-02", "- Decided: base gone, user, 2026-01-02",
                     "- DECIDED: runtime: --web, user, 2026-01-02", "We decided the Runtime and the base on a call"):
            for context in (f"{line}\n{DECIDED}", f"{DECIDED}\n{line}"):
                with self.subTest(context):
                    self.parent(context=context)
                    code, out = self.check("--start-here")
                    self.assertEqual(code, 0, out)
                    self.assertRegex(out, r"WARN .*does not count as .*" + re.escape(line) + r"\n")
                    self.assertIn("3 warning(s)", out)

    def test_a_handoff_reads_none_of_these_lines(self):
        want = None
        for lines in ("", self.WITHDRAWN, self.HEAD, "- DECIDED: runtime --web, user, 2026-01-03\n- DECIDED: base gone, user, 2026-01-03"):
            with self.subTest(lines):
                self.parent(context=f"{DECIDED}\n{lines}", launch=HANDOFF)
                code, out = self.check("-v")
                want = want or out
                self.assertEqual((code, out), (0, want))

    def test_other_decisions_are_left_alone(self):
        self.parent(context=DECIDED + "\n- DECIDED: runtime-config stays\n- DECIDED: baseline kept")
        self.assertIn("2 warning(s)", self.check("--start-here")[1])


class Siblings(Base):
    """The solo skill is the directory next to this one, never the installed copy."""

    def setUp(self):
        super().setUp()
        self.skills = os.path.join(self.dir, "skills")
        self.copy = os.path.join(self.skills, "solo-prep", "scripts", "check-queue.py")
        os.makedirs(os.path.dirname(self.copy))
        shutil.copy(SCRIPT, self.copy)
        self.stub(os.path.join(self.dir, "home", ".claude", "skills"), "installed")
        self.parent(launch=HANDOFF)

    def stub(self, skills, text):
        scripts = os.path.join(skills, "solo", "scripts")
        os.makedirs(scripts)
        with open(os.path.join(scripts, "report_to.py"), "w", encoding="utf-8") as fh:
            fh.write(f"print('skip: {text}')\n")

    def test_the_sibling_is_used(self):
        self.stub(self.skills, "sibling")
        out = self.check("-v", script=self.copy)[1]
        self.assertIn("skip: sibling", out)
        self.assertNotIn("installed", out)

    def test_without_a_sibling_the_installed_one_is_not_taken(self):
        out = self.check("-v", script=self.copy)[1]
        self.assertIn("report_to.py not found", out)
        self.assertNotIn("installed", out)

    def test_through_a_symlink_the_real_sibling_is_used(self):
        self.stub(self.skills, "sibling")
        link = os.path.join(self.dir, "linked")
        os.symlink(os.path.join(self.skills, "solo-prep"), link)
        self.assertIn("skip: sibling", self.check("-v", script=os.path.join(link, "scripts", "check-queue.py"))[1])


class Contract(unittest.TestCase):
    def test_the_contract_names_every_heading_the_checker_demands_of_a_sub(self):
        mod_spec = importlib.util.spec_from_file_location("check_queue", SCRIPT)
        mod = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(mod)
        with open(CONTRACT, encoding="utf-8") as fh:
            text = fh.read()
        for name in mod.SUB_REQUIRED + mod.SUB_EXPECTED:
            self.assertIn(f"`## {name}`", text)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    unittest.main()
