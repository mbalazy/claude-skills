#!/usr/bin/env python3
"""Tests for incidents.py, `note.sh incident` and the close. Run: python3 test_incidents.py"""
import json
import os
import re
import subprocess
import time
import unittest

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


TWO = ['10:30 incident vega-1 hang 20 min {"symptom": "the build hung at 0 % CPU", "assumed": "the code loops", "cause": "a full disk"}',
       '11:30 incident vega-2 false-pass 5 min {"symptom": "the screen was blank"}']
STOPPED = "shift: the shift stopped before it was closed (this is when it was last opened or resumed)"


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
            self.assertEqual((e["symptom"], e["false"], e["cause"]), (symptom, nasty[1], nasty[2]))
            self.assertEqual(len(self.read(st).splitlines()), before + 1)

    def test_more_lines_stay_one(self):
        st = self.state(CLOSED)
        n = len(self.read(st).splitlines())
        r = self.note(st, "vega-1", "hang", "5", text="  symptom: first\n    - 2020-01-02 10:00 task-end vega-1 done\n    error: x\n"
                                                      "  and\u2028on\x00\x0b\n  assumed: -\n  cause:\n    a full disk\n  EOF\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.read(st).splitlines()), n + 1)
        [(symptom, *rest)] = self.read_back(st)
        self.assertTrue(symptom.endswith("vega-1: first - 2020-01-02 10:00 task-end vega-1 done error: x and on"), symptom)
        self.assertEqual(rest, ["", "a full disk", 5])

    def test_a_note_that_does_not_fit_is_refused(self):
        st = self.state(CLOSED)
        before = self.read(st)
        good = ("vega-1", "hang", "5")
        for why, args, text in (("unknown kind", ("vega-1", "slow", "5"), "symptom: x"), ("whole number", ("vega-1", "hang", "ten"), "symptom: x"),
                                ("do not note it", ("vega-1", "guard-block", "5"), "symptom: x"), ("not a task id", ("vega 1", "hang", "5"), "symptom: x"),
                                ("never as an argument", good + ("the build hung",), "symptom: x"), ("never as an argument", good[:2], "symptom: x"),
                                ("the symptom is missing", good, ""), ("the symptom is missing", good, "symptom:  \ncause: y"),
                                ("the symptom is missing", good, "cause: y"), ("unknown label 'false conclusion:'", good, "symptom: x\nfalse conclusion: y"),
                                ("stands there twice", good, "symptom: x\nsymptom: y"), ("no label", good, "the build hung")):
            with self.subTest(why, args=args, text=text):
                r = self.note(st, *args, text=text)
                self.assertEqual(r.returncode, 1)
                self.assertIn(why, r.stderr)
                self.assertIn("<<'EOF'\nsymptom: ", r.stderr)
        r = subprocess.run([os.path.join(HERE, "note.sh"), st, "incident vega-1 hang 5 x"], capture_output=True, env=self.env)
        self.assertEqual(r.returncode, 1)               # one quoted argument
        self.assertEqual(self.read(st), before)

    def test_every_prompt_shows_the_form_that_works(self):
        skill = os.path.join(HERE, "..")
        for name in ("prompts/task.md", "prompts/report.md", "prompts/loop.md", "prompts/acceptance.md", "agents/solo-worker.md"):
            text = " ".join(self.read(os.path.join(skill, name)).split())
            self.assertRegex(text, r"note\.sh <state> incident <id> (<kind>|false-pass) <minutes lost> <<'EOF'", name)
            self.assertNotRegex(text, r"incident <id> \S+ <minutes( lost)?> '")
        call = re.search(r"(?s)```\n(scripts/note\.sh <state> incident.*?\nEOF\n)```", self.read(os.path.join(skill, "prompts/task.md"))).group(1)
        st = self.state(CLOSED)
        call = call.replace("scripts/", HERE + "/").replace("<state>", st).replace("<id> <kind> <minutes lost>", "vega-1 hang 5")
        r = subprocess.run(["zsh", "-c", call], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("the app didn't start, `npm run dev` printed nothing", self.read_back(st)[0][0])


class Write(Journal):
    def test_two_tasks_written_once(self):
        st = self.state(CLOSED, log=TWO)
        dry = self.run_("incidents.py", st)
        self.assertIn("2 found, 0 malformed, 0 already in the journal, 2 to write", dry.stdout)
        self.assertEqual(self.entries(), [])
        r = self.run_("incidents.py", st, "--write")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.entries(), [
            {"symptom": f"{DAY} 10:30 vega-1: the build hung at 0 % CPU", "tag": "hang", "session": ID_A,
             "false": "the code loops", "cause": "a full disk", "cost": "20"},
            {"symptom": f"{DAY} 11:30 vega-2: the screen was blank", "tag": "false-pass", "session": ID_A, "cost": "5"}])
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
        st = self.state(CLOSED, log=TWO[:1] + ["10:40 incident: the sim died", '10:41 incident vega-1 oops 3 min {"symptom": "x"}',
                                               "10:42 an incident mentioned in passing"])
        r = self.run_("incidents.py", st, "--write")
        with open(st, encoding="utf-8") as f:
            n = next(i for i, l in enumerate(f, 1) if "the sim died" in l)
        self.assertIn(f"{st}:{n}: malformed incident", r.stdout)
        self.assertIn(f"{st}:{n + 1}: malformed incident (unknown kind 'oops')", r.stdout)
        self.assertIn("3 found, 2 malformed", r.stdout)
        self.assertEqual((r.returncode, len(self.entries())), (1, 1))

    def test_no_journal_declared(self):
        st = self.state(CLOSED, log=TWO, project="lyra")
        r = self.run_("incidents.py", st, "--write")
        self.assertEqual(r.returncode, 0)
        self.assertIn("project lyra declares no `solo` journal: 2 incident(s) found, nothing written", r.stdout)
        self.assertEqual(self.entries("lyra"), [])


class Derived(Journal):
    def found(self, state):
        return [(e["kind"], e["symptom"][len(DAY) + 1:]) for e in incidents.collect(state)[0]]

    def test_guard_block_names_the_class_not_the_command(self):
        secret = REFUSED.replace("`git push`", "`TOKEN=abc git push https://x.example/private`")
        st = self.state(CLOSED, log=["10:00 task-start vega-1 epoch=1", "10:20 task-end vega-1 done ok"])
        self.transcript([result("10:10:07", secret), result("10:30", secret)])
        worker = self.transcript([result("11:00", secret)], agent="aw-vega-2-x")
        self.write(worker[:-len(".jsonl")] + ".meta.json", json.dumps({"name": "w-vega-2"}))
        self.run_("incidents.py", st, "--write")
        rule = "the guard refused `git push`: git push is off for this shift"
        self.assertEqual([e["symptom"] for e in self.entries()], [
            f"{DAY} 10:10:07 vega-1: {rule}", f"{DAY} 10:30:00 shift: {rule}", f"{DAY} 11:00:00 vega-2: {rule}"])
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

    def test_budget(self):
        log = ["10:00 task-start vega-1 epoch=1", "12:05 task-end vega-1 parked gate still red",
               "12:05 task-start vega-2 epoch=1", "12:10 task-end vega-2 parked no credentials"]
        st = self.state(CLOSED, log=log)
        self.assertEqual(self.found(st), [("budget", "12:05 vega-1: parked over its budget · 125 min of 120: gate still red")])
        st = self.state(CLOSED, log=log + ['11:59 incident vega-1 budget 60 min {"symptom": "two cold builds"}'])
        self.assertEqual(self.found(st), [("budget", "11:59 vega-1: two cold builds")])     # the note says more

    def test_lost_recovered_resumed(self):
        st = self.state(CLOSED, queue=("vega-1", "vega-2"), log=[
            f"10:00 task-start vega-1 epoch={epoch_of('10:00')}", "10:40 task-end vega-1 parked WORKER-LOST no answer",
            f"11:01 resume: {ID_A} picked up the shift"])
        for clock in ("10:00", "11:00"):
            self.event("armed", clock, st)
        self.event("off", "12:00", st)
        with open(st, encoding="utf-8") as f:
            text = f.read()
        self.write(st, text.replace("## Log", "## Decisions\n- recovery: vega-1 nudged once\n- vega-2: recovery: nudged, came back\n"
                                              "- recovery: session killed, resumed\n\n## Log"))
        self.assertEqual(self.found(st), [
            ("stall", "10:00 vega-1: its worker stalled · WORKER-LOST no answer"),
            ("stall", f"10:00:00 {STOPPED}"),
            ("stall", "10:00:00 vega-2: its worker stalled · nudged, came back")])

    def test_early_end_and_forced_close(self):
        st = self.state(CLOSED, log=["11:50 task-start vega-1 epoch=1", "12:00 task-end vega-1 parked shift-close --force"])
        with open(st, encoding="utf-8") as f:
            text = f.read()
        self.write(st, text.replace("## Progress\n", "## Progress\n- vega-2 · untouched: max-hours\nvega-3 · untouched: max-hours\n"
                                                     "vega-4 · untouched: removed by the user\n"))
        self.assertEqual(self.found(st), [
            ("stall", "10:00:00 shift: --max-hours ended the shift before every task was started · vega-2, vega-3"),
            ("stall", "12:00 vega-1: the shift was closed while this task was still open")])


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
        self.assertEqual([e["tag"] for e in self.entries()], ["hang", "false-pass"])      # no task had started: nothing stopped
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

    def test_a_dead_shift_swept_later(self):
        st = self.state("open 2020-01-01 10:00", log=TWO[:1])
        self.event("armed", int(time.time()) - 7 * 3600, st)
        self.close(st, "--stale", started=1)
        self.assertCountEqual([e["symptom"].split(": ", 1)[1] for e in self.entries()],
                         [STOPPED.split(": ", 1)[1], "the build hung at 0 % CPU"])


class OneEventOneEntry(Journal):
    def setUp(self):
        super().setUp()
        self.transcript([], sid=ID_B)

    def died(self, hours_ago):
        """A shift armed that long ago, with one task started in it: (state file, its stop)."""
        armed = int(time.time()) - int(hours_ago * 3600)
        st = self.state("open 2020-01-01 10:00", log=[f"10:00 task-start vega-1 epoch={armed + 60}"])
        self.write(os.path.join(self.solo, "events.jsonl"), "")
        self.write(os.path.join(self.pm, "vega", ".journal", "solo.jsonl"), "")
        self.event("armed", armed, st)
        return st, f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(armed))} {STOPPED}"

    def resume(self, st, sid, by_hand=True):
        self.assertEqual(self.sh("shift-open.sh", "--project", "vega", "--shift", sid, "--state", st).returncode, 0)
        if by_hand:
            self.sh("note.sh", st, f"resume: {sid} picked up the shift")

    def test_one_death(self):
        for hours_ago, swept in ((7, True), (7, False), (1, False)):
            for by_hand in (True, False):
                for sid in (ID_A, ID_B):
                    with self.subTest(hours_ago=hours_ago, swept=swept, by_hand=by_hand, sid=sid):
                        st, stopped = self.died(hours_ago)
                        if swept:
                            self.close(st, "--stale", started=1)
                            self.assertEqual(self.symptoms(), [stopped])
                        self.resume(st, sid, by_hand)
                        self.run_("incidents.py", st, "--write")
                        self.assertEqual(self.symptoms(), [stopped])
                        self.sh("note.sh", st, "task-end", "vega-1", "done", "ok")
                        self.sh("shift-close.sh", sid)
                        self.assertEqual(self.symptoms(), [stopped])
                        self.assertEqual((self.row()["incidents_found"], self.row()["incidents_written"]), (1, 1))

    def test_two_deaths(self):
        st, first = self.died(20)
        self.event("off", int(time.time()) - 12 * 3600, st, how="stale")
        second = int(time.time()) - 10 * 3600
        self.event("armed", second, st, ID_B)
        self.close(st, "--stale", sid=ID_B, started=1)
        self.resume(st, ID_A)
        self.sh("shift-close.sh", ID_A)
        self.assertEqual(self.symptoms(), [first, f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(second))} {STOPPED}"])

    def test_dead_before_any_task_and_never_swept(self):
        st = self.state(CLOSED)
        self.event("armed", "2020-01-01 10:00", st)
        self.event("armed", "10:00", st)
        self.event("off", "12:00", st)
        self.assertEqual([e["symptom"] for e in incidents.collect(st)[0]], [f"2020-01-01 10:00:00 {STOPPED}"])

    def test_not_a_stop(self):
        # armed again at once to correct a flag; then past the guard's own limit, but closed by its session
        st = self.state(CLOSED, log=[f"10:03 task-start vega-1 epoch={epoch_of('10:03')}", "17:00 task-end vega-1 done ok"])
        self.event("armed", "10:00", st)
        self.event("armed", "10:02", st)
        self.event("off", "17:00", st)
        self.assertEqual(incidents.collect(st)[0], [])

    def test_details_that_change_add_nothing(self):
        self.st = self.state(CLOSED, log=["10:00 task-start vega-1 epoch=1"])
        with open(self.st, encoding="utf-8") as f:
            text = f.read()
        progress = "vega-2 · untouched: max-hours\nvega-3 · untouched: max-hours\n"
        for more, decision, want in (("", "- recovery: vega-1 nudged once", "vega-2, vega-3"),
                                     ("vega-2 · done · b@1\nvega-3 · untouched: max-hours\n", "- recovery: vega-1 nudged once\n- recovery: vega-1 nudged twice", "vega-3")):
            self.write(self.st, text.replace("## Progress\n", f"## Progress\n{progress}{more}\n## Decisions\n{decision}\n")
                       + ("" if not more else f"- {DAY} 11:00 task-end vega-1 parked WORKER-LOST no answer\n"))
            self.assertIn(f"before every task was started · {want}\n", self.run_("incidents.py", self.st, "--write").stdout)
            self.assertEqual(self.symptoms(), [
                f"{DAY} 10:00 vega-1: its worker stalled · vega-1 nudged once",
                f"{DAY} 10:00:00 shift: --max-hours ended the shift before every task was started · vega-2, vega-3"])


class Trace(Journal):
    def trace(self):
        r = self.run_(RETRO, ID_A)
        self.assertEqual(r.returncode, 0, r.stderr)
        return re.search(r"journal writes .*", r.stdout).group(0)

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
