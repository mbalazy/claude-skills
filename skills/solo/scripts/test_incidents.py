#!/usr/bin/env python3
"""Tests for incidents.py, `note.sh incident` and the close. Run: python3 test_incidents.py"""
import json
import os
import re
import subprocess
import time
import unittest
from unittest import mock

import incidents
import guard
from test_shift_counts import CLOSED, DAY, HERE, ID_A, ID_B, REFUSED, RETRO, Base, at, epoch_of, result


class Journal(Base):
    def setUp(self):
        super().setUp()
        self.declare()
        self.transcript([])

    def declare(self, project="vega"):
        self.write(os.path.join(self.pm, project, "declares-solo"), "")

    def entries(self, project="vega"):
        try:
            with open(os.path.join(self.pm, project, ".journal", "solo.jsonl"), encoding="utf-8") as f:
                return [json.loads(l) for l in f]
        except FileNotFoundError:
            return []

    def note(self, state, *args, text="symptom: x"):
        return subprocess.run([os.path.join(HERE, "note.sh"), state, "incident", *args], capture_output=True, text=True,
                              env=self.env, input=text)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def symptoms(self):
        return [e["symptom"] for e in self.entries()]

    def close(self, state, *args, sid=ID_A, started=None, **env):
        self.write(os.path.join(self.solo, f"{sid}.active"),
                   f"SHIFT_ID={sid}\nSTATE_FILE={state}\nMAX_HOURS=4\nSTARTED={started or int(time.time())}\n")
        if not started:
            self.event("armed", int(time.time()), state, sid)
        return subprocess.run([os.path.join(HERE, "shift-close.sh"), *(args or (sid,))], capture_output=True, text=True,
                              env=dict(self.env, **env))

    def row(self):
        with open(os.path.join(self.solo, "runs.jsonl"), encoding="utf-8") as f:
            return json.loads(f.readlines()[-1])


TWO = ['10:30 incident 0000aaaa vega-1 hang 20 min {"symptom": "the build hung at 0 % CPU", "assumed": "the code loops", "cause": "a full disk"}',
       '11:30 incident 0000bbbb vega-2 false-pass 5 min {"symptom": "the screen was blank"}']
MARK = f"[{DAY}-{ID_A[:8]}:%s]"
STOPPED = "shift: the guard armed at %s was armed again with no close in between: the session stopped, or shift-open.sh was run again"
SWEPT = "shift: the guard armed at %s was taken off by the --stale sweep with no close before: the session stopped, or the shift ran past its hours"


class Notes(Journal):
    def read_back(self, state):
        found, bad, _ = incidents.collect(state)
        self.assertEqual(bad, [])
        return [tuple(e[k] for k in ("symptom", "false_conclusion", "cause", "cost_min")) for e in found]

    def test_any_text_survives(self):
        nasty = ("it didn't start | 'a' \"b\"", "- `touch RAN` $HOME $(touch RAN) \\n", "--flag {\"x\": 1} | -")
        st = self.state(CLOSED)
        before = len(self.read(st).splitlines())
        # as the prompts show it, through the shell a session has
        for shell in ("zsh", "bash"):
            self.write(st, self.read(st).split("## Log\n")[0] + "## Log\n")
            r = subprocess.run([shell, "-c", f"'{HERE}/note.sh' '{st}' incident vega-1 hang 20 <<'EOF'\n"
                                f"symptom: {nasty[0]}\nassumed: {nasty[1]}\ncause: {nasty[2]}\nEOF\n"],
                               capture_output=True, text=True, env=self.env, cwd=self.home)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(os.path.exists(os.path.join(self.home, "RAN")))
            [(symptom, *rest)] = self.read_back(st)
            self.assertEqual((symptom.split(" vega-1: ", 1)[1], *rest), (*nasty, 20))
            self.run_("incidents.py", st, "--write")
            e = self.entries()[-1]
            self.assertRegex(e["symptom"][len(symptom):], rf"^ \[{DAY}-{ID_A[:8]}:[0-9a-f]{{8}}\]$")
            self.assertEqual((e["symptom"][:len(symptom)], e["false"], e["cause"]), (symptom, nasty[1], nasty[2]))
            self.assertEqual(len(self.read(st).splitlines()), before + 1)

    def test_every_form_a_line_may_have(self):
        for text in ("symptom: x y\nassumed: a: b\ncause: c\n", "  - Symptom:x y\n\n * ASSUMED : a: b\n\t-cause:   c", "cause:c\r\nsymptom:\x0bx\x00y\u2028\r\n-assumed:a: b"):
            with self.subTest(text):
                st = self.state(CLOSED)
                n = len(self.read(st).split("\n"))
                self.assertEqual(self.note(st, "vega-1", "hang", "5", text=text).returncode, 0)
                self.assertEqual(len(self.read(st).split("\n")), n + 1)
                [(symptom, *rest)] = self.read_back(st)
                self.assertEqual((symptom.split(" vega-1: ")[1], *rest), ("x y", "a: b", "c", 5))
        st = self.state(CLOSED)
        self.note(st, "vega-1", "hang", "5", text="symptom: x\nassumed: -\ncause:")
        self.assertEqual(self.read_back(st)[0][1:], ("", "", 5))

    def test_a_note_that_does_not_fit_is_refused(self):
        st = self.state(CLOSED)
        before = self.read(st)
        good = ("vega-1", "hang", "5")
        for why, args, text in (("unknown kind", ("vega-1", "slow", "5"), "symptom: x"), ("whole number", ("vega-1", "hang", "ten"), "symptom: x"),
                                *(("from 0 to 100000", ("vega-1", "hang", n), "symptom: x") for n in ("100001", "9" * 20, "9" * 5000, "-1", "1.5", "")),
                                ("do not note it", ("vega-1", "guard-block", "5"), "symptom: x"), ("not a task id", ("vega 1", "hang", "5"), "symptom: x"),
                                ("never as an argument", good + ("the build hung",), "symptom: x"), ("never as an argument", good[:2], "symptom: x"),
                                ("the symptom is missing", good, ""), ("the symptom is missing", good, "symptom:  \ncause: y"),
                                ("the symptom is missing", good, "cause: y"), ("the symptom is missing", good, "symptom: -"),
                                ("line: false conclusion: y", good, "symptom: x\nfalse conclusion: y"),
                                ("line: it went on", good, "symptom: x\n  it went on\ncause: y"), ("line: the build hung", good, "the build hung"),
                                ("line: EOF;", good, "symptom: x\nEOF; ls"),
                                ("stands there twice", good, "symptom: x\n - SYMPTOM:y"), ("did not see the end", good, "symptom: x\n   EOF\ntouch RAN\n"),
                                ("did not see the end", good, "symptom: x\nEOF  \n")):
            with self.subTest(why, args=args, text=text):
                r = self.note(st, *args, text=text)
                self.assertEqual(r.returncode, 1)
                self.assertIn(why, r.stderr)
                self.assertIn("<<'EOF'\nsymptom: ", r.stderr)
        r = subprocess.run([os.path.join(HERE, "note.sh"), st, "incident vega-1 hang 5 x"], capture_output=True, env=self.env)
        self.assertEqual(r.returncode, 1)               # one quoted argument
        for shell in ("zsh", "bash"):
            for end in ("EOF ", "  EOF"):               # the shell takes what follows into the text
                r = subprocess.run([shell, "-c", f"'{HERE}/note.sh' '{st}' incident vega-1 hang 20 <<'EOF'\nsymptom: x\n{end}\ntouch RAN\n"],
                                   capture_output=True, text=True, env=self.env, cwd=self.home)
                self.assertEqual(r.returncode, 1)
                self.assertIn("what followed it did not run", r.stderr)
        self.assertEqual(self.read(st), before)

    def test_every_prompt_shows_the_form_that_works(self):
        skill, shown = os.path.join(HERE, ".."), []
        for folder in ("prompts", "agents", "templates", "."):
            for name in sorted(os.listdir(os.path.join(skill, folder))):
                if name.endswith(".md"):
                    text = self.read(os.path.join(skill, folder, name))
                    calls = re.findall(r"(?ms)^```\n(scripts/note\.sh <state> incident.*?\nEOF\n)```$", text)
                    self.assertEqual(len(re.findall(r"incident\b[^\n]*<<'EOF'", text)), len(calls), f"{name}: an incident call that is not a block at the left margin")
                    shown += [(name, c) for c in calls]
        self.assertEqual([name for name, _ in shown], ["acceptance.md", "loop.md", "report.md", "task.md"])
        usage = self.read(os.path.join(HERE, "note.sh")).split("set -euo")[0]
        shown.append(("usage", re.search(r"(?ms)^note\.sh <state-file> incident.*?^EOF\n", re.sub(r"(?m)^# ", "", usage)).group(0)
                      .replace("note.sh <state-file>", "scripts/note.sh <state>").replace("<task-id>", "<id>")))
        for name, call in shown:
            with self.subTest(name):
                said = usage if name == "usage" else self.read(os.path.join(skill, "prompts", name))
                said = " ".join(said.replace("\n# ", " ").split())
                self.assertIn("no interpreter in front", said)
                self.assertIn("nothing indented", said)
                self.assertRegex(said, r"(?i)only in that form does the guard take the text as data")
                quoting = call.replace("\nEOF", " `git push` was refused; git push\nEOF")
                self.assertEqual(guard.check_bash(quoting, {"PUSH": "0", "PR": "0"}), None)
                st = self.state(CLOSED)
                call = call.replace("scripts/", HERE + "/").replace("<state>", st).replace("<id>", "vega-1").replace("<kind>", "hang").replace("<minutes lost>", "5", 1)
                r = subprocess.run(["zsh", "-c", call], capture_output=True, text=True, env=self.env)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(len(self.read_back(st)), 1)


class Write(Journal):
    def test_two_tasks_written_once(self):
        st = self.state(CLOSED, log=TWO)
        dry = self.run_("incidents.py", st)
        self.assertIn("2 found, 0 malformed, 0 already in the journal, 2 to write", dry.stdout)
        self.assertEqual(self.entries(), [])
        r = self.run_("incidents.py", st, "--write")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.entries(), [
            {"symptom": f"{DAY} 10:30 vega-1: the build hung at 0 % CPU {MARK % '0000aaaa'}", "tag": "hang", "session": ID_A,
             "false": "the code loops", "cause": "a full disk", "cost": "20"},
            {"symptom": f"{DAY} 11:30 vega-2: the screen was blank {MARK % '0000bbbb'}", "tag": "false-pass", "session": ID_A, "cost": "5"}])
        again = self.run_("incidents.py", st, "--write")
        self.assertIn("2 already in the journal, 0 written", again.stdout)
        self.assertEqual(len(self.entries()), 2)

    def test_a_failed_entry_is_retried(self):
        st = self.state(CLOSED, log=TWO)
        r = self.run_("incidents.py", st, "--write", FAKE_PM="refuses-hang")
        self.assertEqual(r.returncode, 1)
        self.assertIn("NOT journaled: " + DAY + " 10:30 vega-1", r.stdout)
        self.assertIn("1 written", r.stdout)
        self.run_("incidents.py", st, "--write")
        self.assertEqual(sorted(e["tag"] for e in self.entries()), ["false-pass", "hang"])

    def test_malformed_is_reported_with_its_line(self):
        st = self.state(CLOSED, log=TWO[:1] + ["10:40 incident: the sim died", '10:41 incident 0000cccc vega-1 oops 3 min {"symptom": "x"}',
                                               "10:42 an incident mentioned in passing",
                                               '10:43 incident vega-1 hang 3 min {"symptom": "typed by hand, no id"}'])
        r = self.run_("incidents.py", st, "--write")
        with open(st, encoding="utf-8") as f:
            n = next(i for i, l in enumerate(f, 1) if "the sim died" in l)
        self.assertIn(f"{st}:{n}: malformed incident", r.stdout)
        self.assertIn(f"{st}:{n + 1}: malformed incident (unknown kind 'oops')", r.stdout)
        self.assertIn("4 found, 3 malformed", r.stdout)
        self.assertEqual((r.returncode, len(self.entries())), (1, 1))

    def test_minutes_no_journal_can_hold_are_malformed(self):
        st = self.state(CLOSED, log=TWO[:1] + ['10:41 incident 0000cccc vega-1 hang 99999999999999999999 min {"symptom": "x"}'])
        r = self.run_("incidents.py", st, "--write")
        self.assertIn("malformed incident (minutes not from 0 to 100000)", r.stdout)
        self.assertEqual(len(self.entries()), 1)
        st = self.state(CLOSED)
        for n in ("0", "100000", "007"):
            self.assertEqual(self.note(st, "vega-1", "hang", n).returncode, 0)

    def test_written_is_read_off_the_journal(self):
        st = self.state(CLOSED, log=TWO)
        file = self.transcript([result("11:00", REFUSED)])
        again = self.state(CLOSED, name=f"{ID_A}-2", log=TWO[:1])       # the same session, the same day
        self.run_("incidents.py", st, "--write")
        self.assertEqual(incidents.numbers(st), {"incidents_found": 3, "incidents_written": 3})
        self.assertEqual(incidents.numbers(again)["incidents_written"], 0)
        self.run_("incidents.py", again, "--write")
        os.remove(file)
        self.assertEqual(incidents.numbers(st), {"incidents_found": None, "incidents_written": 3})
        self.assertEqual(incidents.numbers(again), {"incidents_found": None, "incidents_written": 2})
        self.run_("runlog.py", st, ID_A)
        self.assertEqual((self.row()["incidents_found"], self.row()["incidents_written"]), (None, 3))

    def test_no_journal_declared(self):
        st = self.state(CLOSED, log=TWO, project="lyra")
        r = self.run_("incidents.py", st, "--write")
        self.assertEqual(r.returncode, 0)
        self.assertIn("project lyra declares no `solo` journal: 2 incident(s) found, nothing written", r.stdout)
        self.assertEqual(self.entries("lyra"), [])


class GuardBlocks(Journal):
    def test_a_block_names_the_class_not_the_command(self):
        secret = REFUSED.replace("`git push`", "`TOKEN=abc git push https://x.example/private`")
        st = self.state(CLOSED, log=["10:00 task-start vega-1 epoch=1", "10:20 task-end vega-1 done ok"])
        self.transcript([result("10:10:07", secret, call="toolu_a"), result("10:10:07", secret, call="toolu_b")])     # two in one second
        worker = self.transcript([result("11:00", secret, call="toolu_c"), result("10:10:07", secret, call="toolu_a")], agent="aw-vega-2-x")
        self.write(worker[:-len(".jsonl")] + ".meta.json", json.dumps({"name": "w-vega-2"}))
        self.event("armed", "10:00", st)
        self.event("off", "12:00", st)
        for zone in ({}, {"TZ": "Asia/Tokyo"}, {"TZ": "America/New_York"}):
            self.run_("incidents.py", st, "--write", **zone)
        rule = "the guard refused `git push`: git push is off for this shift"
        self.assertEqual([e["symptom"] for e in self.entries()], [
            f"{DAY} 10:10 shift: {rule} {MARK % 'toolu_a'}", f"{DAY} 10:10 shift: {rule} {MARK % 'toolu_b'}",
            f"{DAY} 11:00 vega-2: {rule} {MARK % 'toolu_c'}"])
        self.assertEqual({e["tag"] for e in self.entries()}, {"guard-block"})

    def test_command_classes(self):
        for reason, want in (("gh pr merge is the user's call, never the shift's: `gh -R o/r pr merge 1`", "gh pr merge"),
                             ("mcp__x__send_message: first verb in the name is a write verb ('send')", "mcp__x__send_message"),
                             ("pm_add_task is off during a shift - a finding goes to record.md", "pm_add_task"),
                             ("git clean discards work: `git -C /x clean -fd`. Do not reach the same effect another way", "git clean")):
            self.assertEqual(incidents.refused(reason)[0], want)

    def test_the_class_holds_no_argument(self):
        flags = {"PUSH": "0", "PR": "0"}
        for command, want in (("gh api repos/acme/private-app/pulls -f a=b", "gh api"), ("glab mr note 7 -m hello", "glab mr note"),
                              ("gh -R acme/app pr create --title x", "gh pr create"), ("git push acme feature/private", "git push"),
                              ("env TOKEN=abc DIR=/x nice -n 5 git -C /private/app push acme main", "git push"),
                              ("TOKEN=abc gh api -X POST /repos/acme/app", "gh api"), ("bash -c 'cd /x && git push acme main'", "git push"),
                              ("pm done vega-1", "pm done")):
            with self.subTest(command):
                self.assertEqual(incidents.refused(guard.check_bash(command, flags))[0], want)
        self.assertEqual(incidents.refused("any rule: `bash -c 'git push acme main'`")[0], "bash")

    def test_prose_is_not_evidence(self):
        st = self.state(CLOSED, queue=("vega-1", "vega-2"), log=[
            f"10:00 task-start vega-1 epoch={epoch_of('10:00')}", "12:05 task-end vega-1 parked WORKER-LOST over the budget",
            f"11:01 resume: {ID_A} picked up the shift", "12:05 task-start vega-3 epoch=1", "12:06 task-end vega-3 parked shift-close --force"])
        self.write(st, self.read(st).replace("## Progress\n", "## Progress\nvega-2 · untouched: max-hours\n")
                   .replace("## Log", "## Decisions\n- recovery: vega-1 nudged once, resumed\n\n## Log"))
        self.assertEqual(incidents.collect(st), ([], [], True))


class Close(Journal):
    def test_close_journals_then_records(self):
        now = time.strftime("%Y-%m-%d %H:%M")
        st = self.state(f"open {now}", log=TWO)
        r = self.close(st)
        self.assertIn("2 found, 0 malformed, 0 already in the journal, 2 written", r.stdout, r.stderr)
        self.assertEqual((self.row()["incidents_found"], self.row()["incidents_written"]), (2, 2))
        self.assertIn("incidents 2 journaled 2", self.run_("runlog.py", "--show").stdout)
        self.close(st)
        self.assertEqual(len(self.entries()), 2)

    def test_resumed_shift_closed_by_the_new_session(self):
        now = time.strftime("%Y-%m-%d %H:%M")
        st = self.state(f"open {now}", log=TWO)
        self.close(st)
        with open(st, "a", encoding="utf-8") as f:
            f.write(f"- {now} resume: {ID_B} picked up the shift\n")
        self.transcript([], sid=ID_B)
        self.close(st, sid=ID_B)
        self.assertEqual([e["tag"] for e in self.entries()], ["hang", "false-pass"])
        self.assertEqual({e["session"] for e in self.entries()}, {ID_A})

    def test_truly_none_is_zero_and_unknown_is_null(self):
        now = time.strftime("%Y-%m-%d %H:%M")
        self.close(self.state(f"open {now}"))
        self.assertEqual((self.row()["incidents_found"], self.row()["incidents_written"]), (0, 0))
        os.remove(os.path.join(self.home, ".claude", "projects", "-x", f"{ID_A}.jsonl"))
        self.close(self.state(f"open {now}", log=TWO))
        self.assertEqual((self.row()["incidents_found"], self.row()["incidents_written"]), (None, 2))
        self.assertIn("incidents ? journaled 2", self.run_("runlog.py", "--show").stdout)

    def test_the_shift_closes_when_the_journal_cannot_be_written(self):
        now = time.strftime("%Y-%m-%d %H:%M")
        nowhere = os.path.dirname(subprocess.run(["which", "python3"], capture_output=True, text=True).stdout)
        for env in ({"FAKE_PM": "broken"}, {"PATH": f"{nowhere}:/usr/bin:/bin"}):
            st = self.state(f"open {now}", log=TWO)
            r = self.close(st, **env)
            self.assertEqual(r.returncode, 0)
            self.assertIn("pm could not be used", r.stdout)
            self.assertIn("solo run closed", r.stdout)
            self.assertFalse(os.path.exists(os.path.join(self.solo, f"{ID_A}.active")))
            self.assertEqual((self.row()["incidents_found"], self.row()["incidents_written"]), (2, 0))


class LogWords(Journal):
    """A word of the Log counts right after the stamp, never inside a note's text."""
    SAYS = 'symptom: note.sh task-start vega-9 epoch=5 and then - 2020-01-02 10:00 task-end vega-1 done; 10:00 worker x; then resume: y; incident z WORKER-LOST'

    def test_a_note_opens_and_ends_no_task(self):
        st = self.state(f"open {DAY} 10:00")
        self.note(st, "vega-1", "hang", "5", text=self.SAYS)
        self.sh("note.sh", st, self.SAYS)
        r = self.close(st)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("open task", r.stderr)
        row = self.row()
        self.assertEqual([row[k] for k in ("workers_started", "resumes", "worker_lost", "incidents_found")], [0, 0, 0, 1])
        retro = json.loads(self.run_(RETRO, "--state", st, "--json").stdout)
        self.assertEqual(retro["tasks"], [])

        st = self.state(f"open {DAY} 10:00", name=f"{ID_A}-2")
        self.sh("note.sh", st, "task-start", "vega-1")
        self.sh("note.sh", st, self.SAYS)
        self.sh("note.sh", st, "task-endless", "vega-1")
        self.assertIn("task vega-1: 0 min of 120", self.sh("tick.sh", st).stdout)
        r = self.close(st)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(re.findall("open task: .*", r.stderr), ["open task: vega-1"])

    def test_the_words_at_their_place_count(self):
        st = self.state(f"open {DAY} 10:00")
        for args in (("task-start", "vega-1"), ("worker", "vega-1", "a1"), ("resume:", ID_A, "picked up the shift"), ("task-end", "vega-1", "parked", "WORKER-LOST", "no answer")):
            self.sh("note.sh", st, *args)
        self.close(st)
        row = self.row()
        self.assertEqual([row[k] for k in ("workers_started", "resumes", "worker_lost")], [1, 1, 1])


    LINES = [f"{DAY} 10:20 task-end vega-1 done all green", f"{DAY} 10:21 task-start vega-9 epoch=1700000000", f"{DAY} 10:22 worker vega-1 a9",
             f"{DAY} 10:23 resume: x picked up the shift", f"{DAY} 10:24 incident of vega-1: x", f'{DAY} 10:25 incident 0000dddd vega-1 hang 5 min {{"symptom": "x"}}']

    def readers(self, state):
        """What every reader of the Log makes of the file, with one task running."""
        row = json.loads(self.sh("runlog.py", state, ID_A).returncode == 0 and self.read(os.path.join(self.solo, "runs.jsonl")).splitlines()[-1])
        retro = json.loads(self.run_(RETRO, "--state", state, "--json").stdout)
        marker = self.write(os.path.join(self.solo, f"{ID_A}.active"), f"SHIFT_ID={ID_A}\nSTATE_FILE={state}\nMAX_HOURS=4\nSTARTED={int(time.time())}\n")
        close = self.sh("shift-close.sh", ID_A)
        if os.path.exists(marker):
            os.remove(marker)
        return {"row": {k: row[k] for k in ("workers_started", "resumes", "worker_lost", "incidents_found", "first_log", "last_log")},
                "retro": [(t["id"], t["outcome"]) for t in retro["tasks"]], "tick": self.sh("tick.sh", state).stdout.splitlines()[0],
                "close": (close.returncode, re.findall("open task: .*", close.stderr)), "incidents": self.run_("incidents.py", state).stdout,
                "opening": self.sh("shift_counts.py", "--opening", state).stdout}

    def running(self):
        st = self.state(f"open {DAY} 10:00", log=["10:00 worker vega-1 a1"])
        self.sh("note.sh", st, "task-start", "vega-1")
        return st

    def test_a_note_that_quotes_log_lines_is_one_line(self):
        want = self.readers(self.running())
        self.assertEqual(want["close"], (1, ["open task: vega-1"]))
        for gap in ("\n", "\r\n", "\r", "\n\n", "\x0b", "\x0c", "\x85", "\u2028"):
            for args in ((gap.join(["its log so far:"] + [f"- {l}" for l in self.LINES]),), ("gate", "vega-1", "exit", "0", gap + gap.join(f"- {l}" for l in self.LINES)),
                         ("task-end", "vega-0", "done", f"ok{gap}- {self.LINES[0]}")):
                with self.subTest(gap=gap, first=args[0][:10]):
                    st = self.running()
                    before = self.read(st).count("\n")
                    r = self.sh("note.sh", st, *args)
                    self.assertEqual((r.returncode, self.read(st).count("\n")), (0, before + 1))
                    self.sh("state.py", st, "append", "Decisions" if "## Decisions" in self.read(st) else "Progress", "x")     # rewrites the whole file
                    self.assertEqual(self.read(st).count("\n"), before + 2)
                    got = self.readers(st)
                    got["row"]["last_log"] = want["row"]["last_log"] = ""
                    self.assertEqual(got, want)

    def test_a_stamped_line_of_another_section_is_no_log_line(self):
        if time.time() % 60 > 45:           # what is compared holds stamps of the real clock: all in one minute
            time.sleep(60 - time.time() % 60)
        want = self.readers(self.running())
        for section in ("Progress", "Decisions"):
            for write in ("state.py", "by hand"):
                with self.subTest(section, write=write):
                    st = self.running()
                    self.write(st, self.read(st).replace("## Compactions", "## Decisions\n\n## Compactions") + "\n## Report\n" + "".join(f"- {l}\n" for l in self.LINES))
                    if write == "by hand":
                        self.write(st, self.read(st).replace(f"## {section}\n", f"## {section}\n" + "".join(f"- {l}\n" for l in self.LINES)))
                    for line in self.LINES if write == "state.py" else ():
                        self.assertEqual(self.sh("state.py", st, "append", section, line).returncode, 0)
                    self.assertEqual(self.readers(st), want)

    def test_a_note_lands_in_the_log_wherever_it_stands(self):
        for tail in ("\n## Gate\nexit 0\n\n## After\n- x\n", "## Gate\n"):
            with self.subTest(tail):
                st = self.running()
                text = self.read(st)
                self.write(st, text + tail)
                r = self.sh("note.sh", st, "task-end", "vega-1", "done", "ok")
                self.assertRegex(r.stdout, r"^- \S+ \S+ task-end vega-1 done ok\n$")
                self.assertTrue(self.read(st).startswith(text.rstrip("\n")) and self.read(st).endswith(tail.lstrip("\n")))
                self.assertEqual(self.readers(st)["close"], (0, []))
        st = self.state(f"open {DAY} 10:00", log=[])
        self.write(st, self.read(st).split("## Log")[0])
        self.sh("note.sh", st, "task-start", "vega-1")
        self.sh("note.sh", st, "worker", "vega-1", "a1")
        self.assertEqual((self.read(st).count("## Log\n"), self.readers(st)["close"]), (1, (1, ["open task: vega-1"])))

    def test_task_start_keeps_the_form_the_clock_reads(self):
        st = self.state(f"open {DAY} 10:00", log=[])
        self.sh("note.sh", st, "task-start", "vega-1", "the title", "of it")
        self.assertRegex(self.read(st), r"task-start vega-1 epoch=\d+\n")
        self.assertIn("task vega-1: 0 min", self.sh("tick.sh", st).stdout)

    def test_a_close_that_cannot_read_the_log_closes_nothing(self):
        st = self.running()
        marker = self.write(os.path.join(self.solo, f"{ID_A}.active"), f"SHIFT_ID={ID_A}\nSTATE_FILE={st}\nMAX_HOURS=4\nSTARTED={int(time.time())}\n")
        os.chmod(st, 0)
        r = self.sh("shift-close.sh", ID_A)
        os.chmod(st, 0o600)
        self.assertEqual((r.returncode, os.path.exists(marker)), (1, True))
        self.assertIn("cannot be read", r.stderr)

    def test_state_py_writes_one_line(self):
        st = self.running()
        want = self.readers(st)
        before = self.read(st).count("\n")
        for args in (("append", "Progress", "a\n## Log\n- " + "\n- ".join(self.LINES)), ("append", "Compactions", "a\r\n\tb")):
            self.assertEqual(self.sh("state.py", st, *args).returncode, 0)
        self.assertEqual(self.read(st).count("\n"), before + 2)
        self.sh("state.py", st, "set-queue", "vega-1", "vega-1 · a\n## Log\n- " + self.LINES[0])
        self.sh("state.py", st, "set-header", "mode", "auto\n## Log\n- " + self.LINES[0])
        self.assertEqual(self.read(st).count("\n"), before + 2)
        self.assertEqual(self.readers(st), want)

    def test_the_first_word_is_compared_whole(self):
        want = self.readers(self.running())
        want["row"]["last_log"] = ""
        for text in ("incident-free so far", "incidents: none", "worker-less since 10:00", "resume:d by hand", "task-ended vega-1 done", "task-end: vega-1 done",
                     "task-starts vega-9 epoch=1", "  task-end vega-1 done"):
            with self.subTest(text):
                st = self.running()
                if text[0] == " ":
                    self.write(st, self.read(st) + f"- {DAY} 10:30 {text}\n")
                else:
                    self.sh("note.sh", st, text)
                got = self.readers(st)
                got["row"]["last_log"] = ""
                self.assertEqual(got, want)
        for typed in ("incident vega-1 hang", "incident: the sim died", "Incident: the sim died"):      # somebody meant one
            st = self.running()
            self.write(st, self.read(st) + f"- {DAY} 10:30 {typed}\n")
            self.assertIn("1 found, 1 malformed", self.readers(st)["incidents"])

    def test_the_log_as_the_shell_scripts_get_it(self):
        st = self.state(CLOSED, log=["10:00 task-start vega-1 epoch=5", "10:01 x", "10:02 worker  two  spaces"])
        self.write(st, self.read(st) + "- not stamped\n- 2020-01-02 10:03\n\n## After\n- 2020-01-02 10:04 y\n")
        self.assertEqual(self.sh("state.py", st, "log").stdout,
                         f"{DAY} 10:00\ttask-start\tvega-1 epoch=5\n{DAY} 10:01\tx\t\n{DAY} 10:02\tworker\t two  spaces\n")
        self.write(st, "no sections\n")
        r = self.sh("state.py", st, "log")
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class Budget(Journal):
    def test_the_clock_of_an_ended_task_is_off(self):
        st = self.state(f"open {DAY} 10:00", log=["10:00 task-start vega-1 epoch=1", "10:01 task-start vega-2 epoch=1", "11:00 task-end vega-2 done ok"])
        r = self.sh("tick.sh", st)
        self.assertEqual((r.returncode, r.stdout.splitlines()[0]), (0, f"no task is running in {st} (starting one: note.sh <state> task-start <id>)"))
        with open(st, "a", encoding="utf-8") as f:
            f.write(f"- {DAY} 11:05 task-start vega-2 epoch=1\n")                 # picked up again
        r = self.sh("tick.sh", st)
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stdout, r"^TASK vega-2: \d+ min - OVER BUDGET")

    def test_the_tick_names_the_note(self):
        st = self.state(f"open {DAY} 10:00", log=["10:00 task-start vega-1 epoch=1"])
        r = self.sh("tick.sh", st)
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stdout, rf"OVER BUDGET.*\nnote what ate the time: note\.sh {re.escape(st)} incident vega-1 budget <minutes lost>")
        self.sh("note.sh", st, "task-start", "vega-2")
        self.assertNotIn("incident", self.sh("tick.sh", st).stdout)

    def test_a_task_with_minutes_of_its_own(self):
        st = self.state(f"open {DAY} 10:00", log=[f"10:00 task-start vega-1 epoch={int(time.time()) - 130}"])
        self.assertEqual(self.sh("tick.sh", st).returncode, 0)
        r = self.sh("tick.sh", st, "1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("TASK vega-1: 2 min - OVER BUDGET (1)", r.stdout)
        text = " ".join(self.read(os.path.join(HERE, "..", "prompts", "task.md")).split())
        self.assertIn("`budget: <minutes>` at the start of a line in this task's Spec, the smaller of the two", text)
        self.assertIn("to every `tick.sh` as its second argument", text)

    def test_one_overrun_one_note(self):
        st = self.state(f"open {DAY} 10:00", log=["10:00 task-start vega-1 epoch=1", '10:05 incident x vega-1 budget 5 min {"symptom": "typed by hand, malformed"}'])
        self.assertIn(" budget 20 min ", self.note(st, "vega-1", "budget", "20").stdout)
        before = self.read(st)
        r = self.note(st, "vega-1", "budget", "3", text="symptom: said again at the recording step")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "already noted\n", ""))
        self.assertEqual(self.read(st), before)
        self.assertEqual(self.note(st, "vega-1", "budget", "many").returncode, 1)              # a wrong call is still told
        for task, kind in (("vega-1", "hang"), ("vega-1", "hang"), ("vega-10", "budget"), ("vega-2", "budget")):
            self.assertIn(f" {task} {kind} ", self.note(st, task, kind, "1").stdout)
        self.assertFalse(os.path.exists(st + ".lock"))

    def test_a_parked_task_meets_no_second_clock(self):
        text = self.read(os.path.join(HERE, "..", "prompts", "task.md"))
        step = " ".join(text[text.index("\n## 8. Record"):text.index("- **Brief** (overwrite)")].split())
        self.assertIn("only for a task not already parked for its budget (that one has its note and stays parked)", step)
        self.assertIn("keep the outcome it came with", step)

    def test_the_budget_step_says_to_note(self):
        for name, step in (("task.md", r"exit 1 = over budget: note it, kind `budget`, form below"), ("session.md", r"Over budget: note it \(kind `budget`, form: `prompts/task.md` step 1\)")):
            self.assertRegex(" ".join(self.read(os.path.join(HERE, "..", "prompts", name)).split()), step)


class Lock(Journal):
    def test_a_folder_nobody_can_write_hangs_nothing(self):
        armed = int(time.time()) - 7 * 3600
        st = self.state("open 2020-01-01 10:00", log=["10:00 task-start vega-1 epoch=1"])
        self.event("armed", armed, st)
        marker = self.write(os.path.join(self.solo, f"{ID_A}.active"), f"SHIFT_ID={ID_A}\nSTATE_FILE={st}\nMAX_HOURS=4\nSTARTED={armed}\n")
        folder = os.path.dirname(st)
        os.chmod(folder, 0o555)
        restore = mock.patch.object(self.tmp, "cleanup", lambda clean=self.tmp.cleanup: (os.chmod(folder, 0o755), clean()))
        restore.start()
        self.addCleanup(restore.stop)
        r = subprocess.run([os.path.join(HERE, "note.sh"), st, "x"], capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("nothing noted - no lock on", r.stderr)
        r = subprocess.run([os.path.join(HERE, "shift-close.sh"), "--stale"], capture_output=True, text=True, env=self.env, timeout=90)
        self.assertEqual(r.returncode, 0)
        self.assertIn("no task-end written for open task: vega-1", r.stderr)
        self.assertNotIn("task-end written for open task", r.stdout)
        self.assertIn("was not noted", r.stderr)
        self.assertFalse(os.path.exists(marker))
        self.assertEqual(self.sh("shift-open.sh", "--project", "vega", "--shift", ID_B, "--state", st).returncode, 0)

    def test_a_dead_writers_lock_is_taken_over(self):
        st = self.state(CLOSED)
        os.mkdir(st + ".lock")
        self.assertEqual(self.note(st, "vega-1", "hang", "5").returncode, 0)
        self.assertFalse(os.path.exists(st + ".lock"))


class DeadSession(Journal):
    """An arming no close ended is one incident, whoever notes it and however often."""
    def setUp(self):
        super().setUp()
        self.transcript([], sid=ID_B)

    def died(self, hours_ago, log=()):
        armed = int(time.time()) - int(hours_ago * 3600)
        st = self.state("open 2020-01-01 10:00", log=log)
        self.write(os.path.join(self.solo, "events.jsonl"), "")
        self.write(os.path.join(self.pm, "vega", ".journal", "solo.jsonl"), "")
        self.event("armed", armed, st)
        return st, self.stop(armed)

    def stop(self, armed, said=STOPPED):
        return said % time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(armed)) + " " + MARK % f"{armed:08x}"

    def stops(self):
        return [s[len(DAY) + 7:] for s in self.symptoms()]

    def resume(self, st, sid, **env):
        r = subprocess.run([os.path.join(HERE, "shift-open.sh"), "--project", "vega", "--shift", sid, "--state", st],
                           capture_output=True, text=True, env=dict(self.env, **env))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.sh("note.sh", st, f"resume: {sid} picked up the shift")

    def test_one_death(self):
        for hours_ago, swept in ((7, True), (7, False), (1, False)):
            for log in ((), ["10:00 task-start vega-1 epoch=1"]):
                for sid in (ID_A, ID_B):
                    with self.subTest(hours_ago=hours_ago, swept=swept, log=log, sid=sid):
                        st, stop = self.died(hours_ago, log)
                        if swept:
                            stop = self.stop(int(stop[-9:-1], 16), SWEPT)
                        if swept:
                            self.close(st, "--stale", started=1)
                            self.assertEqual(self.stops(), [stop])
                            self.assertEqual((self.row()["incidents_found"], self.row()["incidents_written"]), (1, 1))
                        self.resume(st, sid, TZ="Asia/Tokyo")
                        self.sh("note.sh", st, "task-start", "vega-1")            # the clock of the task starts again
                        self.sh("note.sh", st, "task-end", "vega-1", "done", "ok")
                        self.sh("shift-close.sh", sid)
                        self.run_("incidents.py", st, "--write")
                        self.assertEqual(len(self.stops()), 1)
                        self.assertTrue(self.stops()[0].endswith(stop[-30:]))
                        self.assertEqual(self.read(st).count("the session stopped, or"), 1)
                        self.assertEqual((self.row()["incidents_found"], self.row()["incidents_written"]), (1, 1))

    def test_two_deaths_inside_one_task(self):
        st, first = self.died(9, log=["10:00 task-start vega-1 epoch=1"])
        second = int(time.time()) - 2 * 3600
        self.event("armed", second, st, ID_B)
        self.resume(st, ID_A)                                   # both found at once: two lines
        self.sh("note.sh", st, "task-end", "vega-1", "done", "ok")
        self.sh("shift-close.sh", ID_A)
        self.assertEqual(self.stops(), [first, self.stop(second)])
        self.assertTrue(all(l.startswith("- 20") for l in self.read(st).split("## Log\n")[1].splitlines() if "the session stopped" in l))

    def test_two_resumes_racing_write_one_entry(self):
        st, stop = self.died(3)
        self.event("armed", int(time.time()) - 60, st, ID_B)
        line = subprocess.run([os.path.join(HERE, "incidents.py"), "--dead-sessions", st], capture_output=True, text=True, env=self.env).stdout.strip()
        with open(st, "a", encoding="utf-8") as f:
            f.write(f"- {DAY} 10:00 {line}\n- {DAY} 10:01 {line}\n")
        self.event("off", int(time.time()), st, ID_B)
        self.run_("incidents.py", st, "--write")
        self.assertEqual(self.stops(), [stop])
        self.assertEqual(incidents.numbers(st), {"incidents_found": 1, "incidents_written": 1})

    def test_counts_that_are_unknown_hide_no_death(self):
        st, stop = self.died(3)
        self.write(os.path.join(self.solo, "events.jsonl"), "")
        armed = int(time.time()) - 3600
        self.event("armed", armed, st, open="late")
        self.resume(st, ID_B)
        self.sh("shift-close.sh", ID_B)
        self.assertEqual(self.stops(), [self.stop(armed)])
        self.assertEqual((self.row()["shift_window"], self.row()["incidents_found"], self.row()["incidents_written"]), (None, None, 1))

    def test_a_closed_stretch_is_no_death(self):
        for how, hours in (("close", 1), ("force", 1), ("close", 9)):
            st, _ = self.died(hours)
            self.event("off", int(time.time()) - 5, st, how=how)
            r = self.sh("note.sh", st, "dead-sessions")
            self.assertEqual((r.returncode, r.stdout), (0, ""))


class Trace(Journal):
    def trace(self):
        r = self.run_(RETRO, ID_A)
        self.assertEqual(r.returncode, 0, r.stderr)
        return re.search(r"journal writes .*", r.stdout).group(0)

    def test_the_journal_block_knows_the_shift_by_its_mark(self):
        first = self.state(CLOSED, log=TWO[:1])
        again = self.state(CLOSED, name=f"{ID_A}-2", log=TWO[1:])
        for st in (first, again):
            self.run_("incidents.py", st, "--write")
        with open(os.path.join(self.pm, "vega", ".journal", "solo.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"symptom": "written by hand, no mark", "session": ID_A, "ts": at("11:00")}) + "\n")
            f.write(json.dumps({"symptom": "by hand, another day", "session": ID_A, "ts": "2020-03-01T10:00:00Z"}) + "\n")
        def listed(st):
            self.assertEqual(self.run_(RETRO, "--state", st).returncode, 0)
            return [e["symptom"].split(" [")[0][-10:] for e in json.loads(self.run_(RETRO, "--state", st, "--json").stdout)["journal"]]
        talk = {"type": "assistant", "message": {"id": "a", "content": []}}
        file = self.transcript([{**talk, "timestamp": at("10:30")}, {**talk, "timestamp": at("11:30")}])
        hang, blank, hand = "at 0 % CPU", " was blank", "nd, no mark"[-10:]
        self.assertEqual((listed(first), listed(again)), ([hang, hand], [blank, hand]))
        os.remove(file)
        # no time left to go by: an unmarked entry is the shift's whose file name is the id it carries
        other = "r another day"[-10:]
        self.assertEqual((listed(first), listed(again)), ([hang, hand, other], [blank]))

    def test_the_retro_counts_what_the_close_wrote(self):
        self.state(CLOSED)
        self.assertEqual(self.trace(), "journal writes 0 (by the close 0 of 0 incidents, by hand 0)")
        st = self.state(CLOSED, log=TWO)
        self.assertEqual(self.trace(), "journal writes 0 (by the close 0 of 2 incidents, by hand 0)")
        self.run_("incidents.py", st, "--write")
        self.assertEqual(self.trace(), "journal writes 2 (by the close 2 of 2 incidents, by hand 0)")
        add = lambda clock, name: {"type": "assistant", "timestamp": at(clock), "message": {"id": clock, "content": [
            {"type": "tool_use", "name": "mcp__pm__pm_journal_add", "input": {"name": name}}]}}
        self.transcript([add("11:00", "solo"), add("11:01", "sim-rig")])
        self.assertEqual(self.trace(), "journal writes 3 (by the close 2 of 2 incidents, by hand 1)")


if __name__ == "__main__":
    unittest.main()
