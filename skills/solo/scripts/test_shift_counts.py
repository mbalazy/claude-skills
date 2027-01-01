#!/usr/bin/env python3
"""Tests for shift_counts.py, the queue's source and what the run log and the
retro make of both. Run: python3 test_shift_counts.py"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
RETRO = os.path.join(HERE, "..", "..", "solo-retro", "scripts", "retro.py")
ID_A = "aaaaaaaa-0000-4000-8000-000000000001"
ID_B = "bbbbbbbb-0000-4000-8000-000000000002"
DAY = "2020-01-02"
BLOCKED = "solo guard (shift x): BLOCKED - git push is off for this shift: `git push`. "
REFUSED = "PreToolUse:Bash hook error: [[ -f guard.py ] || exit 0; python3 guard.py]: " + BLOCKED
KEYS = ("compactions_coordinator", "compactions_agents", "guard_blocks_coordinator", "guard_blocks_agents")
MARK = "<!-- solo-prep:shared:start -->"


def at(clock, day=DAY):
    """A transcript timestamp (UTC) for a local wall clock time."""
    fmt = "%Y-%m-%d %H:%M:%S" if clock.count(":") == 2 else "%Y-%m-%d %H:%M"
    return datetime.strptime(f"{day} {clock}", fmt).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def epoch_of(clock):
    """Of "10:30", or of "2020-01-03 10:30"."""
    return int(datetime.strptime(clock if "-" in clock else f"{DAY} {clock}", "%Y-%m-%d %H:%M").timestamp())


def compaction(clock, day=DAY, uuid=None):
    return {"type": "system", "subtype": "compact_boundary", "uuid": uuid or f"c-{day}-{clock}", "timestamp": at(clock, day)}


def result(clock, text, error=True, call=None, kind="user"):
    return {"type": kind, "timestamp": at(clock), "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": call or f"t-{clock}", "is_error": error, "content": text}]}}


# Stands in for the pm binary, so no test can reach real pm data. It keeps what
# incidents.py relies on: an undeclared journal is an error, add appends a line.
FAKE_PM = """#!/usr/bin/env python3
import json, os, sys
verb, name, _, project, *rest = sys.argv[2:]
folder = os.path.join(os.path.expanduser("~/.claude/pm"), project)
if os.environ.get("FAKE_PM") == "broken":
    sys.exit("Error: disk full")
if not os.path.exists(os.path.join(folder, "declares-solo")):
    sys.exit("Error: no journals declared for this project - add a `journals:` list to project.yaml:")
if verb == "add":
    e = dict(a[2:].split("=", 1) for a in rest)
    if os.environ.get("FAKE_PM") == "refuses-hang" and e["tag"] == "hang":
        sys.exit("Error: refused")
    os.makedirs(os.path.join(folder, ".journal"), exist_ok=True)
    with open(os.path.join(folder, ".journal", name + ".jsonl"), "a") as f:
        f.write(json.dumps(e) + "\\n")
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)
        self.solo = os.path.join(self.home, ".claude", "solo")
        self.pm = os.path.join(self.home, ".claude", "pm")
        os.makedirs(self.solo)
        fake = self.write(os.path.join(self.home, "bin", "pm"), FAKE_PM)
        os.chmod(fake, 0o755)
        self.env = dict(os.environ, HOME=self.home, PATH=os.path.join(self.home, "bin") + os.pathsep + os.environ["PATH"])
        for k in ("CLAUDE_CONFIG_DIR", "SOLO_DIR", "PM_DATA_DIR"):
            self.env.pop(k, None)
        # modules called in this process must not reach real data either
        here = mock.patch.dict(os.environ, self.env, clear=True)
        here.start()
        self.addCleanup(here.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def transcript(self, records, sid=ID_A, agent=None, config=".claude"):
        name = f"{sid}/subagents/agent-{agent}.jsonl" if agent else f"{sid}.jsonl"
        return self.write(os.path.join(self.home, config, "projects", "-x", name),
                          "".join(json.dumps(r) + "\n" for r in records))

    def state(self, status, name=ID_A, log=(), header=(), queue=("vega-1",), project="vega", message=("vega-1: a title",)):
        body = ["# solo x", "", f"## Status: {status}", "project: vega · repo: /x · base: main@1", "workers: subagents",
                *header, "mode: auto", "", "## Queue", *(f"{q} · a title · todo" for q in queue), "", *(["## Message", *message, ""] if message else []),
                "## Progress", "",
                "## Compactions noticed", "", "## Log", *(f"- {line}" if line[:1] == "2" and "-" in line[:5] else f"- {DAY} {line}" for line in log)]
        return self.write(os.path.join(self.pm, project, ".shift", f"{DAY}-{name}.md"), "\n".join(body) + "\n")

    def run_(self, script, *args, **env):
        return subprocess.run([sys.executable, os.path.join(HERE, script), *args], capture_output=True, text=True,
                              env=dict(self.env, **env))

    def counts(self, state):
        """(compactions coordinator, agents, guard blocks coordinator, agents)"""
        r = self.run_("shift_counts.py", state, "--json")
        return tuple(json.loads(r.stdout)[k] for k in KEYS)

    def event(self, ev, at_, state, session=ID_A, **more):
        """An event as the scripts write it, and the Log line that once stood
        for it: whatever the state file says must make no difference."""
        epoch = at_ if isinstance(at_, int) else epoch_of(at_)
        e = {"ev": ev, "state": state, "session": session, "epoch": epoch, **({"max_hours": 4} if ev == "armed" else {"how": "close"}), **more}
        with open(os.path.join(self.solo, "events.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(e) + "\n")
        if e.get("how") != "stale" and os.path.exists(state):
            with open(state, "a", encoding="utf-8") as f:
                f.write(f"- {datetime.fromtimestamp(epoch):%Y-%m-%d %H:%M} guard {ev}: {session}\n")

    def sh(self, script, *args, **env):
        return subprocess.run([os.path.join(HERE, script), *args], capture_output=True, text=True, env=dict(self.env, **env))

    def events(self):
        with open(os.path.join(self.solo, "events.jsonl"), encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def last_row(self):
        with open(os.path.join(self.solo, "runs.jsonl"), encoding="utf-8") as f:
            return json.loads(f.readlines()[-1])

    def everywhere(self, state):
        """What the run-log row, the retro and the command line say of one shift."""
        retro = json.loads(self.run_(RETRO, "--state", state, "--json").stdout)["counts"]
        row = self.last_row()
        return [tuple(row[k] for k in KEYS), tuple(retro[k] for k in KEYS), self.counts(state)]


CLOSED = f"closed {DAY} 12:00 (opened {DAY} 10:00)"


class Window(Base):
    """The window from the guard's events."""

    def test_from_armed_to_off(self):
        st = self.state(CLOSED)
        self.event("armed", "10:00", st)
        self.event("armed", "11:00", "/another/state.md", ID_B)     # another session's shift cuts nothing
        self.event("off", "11:15", "/another/state.md", ID_B)
        self.event("off", "12:00", st)
        self.transcript([compaction("09:59:59"), compaction("10:00:00"), compaction("11:59:59"), compaction("12:00:00"),
                         compaction("11:00", day="2020-01-03")])
        self.assertEqual(self.counts(st), (2, 0, 0, 0))

    def test_an_off_ends_a_stretch_of_any_length(self):
        st = self.state(CLOSED)
        self.event("armed", "10:00", st)
        self.event("off", "18:00", st)
        self.transcript([compaction("15:00")])
        self.transcript([compaction("17:00"), result("17:10", REFUSED), call("17:20", "w", 20000)], agent="aw-vega-1-x")
        self.run_("runlog.py", st, ID_A)
        self.assertEqual(self.everywhere(st), [(1, 1, 0, 1)] * 3)
        self.assertEqual((self.last_row()["workers_weighted_k"], self.last_row()["shift_window"]), (20, "events"))

    def test_a_stretch_without_a_close_is_named_in_every_output(self):
        st, other = self.state(CLOSED), "/another/state.md"
        for name, n, lines in (("closed", 0, [("armed", "10:00", ID_A), ("off", "18:00", ID_A)]), ("forced", 0, [("armed", "10:00", ID_A), ("off", "12:00", ID_A, st, "force")]),
                               ("taken over", 1, [("armed", "10:00", ID_A), ("armed", "11:00", ID_B), ("off", "12:00", ID_B), ("off", "12:00", ID_A)]),
                               ("went to another shift", 1, [("armed", "10:00", ID_A), ("armed", "11:00", ID_A, other)]),
                               ("swept", 1, [("armed", "10:00", ID_A), ("off", "20:00", ID_A, st, "stale")]),
                               ("went stale", 1, [("armed", "10:00", ID_A)]),
                               ("died twice", 2, [("armed", "10:00", ID_A), ("armed", "11:00", ID_B), ("armed", "12:00", ID_A), ("off", "13:00", ID_A)])):
            with self.subTest(name):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                for ev, clock, sid, *more in lines:
                    self.event(ev, clock, more[0] if more else st, sid, **({"how": more[1]} if more[1:] else {}))
                self.transcript([compaction("10:30")])
                self.transcript([], sid=ID_B)
                self.run_("runlog.py", st, ID_A)
                self.assertEqual(self.everywhere(st), [(1, 0, 0, 0)] * 3)
                said = f"{n} stretch{'es' if n > 1 else ''} without a close" if n else ""
                want = "events" + (f", {said}" if n else "")
                self.assertEqual(self.last_row()["shift_window"], want)
                self.assertEqual(json.loads(self.run_("shift_counts.py", st, "--json").stdout)["shift_window"], want)
                self.assertEqual(json.loads(self.run_(RETRO, "--state", st, "--json").stdout)["shift_window"], want)
                self.assertIn(f"\nshift window: {want}\n", self.run_(RETRO, "--state", st).stdout)
                for out in (self.run_("shift_counts.py", st).stdout, self.run_("runlog.py", "--show", "1").stdout):
                    self.assertEqual(re.findall(r"\d+ stretch\w* without a close", out), [said] if n else [])
        self.write(os.path.join(self.solo, "events.jsonl"), "")
        self.event("armed", int(time.time()) - 60, st)                  # in force: nothing to close yet
        self.assertEqual(json.loads(self.run_("shift_counts.py", st, "--json").stdout)["shift_window"], "events")

    def test_never_taken_off_ends_when_the_marker_is_stale(self):
        st = self.state(f"open {DAY} 10:00", header=["flags: --max-hours 9"])
        self.event("armed", "10:00", st, max_hours=1)
        self.transcript([compaction("12:59"), compaction("13:00")])
        self.assertEqual(self.counts(st), (1, 0, 0, 0))

    def test_resumed_after_another_shift_of_the_session(self):
        self.transcript([compaction("10:30"), compaction("12:10"), compaction("12:40"), compaction("13:30"), compaction("14:00"),
                         result("14:10", REFUSED)])
        for left_open in (False, True):
            with self.subTest(left_open=left_open):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                st = self.state(f"closed {DAY} 15:00 (opened {DAY} 10:00)", log=["10:00 shift opened"])
                other = self.state(f"open {DAY} 12:00", name=f"{ID_A}-2", project="lyra")
                self.event("armed", "10:00", st)
                self.event("armed", "12:00", other)
                if not left_open:
                    self.event("off", "12:30", other)
                self.event("armed", "13:00", st)
                self.event("off", "15:00", st)
                self.assertEqual(self.counts(st), (3, 0, 1, 0))
                self.assertEqual(self.counts(other), (2 if left_open else 1, 0, 0, 0))

    def test_a_session_takes_over_another_ones_shift(self):
        taken, own = self.state(CLOSED), self.state(f"open {DAY} 12:00", name=ID_B, project="lyra")
        self.event("armed", "10:00", taken)
        self.event("armed", "12:00", own, ID_B)
        self.event("armed", "13:00", taken, ID_B)
        self.event("off", "15:00", taken, ID_B)
        self.transcript([compaction("10:30"), compaction("13:10", uuid="old-session-went-on")])
        self.transcript([compaction("10:40", uuid="before"), compaction("12:30", uuid="own"), compaction("13:30", uuid="taken")], sid=ID_B)
        self.assertEqual(self.counts(taken), (2, 0, 0, 0))
        self.assertEqual(self.counts(own), (1, 0, 0, 0))

    def test_the_state_file_is_not_asked_for_the_time(self):
        self.transcript([compaction("10:30"), compaction("11:30"), compaction("13:00"), compaction("14:00")])
        for status in (f"closed {DAY} 11:00 (opened {DAY} 10:00)", "closed", "done", f"closed {DAY} 24:61", f"open {DAY} 09:00"):
            with self.subTest(status):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                st = self.state(status, log=["09:00 shift opened", f"11:00 resume: {ID_B} picked up the shift", "13:30 shift closed"])
                self.event("armed", "10:00", st)
                self.event("off", "12:00", st)
                self.assertEqual(self.counts(st), (2, 0, 0, 0))

    def test_a_note_that_names_the_old_session(self):
        for closed in (True, False):
            with self.subTest(closed=closed):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                st = self.state(f"closed {DAY} 15:00 (opened {DAY} 10:00)" if closed else f"open {DAY} 10:00")
                self.event("armed", "10:00", st)
                self.event("armed", "13:00", st, ID_B)
                with open(st, "a", encoding="utf-8") as f:
                    f.write(f"- {DAY} 13:01 resume: {ID_A} died, {ID_B} picked up the shift\n")
                if closed:
                    self.event("off", "15:00", st, ID_B)
                self.transcript([compaction("10:30")])
                self.transcript([compaction("13:30"), compaction("14:00")], sid=ID_B)
                self.assertEqual(self.counts(st), (3, 0, 0, 0))

    def test_what_a_dead_shifts_session_did_before_the_resume(self):
        for sid in (ID_A, ID_B):
            with self.subTest(sid=sid):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                st = self.state(f"closed 2020-01-04 12:00 (opened {DAY} 10:00)")
                self.event("armed", "10:00", st)
                self.event("off", "20:00", st, how="stale")
                self.event("armed", "2020-01-04 10:00", st, sid)
                self.event("off", "2020-01-04 12:00", st, sid)
                self.transcript([compaction("10:30"), compaction("17:00"), compaction("10:00", "2020-01-03")]
                                + ([compaction("11:00", "2020-01-04")] if sid == ID_A else []))
                self.transcript([compaction("11:00", "2020-01-04", uuid="b")], sid=ID_B)
                self.assertEqual(self.counts(st), (3, 0, 0, 0))

    def test_two_shifts_armed_in_one_minute(self):
        for gap in (20, 0):                                         # seconds
            with self.subTest(gap=gap):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                first, second = self.state(f"open {DAY} 10:00"), self.state(CLOSED, name=f"{ID_A}-2")
                self.event("armed", epoch_of("10:00"), first)
                self.event("armed", epoch_of("10:00") + gap, second)
                self.event("off", "12:00", second)
                self.transcript([compaction("11:00")])
                self.assertEqual(self.counts(second), (1, 0, 0, 0))
                self.assertEqual(self.counts(first), (0, 0, 0, 0))

    def test_the_repeated_hour_of_the_clock_change(self):
        self.env["TZ"] = "Europe/Warsaw"
        utc = lambda clock: int(datetime.strptime(f"2027-{clock} +0000", "%Y-%m-%d %H:%M %z").timestamp())
        st = self.state("closed 2027-10-31 02:30 (opened 2027-10-31 00:30)")
        self.event("armed", utc("10-30 22:30"), st)
        self.event("off", utc("10-31 01:30"), st)
        self.transcript([{**compaction("10:00", uuid=clock), "timestamp": f"2027-10-31T{clock}:00.000Z"} for clock in ("00:20", "00:50", "01:10", "01:40")])
        self.assertEqual(self.counts(st), (3, 0, 0, 0))

    def unknown(self, st):
        self.run_("runlog.py", st, ID_A)
        self.assertEqual(self.everywhere(st), [(None,) * 4] * 3)
        self.assertEqual(self.last_row()["shift_window"], None)
        self.assertIn("\nshift window: unknown", self.run_(RETRO, "--state", st).stdout)

    def test_the_order_of_the_lines_beats_a_clock_that_stepped_back(self):
        st = self.state(CLOSED)
        self.event("armed", "10:00", st)
        self.event("off", epoch_of("11:00"), st, how="stale")
        self.event("armed", epoch_of("11:00") - 1, st)
        self.event("off", "12:00", st)
        self.transcript([compaction("10:30"), compaction("11:30")])
        self.assertEqual(self.counts(st), (2, 0, 0, 0))

    def test_a_stretch_that_ends_before_it_starts_is_not_trusted(self):
        for ev, sid in (("off", ID_A), ("armed", ID_B)):
            with self.subTest(ev):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                st = self.state(CLOSED)
                self.event("armed", "10:00", st)
                self.event(ev, "09:00", st, sid)
                self.transcript([compaction("10:30")])
                self.transcript([], sid=ID_B)
                self.unknown(st)

    def test_the_old_marker_of_a_resumed_shift_may_go_last(self):
        st = self.state(CLOSED)
        self.event("armed", "10:00", st)
        self.event("armed", "11:00", st, ID_B)
        self.event("off", "12:00", st, ID_B)
        self.event("off", "12:00", st, ID_A)
        self.transcript([compaction("10:30")])
        self.transcript([compaction("11:30")], sid=ID_B)
        self.assertEqual(self.counts(st), (2, 0, 0, 0))

    def test_every_stretch_nobody_closed_can_be_told(self):
        import shift_counts
        st = self.state(CLOSED)
        self.event("armed", "08:00", st)
        self.event("armed", "09:00", st, ID_B)
        self.event("off", "20:00", st, ID_B, how="stale")
        self.event("armed", "21:00", st)
        self.event("off", "22:00", st)
        self.event("armed", "23:00", st, max_hours=0)
        got = [(s.start, s.ended, s.expired) for s in shift_counts.window(st).stretches]
        self.assertEqual(got, [(epoch_of("08:00"), "armed", False), (epoch_of("09:00"), "stale", False), (epoch_of("21:00"), "close", False),
                               (epoch_of("23:00"), None, True)])

    def test_malformed_events_are_skipped_and_counted(self):
        st = self.state(CLOSED)
        self.event("armed", "10:00", st)
        good = {"ev": "armed", "state": st, "session": ID_A, "epoch": epoch_of("11:00"), "max_hours": 4}
        bad = ["{broken", "[]", "7", "null"] + [json.dumps({**good, **change}) for change in (
            {"epoch": "11:00"}, {"epoch": None}, {"epoch": float("nan")}, {"epoch": 1e300}, {"epoch": -5}, {"max_hours": "x"}, {"max_hours": None},
            {"max_hours": 1e300}, {"state": None}, {"session": 5}, {"ev": "maybe"})] + [json.dumps({k: v for k, v in good.items() if k != "epoch"})]
        with open(os.path.join(self.solo, "events.jsonl"), "a", encoding="utf-8") as f:
            f.write("\n".join(bad) + "\n\n")
        self.event("off", "12:00", st)
        self.transcript([compaction("11:30"), compaction("12:30")])
        self.assertEqual(self.counts(st), (1, 0, 0, 0))
        said = f"{len(bad)} malformed line(s) in events.jsonl skipped"
        self.assertIn(said, self.run_("shift_counts.py", st).stdout)
        self.assertIn(said, self.run_(RETRO, "--state", st).stdout)
        self.assertEqual(self.run_("runlog.py", st, ID_A).returncode, 0)
        self.assertEqual(self.last_row()["malformed_events"], len(bad))

    def test_every_config_dir_once(self):
        st = self.state(CLOSED)
        self.transcript([compaction("11:00")], config=".claude-work")
        os.symlink(os.path.join(self.home, ".claude-work", "projects"), os.path.join(self.home, ".claude", "projects"))
        self.assertEqual(self.counts(st), (1, 0, 0, 0))


class Legacy(Base):
    """Shifts from before the events."""

    def test_one_stretch_from_the_heading(self):
        st = self.state(CLOSED, log=["09:00 shift opened", f"11:00 resume: {ID_B} picked up the shift"])
        self.state(f"open {DAY} 11:30", name=f"{ID_A}-2")
        self.transcript([compaction("09:30"), compaction("10:00"), compaction("11:45"), compaction("12:00:59"), compaction("12:01")])
        self.assertEqual(self.counts(st), (3, 0, 0, 0))
        self.assertRegex(self.run_("shift_counts.py", st).stdout, r"to 2020-01-02 12:00, legacy window\)")
        self.assertEqual(json.loads(self.run_("shift_counts.py", st, "--json").stdout)["shift_window"], "legacy")
        self.assertIn("\nshift window: legacy window\n", self.run_(RETRO, "--state", st).stdout)
        self.assertEqual(json.loads(self.run_(RETRO, "--state", st, "--json").stdout)["shift_window"], "legacy")
        self.run_("runlog.py", st, ID_A)
        self.assertEqual(self.last_row()["shift_window"], "legacy")
        self.assertIn("compactions 3+0 (legacy window)", self.run_("runlog.py", "--show").stdout)

    def test_the_opening_from_the_log_when_the_heading_has_none(self):
        self.transcript([compaction("09:59"), compaction("10:00"), compaction("12:00"), compaction("12:01")])
        for status in (f"closed {DAY} 12:00", f"closed {DAY} 12:00 (opened 10:00)", f"closed {DAY}T12:00 CEST (2 done)"):
            with self.subTest(status):
                st = self.state(status, log=["10:00 shift opened", "11:00 task-start vega-1 epoch=1"])
                with open(st, encoding="utf-8") as f:       # a stamped line of another section is not the Log's
                    text = f.read()
                self.write(st, text.replace("## Compactions", f"## Decisions\n- {DAY} 08:00 vega-1: chose x\n\n## Compactions"))
                self.assertEqual(self.counts(st), (2, 0, 0, 0))
                self.assertIn("legacy window", self.run_("shift_counts.py", st).stdout)
        st = self.state(f"closed {DAY} 12:00", log=["10:00 x"])
        with open(st, encoding="utf-8") as f:
            text = f.read()
        self.write(st, text.replace(f"- {DAY} 10:00 x", f"- opened at {DAY} 10:00"))      # not note.sh's line
        self.assertEqual(self.counts(st), (None,) * 4)

    def test_offsets_in_the_stamps(self):
        st = self.state("closed 2020-01-02T12:00+0000 (opened 2020-01-02T10:00:00Z)")
        self.transcript([{**compaction("10:00", uuid=c), "timestamp": f"2020-01-02T{c}:00Z"} for c in ("09:59", "10:01", "12:00", "12:01")])
        self.assertEqual(self.counts(st), (2, 0, 0, 0))

    def test_unknown_is_never_zero(self):
        none = (None,) * 4
        self.assertEqual(self.counts(self.state(CLOSED)), none)     # no transcript
        self.transcript([compaction("11:00")])
        for status, log in (("open", 1), (f"open {DAY} 10:00", 1), ("closed (opened 10:00)", 1), (f"closed {DAY} 24:61 (opened {DAY} 10:00)", 1),
                            (f"closed {DAY} 12:00 (opened {DAY} 13:00)", 1), (f"closed {DAY} 12:00 (opened {DAY} 24:61)", 1),
                            (f"closed {DAY} 12:00", 0), (f"closed {DAY} 12:00 (opened 10:00)", 0), (f"closed {DAY} 09:00", 1)):
            with self.subTest(status):
                st = self.state(status, log=["10:00 shift opened", "12:00 shift closed"] if log else [])
                self.run_("runlog.py", st, ID_A)
                self.assertEqual(self.everywhere(st), [none] * 3)
                self.assertEqual(self.run_("shift_counts.py", st).returncode, 2)
                self.assertIn("blocks ? compactions ?", self.run_("runlog.py", "--show", "1").stdout)

    def test_never_mixed_with_events(self):
        st = self.state(CLOSED)
        self.event("armed", "11:30", st)
        self.event("off", "12:00", st)
        self.transcript([compaction("11:00"), compaction("11:40")])
        self.assertEqual(self.counts(st), (1, 0, 0, 0))
        self.assertNotIn("legacy", self.run_("shift_counts.py", st).stdout)


class Scripts(Base):
    """What shift-open.sh and shift-close.sh write, and the readers after a real close."""

    def open_(self, state, sid=ID_A, *args):
        return self.sh("shift-open.sh", "--project", "vega", "--shift", sid, "--state", state, *args)

    def test_every_marker_that_goes_leaves_an_event(self):
        st = self.state(f"open {DAY} 10:00", log=["10:00 task-start vega-1 epoch=1"])
        before = int(time.time())
        self.open_(st, ID_A, "--max-hours", "7")
        self.assertEqual(self.sh("shift-close.sh", ID_A).returncode, 1)         # a task is open: no event, the marker stays
        self.assertEqual(len(self.events()), 1)
        self.sh("shift-close.sh", ID_A, "--force")
        armed, off = self.events()
        self.assertTrue(before <= armed.pop("epoch") <= off.pop("epoch") <= time.time())
        self.assertEqual(armed, {"ev": "armed", "state": st, "session": ID_A, "max_hours": 7, "open": "late"})
        self.assertEqual(off, {"ev": "off", "state": st, "session": ID_A, "how": "force"})
        # a resume under a new id; the old marker goes by its own close, by the new one's close, or by the sweep
        ends = lambda: [(e["session"], e["how"]) for e in self.events()[2:]]
        for close, want in (([ID_A], [(ID_A, "close")]), ([ID_B], [(ID_B, "close"), (ID_A, "close")]), (["--stale"], [(ID_A, "stale")])):
            with self.subTest(close):
                os.remove(os.path.join(self.solo, "events.jsonl"))
                with open(st, encoding="utf-8") as f:
                    text = f.read()
                self.write(st, re.sub(r"(?m)^## Status: closed.*$", f"## Status: open {DAY} 10:00", text))
                self.open_(st, ID_A)
                marker = os.path.join(self.solo, f"{ID_A}.active")
                with open(marker, encoding="utf-8") as f:
                    text = re.sub(r"STARTED=\d+", "STARTED=1", f.read())
                self.write(marker, text)
                self.open_(st, ID_B)
                self.assertEqual([e["open"] for e in self.events()], ["late", "resume"])
                self.sh("shift-close.sh", *close)
                self.assertEqual(ends(), want)
                if os.path.exists(os.path.join(self.solo, f"{ID_B}.active")):
                    self.sh("shift-close.sh", ID_B)
        # the state file is gone
        self.write(os.path.join(self.solo, f"{ID_A}.active"), f"SHIFT_ID={ID_A}\nSTATE_FILE=/gone.md\nMAX_HOURS=4\nSTARTED=1\n")
        self.sh("shift-close.sh", ID_A)
        self.assertEqual((self.events()[-1]["state"], self.events()[-1]["how"]), ("/gone.md", "close"))

    def test_armed_by_the_scripts_from_before_the_events(self):
        now = datetime.now()
        st = self.state(f"open {DAY} 10:00", header=["source: intake"], log=["10:00 task-start vega-1 epoch=1", "11:00 task-end vega-1 done ok"])
        self.transcript([compaction("10:30")])
        self.transcript([compaction(now.strftime("%H:%M:%S"), now.strftime("%Y-%m-%d"))], sid=ID_B)
        r = self.open_(st, ID_B)
        self.assertEqual((r.returncode, "no --source" in r.stderr), (0, False))
        self.open_(st, ID_B, "--source", "pm")
        time.sleep(1.1)
        self.assertEqual(self.sh("shift-close.sh", ID_B).returncode, 0)
        self.assertEqual(self.everywhere(st), [(None,) * 4] * 3)
        self.assertEqual((self.last_row()["source"], self.last_row()["shift_window"]), ("intake", None))

    def test_nothing_about_the_events_stops_the_guard(self):
        path, marker = os.path.join(self.solo, "events.jsonl"), os.path.join(self.solo, f"{ID_A}.active")
        good = json.dumps({"ev": "armed", "state": "/x.md", "session": ID_B, "epoch": 1, "max_hours": 4}) + "\n"
        for how in ("no permission", "read only", "a directory"):
            with self.subTest(how):
                st = self.state(f"open {DAY} 10:00")
                self.transcript([])
                if how == "a directory":
                    os.mkdir(path)
                else:
                    self.write(path, good)
                    os.chmod(path, 0 if how == "no permission" else 0o400)
                r = self.open_(st, ID_A, "--source", "intake")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(os.path.exists(marker))
                self.assertIn("WARNING: no event written", r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                os.rmdir(path) if how == "a directory" else os.chmod(path, 0o600)
                self.assertEqual(self.sh("shift-close.sh", ID_A).returncode, 0)
                self.assertEqual(self.last_row()["source"], "intake")
                os.remove(path)

    def test_one_state_file_one_shift(self):
        def files():
            return {str(p): p.read_bytes() for p in Path(self.home).rglob("*") if p.is_file()}
        self.transcript([])
        for args in ((), ("--force",)):
            with self.subTest(args):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                st = self.state(f"open {DAY} 10:00")
                self.open_(st, ID_A, "--source", "intake")
                self.sh("shift-close.sh", ID_A, *args)
                self.state(f"open {DAY} 10:00")                          # the next launch writes the template over it
                before = files()
                for sid in (ID_A, ID_B):
                    r = self.open_(st, sid, "--source", "pm")
                    self.assertEqual(r.returncode, 1)
                    self.assertIn("belongs to a closed shift: a new shift takes a new file name", r.stderr)
                self.assertEqual(files(), before)
                self.assertEqual(self.open_(self.state(f"open {DAY} 10:00", name=ID_A + "-2")).returncode, 0)
                self.sh("shift-close.sh", ID_A)

    def test_a_closed_heading_is_enough(self):
        ended = ["10:00 task-start vega-1 epoch=1", "11:00 task-end vega-1 done ok"]
        for name, events in (("closed before there were events", ()), ("the events say it goes on", (("armed", "10:00", {}),)),
                             ("the sweep ended it, a hand closed it", (("armed", "10:00", {}), ("off", "20:00", {"how": "stale"})))):
            with self.subTest(name):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                st = self.state(CLOSED, log=ended)
                for ev, clock, more in events:
                    self.event(ev, clock, st, **more)
                files = lambda: {str(p): p.read_bytes() for p in Path(self.home).rglob("*") if p.is_file()}
                before = files()
                r = self.open_(st, ID_B, "--source", "pm")
                self.assertEqual((r.returncode, files()), (1, before))
                self.assertIn("belongs to a closed shift: a new shift takes a new file name", r.stderr)
        self.assertEqual(self.open_(self.state(f"open {DAY} 10:00 (was closed by hand)", log=ended), ID_B).returncode, 0)

    def stale(self, state, sid=ID_A, started=1, suffix=""):
        return self.write(os.path.join(self.solo, f"{sid}.active{suffix}"), f"SHIFT_ID={sid}\nSTATE_FILE={state}\nMAX_HOURS=4\nSTARTED={started}\n")

    def rows(self):
        path = os.path.join(self.solo, "runs.jsonl")
        return open(path, encoding="utf-8").read().splitlines() if os.path.exists(path) else []

    def test_two_sweeps_close_a_dead_shift_once(self):
        self.transcript([])
        self.transcript([], sid=ID_B)
        for n, sessions in enumerate([(ID_A,), (ID_A,), (ID_A,), (ID_A, ID_B), (ID_A, ID_B), (ID_B, ID_A), (ID_B, ID_A)]):
            with self.subTest(n=n, sessions=len(sessions)):
                for name in ("events.jsonl", "runs.jsonl"):
                    self.write(os.path.join(self.solo, name), "")
                st = self.state(f"open {DAY} 10:00", log=["10:00 task-start vega-1 epoch=1"])
                for i, sid in enumerate(sessions):                      # the second one resumed the shift, and died too
                    self.event("armed", f"1{i}:00", st, sid)
                    self.stale(st, sid, started=1 + i)
                both = [subprocess.Popen([os.path.join(HERE, "shift-close.sh"), "--stale"], env=self.env, text=True,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
                said = [p.communicate(timeout=60) for p in both]
                with open(st, encoding="utf-8") as f:
                    text = f.read()
                self.assertEqual((len(self.rows()), text.count(" task-end vega-1 "), text.count("- compactions: ")), (1, 1, 1), said)
                self.assertEqual([e for _, e in said], ["", ""])
                self.assertEqual(sum(int(re.search(r"stale markers removed: (\d+)", o).group(1)) for o, _ in said), len(sessions))
                self.assertEqual([f for f in os.listdir(self.solo) if ".active" in f], [])

    def test_a_sweep_that_died_half_way_is_finished_by_the_next(self):
        self.transcript([])
        gone = subprocess.Popen(["true"])
        gone.wait()
        st = self.state(f"open {DAY} 10:00", log=["10:00 task-start vega-1 epoch=1"])
        self.event("armed", "10:00", st)
        mine = self.stale(st, suffix=f".{os.getpid()}")                   # a sweep that is still at work
        self.assertIn("stale markers removed: 0", self.sh("shift-close.sh", "--stale").stdout)
        os.rename(mine, mine.replace(f".{os.getpid()}", f".{gone.pid}"))
        self.assertIn("stale markers removed: 1", self.sh("shift-close.sh", "--stale").stdout)
        self.assertEqual((len(self.rows()), [f for f in os.listdir(self.solo) if ".active" in f]), (1, []))

    def test_a_shift_that_goes_on_can_be_resumed_again(self):
        st = self.state(f"open {DAY} 10:00")
        self.event("armed", int(time.time()) - 3600, st)
        self.write(os.path.join(self.solo, f"{ID_A}.active"), f"SHIFT_ID={ID_A}\nSTATE_FILE={st}\nMAX_HOURS=4\nSTARTED=1\n")
        self.open_(st, ID_B)
        self.assertIn("the shift goes on", self.sh("shift-close.sh", ID_A).stdout)        # the dead session's marker, closed by hand
        self.assertEqual(self.events()[-1]["how"], "close")
        self.assertEqual(self.open_(st, ID_B).returncode, 0)
        self.sh("shift-close.sh", ID_B)
        self.assertEqual(self.open_(st, ID_B).returncode, 1)

    def test_the_row_is_built_after_every_off(self):
        st = self.state(f"open {DAY} 10:00")
        self.transcript([])
        self.transcript([], sid=ID_B)
        self.open_(st)
        self.write(os.path.join(self.solo, f"{ID_A}.active"), f"SHIFT_ID={ID_A}\nSTATE_FILE={st}\nMAX_HOURS=4\nSTARTED=1\n")
        self.open_(st, ID_B)
        tool = self.write(os.path.join(self.home, "spy", "sitecustomize.py"),
                          "import builtins, os, shutil\nreal = builtins.open\ndef spied(f, *a, **k):\n"
                          "    if str(f).endswith('runs.jsonl'): shutil.copyfile(str(f).replace('runs', 'events'), os.environ['SEEN'])\n"
                          "    return real(f, *a, **k)\nbuiltins.open = spied\n")
        seen = os.path.join(self.home, "seen")
        self.sh("shift-close.sh", ID_B, PYTHONPATH=os.path.dirname(tool), SEEN=seen)
        with open(seen, encoding="utf-8") as f:
            self.assertEqual([json.loads(l) for l in f], self.events())
        self.assertEqual(sorted(e["session"] for e in self.events() if e["ev"] == "off"), [ID_A, ID_B])
        self.assertEqual([n for n in os.listdir(self.solo) if n.endswith(".active")], [])

    def test_the_path_of_the_state_file_is_absolute_and_real(self):
        st = self.state(f"open {DAY} 10:00")
        self.transcript([])
        os.symlink(os.path.dirname(st), os.path.join(self.home, "link"))
        for given in (os.path.basename(st), os.path.join(self.home, "link", os.path.basename(st))):
            with self.subTest(given):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                self.state(f"open {DAY} 10:00")
                r = subprocess.run([os.path.join(HERE, "shift-open.sh"), "--project", "vega", "--shift", ID_B, "--state", given, "--budget", "77"],
                                   capture_output=True, text=True, env=self.env, cwd=os.path.dirname(st))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.transcript([], sid=ID_B)
                with open(os.path.join(self.solo, f"{ID_B}.active"), encoding="utf-8") as f:
                    self.assertIn(f"\nSTATE_FILE={st}\n", f.read())
                self.sh("note.sh", st, "task-start", "vega-1")
                tick = subprocess.run([os.path.join(HERE, "tick.sh"), given], capture_output=True, text=True, env=self.env, cwd=os.path.dirname(st))
                self.assertIn("task vega-1: 0 min of 77", tick.stdout)
                self.sh("note.sh", st, "task-end", "vega-1", "done", "ok")
                r = self.sh("shift-close.sh", ID_B)
                self.assertIn("run recorded", r.stdout, r.stderr)
                self.assertEqual([e["state"] for e in self.events()], [st, st])
        # a marker from before this rule
        self.write(os.path.join(self.solo, f"{ID_A}.active"), f"SHIFT_ID={ID_A}\nSTATE_FILE={self.home}/link/{os.path.basename(st)}\nMAX_HOURS=4\nSTARTED=1\n")
        self.sh("shift-close.sh", ID_A)
        self.assertEqual(self.events()[-1]["state"], st)

    def test_the_clock_reads_the_marker_the_open_wrote(self):
        st = self.state("open 2020-01-02 10:00", log=[])
        other = os.path.join(self.home, "elsewhere")
        self.assertEqual(self.sh("shift-open.sh", "--project", "vega", "--shift", ID_A, "--state", st, "--source", "pm", "--budget", "77", SOLO_DIR=other).returncode, 0)
        self.sh("note.sh", st, "task-start", "vega-1")
        tick = self.sh("tick.sh", st, SOLO_DIR=other).stdout
        self.assertIn("task vega-1: 0 min of 77", tick)
        self.assertIn("run: 0 min of 240", tick)

    def test_a_task_never_gets_more_than_the_shift(self):
        now = int(time.time())
        for shift, task, minutes, budget in (("120", "300", 200, 120), ("120", "30", 40, 30), ("240", "", 200, 240), ("60", "x", 61, 60), (None, "300", 200, 120)):
            with self.subTest(shift=shift, task=task):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                st = self.state("open 2020-01-02 10:00", log=[])
                if shift:
                    self.assertEqual(self.open_(st, ID_A, "--source", "pm", "--budget", shift).returncode, 0)
                else:
                    os.remove(os.path.join(self.solo, f"{ID_A}.active"))
                with open(st, "a", encoding="utf-8") as f:
                    f.write(f"- {DAY} 10:00 task-start vega-1 epoch={now - minutes * 60 - 5}\n")
                r = self.sh("tick.sh", st, *([task] if task else []))
                over = minutes >= budget
                self.assertEqual(r.returncode, int(over), r.stdout + r.stderr)
                self.assertIn(f"OVER BUDGET ({budget})" if over else f"{minutes} min of {budget}", r.stdout)

    def test_events_say_nothing_in_the_state_file(self):
        st = self.state(f"open {DAY} 10:00")
        self.open_(st)
        self.sh("shift-close.sh", ID_A)
        with open(st, encoding="utf-8") as f:
            self.assertNotRegex(f.read(), r"guard (armed|off|stale)")

    def test_closed_by_another_session_without_a_resume_line(self):
        st = self.state("open 2020-01-01 10:00")
        self.event("armed", int(time.time()) - 3600, st)
        self.transcript([compaction(datetime.fromtimestamp(time.time() - 1800).strftime("%H:%M:%S"),
                                    datetime.fromtimestamp(time.time() - 1800).strftime("%Y-%m-%d"))])
        self.open_(st, ID_B)
        now = datetime.now()
        self.transcript([compaction(now.strftime("%H:%M:%S"), now.strftime("%Y-%m-%d"), uuid="b")], sid=ID_B)
        time.sleep(1.1)
        self.assertEqual(self.sh("shift-close.sh", ID_B).returncode, 0)
        self.assertEqual(self.everywhere(st), [(2, 0, 0, 0)] * 3)

    def test_an_impossible_time_costs_nothing(self):
        for project, name in (("vega", ID_A), ("lyra", "cccccccc-0000-4000-8000-000000000003")):
            with self.subTest(project):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                st = self.state(f"open {DAY} 10:00")
                bad = self.state(f"open {DAY} 10:00", name=name, project=project)
                self.open_(st)
                with open(bad, "a", encoding="utf-8") as f:
                    f.write(f"- {DAY} 24:05 resume: {ID_A} picked up the shift\n- {DAY} 24:05 task-start vega-1 epoch=5\n- {DAY} 24:06 task-end vega-1 parked no answer\n")
                self.transcript([])
                r = self.sh("shift-close.sh", ID_A)
                self.assertIn("run recorded", r.stdout, r.stderr)
                self.assertEqual(self.everywhere(st), [(0, 0, 0, 0)] * 3)
                self.assertEqual(self.last_row()["incidents_found"], 0)

    def test_a_part_that_cannot_be_computed_is_null(self):
        st = self.state(f"open {DAY} 10:00")
        self.transcript([])
        self.open_(st)
        os.remove(os.path.join(self.solo, "events.jsonl"))
        os.mkdir(os.path.join(self.solo, "events.jsonl"))           # not a file: reading it raises
        r = self.sh("shift-close.sh", ID_A)
        self.assertEqual(r.returncode, 0)
        row = self.last_row()
        self.assertEqual([row[k] for k in (*KEYS, "shift_window", "incidents_found", "coordinator")], [None] * 7)
        self.assertEqual((row["project"], row["shape"]), ("vega", "launch"))
        self.run_("runlog.py", "/no/such/state.md", ID_A)
        self.assertEqual(self.last_row()["project"], None)
        self.assertEqual(self.run_("runlog.py", "--show").returncode, 0)

    def test_concurrent_and_torn_lines(self):
        path = self.write(os.path.join(self.solo, "events.jsonl"), '{"ev": "ar')        # a crash in the middle of a line
        long = "/" + "x" * 3000
        running = [subprocess.Popen([sys.executable, "-c",
                                     "import sys; sys.path.insert(0, sys.argv[1]); import shift_counts as s\n"
                                     "for i in range(200): s.append_event(ev='off', state=sys.argv[2], session=sys.argv[3], epoch=i + 1)",
                                     HERE, long, str(n)], env=self.env) for n in range(6)]
        self.assertEqual([p.wait() for p in running], [0] * 6)
        with open(path, encoding="utf-8") as f:
            lines = [l for l in f.read().split("\n") if l]
        self.assertEqual(len(lines), 1201)
        self.assertEqual(len({(json.loads(l)["session"], json.loads(l)["epoch"]) for l in lines[1:]}), 1200)

    def test_a_close_reads_the_events_once(self):
        st = self.state(f"open {DAY} 10:00")
        self.transcript([])
        self.open_(st)
        tool = self.write(os.path.join(self.home, "count", "sitecustomize.py"),
                          "import builtins, os\nreal = builtins.open\ndef counted(f, *a, **k):\n"
                          "    if str(f).endswith('events.jsonl'): os.write(os.open(os.environ['READS'], os.O_WRONLY | os.O_APPEND | os.O_CREAT), b'x')\n"
                          "    return real(f, *a, **k)\nbuiltins.open = counted\n")
        reads = os.path.join(self.home, "reads")
        r = self.sh("shift-close.sh", ID_A, PYTHONPATH=os.path.dirname(tool), READS=reads)
        self.assertIn("run recorded", r.stdout)
        self.assertEqual(os.path.getsize(reads), 1)


class GuardBlocks(Base):
    def test_coordinator_and_agents_apart(self):
        st = self.state(CLOSED)
        self.transcript([result("10:10", REFUSED), result("09:00", REFUSED)])
        self.transcript([compaction("10:20"), result("10:30", REFUSED), result("10:40", REFUSED.replace("(shift", "(run")),
                         result("12:30", REFUSED)], agent="w1")
        self.transcript([result("10:50", REFUSED)], agent="reviewer")
        self.assertEqual(self.counts(st), (0, 1, 1, 3))

    def test_a_mention_is_not_a_block(self):
        st = self.state(CLOSED)
        self.transcript([
            result("10:10", REFUSED, error=False),                          # a log that quotes one, read with success
            result("10:11", f"Exit code 1\n{REFUSED}"),                     # a failed command that printed one
            result("10:12", f"Exit code 2\n{BLOCKED}"),                     # guard.py run by hand
            {"type": "assistant", "timestamp": at("10:13"), "message": {"content": [{"type": "text", "text": REFUSED}]}},
            result("10:15", REFUSED, kind="api-request-blob"),              # a stored request, not a result
            {"type": "user", "timestamp": at("10:14"), "message": {"content": REFUSED}},
        ])
        self.assertEqual(self.counts(st), (0, 0, 0, 0))

    def test_one_block_recorded_twice(self):
        st = self.state(CLOSED)
        block = result("10:10", REFUSED, call="same")
        stored = result("10:10", REFUSED, call="same", kind="api-request-blob")
        self.transcript([])
        self.transcript([block, stored, {k: v for k, v in stored.items() if k != "timestamp"}], agent="w1")
        self.transcript([block], agent="fork-of-w1")
        self.assertEqual(self.counts(st), (0, 0, 0, 1))


def call(clock, mid, tokens, day=DAY):
    """One API call; its usage line, as Claude Code repeats it per content block."""
    return {"type": "assistant", "timestamp": at(clock, day), "message": {
        "id": mid, "usage": {"input_tokens": tokens, "output_tokens": 0}, "content": []}}


class Tokens(Base):
    def totals(self, state, *ids):
        row = self.run_("runlog.py", state, *ids)
        self.assertEqual(row.returncode, 0, row.stderr)
        with open(os.path.join(self.solo, "runs.jsonl"), encoding="utf-8") as f:
            row = json.loads(f.readlines()[-1])
        retro = json.loads(self.run_(RETRO, "--state", state, "--json", ids[0]).stdout)
        return row, retro["shift_totals"]

    def test_bounded_at_both_ends(self):
        st = self.state(CLOSED)
        self.transcript([call("09:59", "before", 1000), call("10:00", "a", 5000), call("10:01", "a", 7000),
                         call("12:00:30", "b", 2000), call("12:01", "after", 4000)])
        self.transcript([call("09:00", "w0", 9000), call("11:00", "w1", 30000), call("13:00", "w2", 9000)], agent="aw-vega-1-x")
        self.transcript([call("11:30", "r1", 8000), call("11:00", "w1", 30000)], agent="reviewer")     # a fork repeats w1
        self.transcript([call("13:30", "other", 8000)], agent="not-of-this-shift")
        row, retro = self.totals(st, ID_A)
        self.assertEqual(row["coordinator"], {"calls": 2, "weighted_k": 9, "peak_ctx_k": 7})
        self.assertEqual((row["agents"], row["workers_weighted_k"], row["other_agents_weighted_k"], row["worker_peak_ctx_k"]),
                         (2, 30, 8, 30))
        self.assertEqual(retro["calls"], 4)

    def test_every_session_of_a_resumed_shift(self):
        st = self.state(CLOSED)
        self.event("armed", "10:00", st)
        self.event("armed", "11:00", st, ID_B)
        self.event("off", "12:00", st, ID_B)
        self.transcript([call("10:30", "a", 5000), call("11:30", "old-session-went-on", 1000)])
        self.transcript([call("10:45", "before-it-took-over", 1000), call("11:30", "b", 3000)], sid=ID_B)
        self.transcript([call("11:40", "w", 20000)], sid=ID_B, agent="aw-vega-1-x")
        for closer in (ID_A, ID_B):
            row, retro = self.totals(st, closer)
            self.assertEqual(row["coordinator"], {"calls": 2, "weighted_k": 8, "peak_ctx_k": 5})
            self.assertEqual(row["workers_weighted_k"], 20)
            self.assertEqual(retro["calls"], 3)


    def test_a_worker_nobody_named_is_still_a_worker(self):
        st = self.state(CLOSED, log=["10:00 task-start vega-1 epoch=" + str(epoch_of("10:00")), "10:20 task-end vega-1 done ok"])
        prompt = {"type": "user", "timestamp": at("10:01"), "message": {"role": "user", "content": "Task: vega-1\nState file: /x\nShift id: y"}}
        quoted = {"type": "user", "timestamp": at("10:02"), "message": {"role": "user", "content": "a talk of Task: vega-9"}}
        metas = {"a11": {"agentType": "solo-worker"}, "a22": {"agentType": "diff-reviewer", "parentAgentId": "a11"}, "a33": {"agentType": "other"}}
        for agent, records in (("a11", [quoted, prompt, call("11:00", "w", 30000)]), ("a22", [call("11:10", "r", 8000)]), ("a33", [prompt, call("11:20", "o", 1000)])):
            file = self.transcript(records, agent=agent)
            self.write(file[:-len(".jsonl")] + ".meta.json", json.dumps(metas[agent]))
        self.transcript([call("10:10", "c", 5000)])
        self.run_("runlog.py", st, ID_A)
        row = self.last_row()
        self.assertEqual((row["agents"], row["workers_weighted_k"], row["other_agents_weighted_k"], row["worker_peak_ctx_k"]), (3, 30, 9, 30))
        tasks = json.loads(self.run_(RETRO, "--state", st, "--json").stdout)["tasks"]
        self.assertEqual([(t["id"][:8], t["calls"]) for t in tasks], [("vega-1", 3), ("(outside", 1)])

    def minutes(self, progress, log):
        """(the row's, the retro's) minutes of each task, in the order of the two outputs."""
        st = self.state(CLOSED, log=log)
        with open(st, encoding="utf-8") as f:
            text = f.read()
        self.write(st, text.replace("## Progress\n", "## Progress\n" + "".join(f"- {line}\n" for line in progress)))
        self.assertEqual(self.run_("runlog.py", st, ID_A).returncode, 0)
        retro = json.loads(self.run_(RETRO, "--state", st, "--json").stdout)["tasks"]
        return [(t["id"], t["min"]) for t in self.last_row()["tasks"]], [(t["id"], t["minutes"]) for t in retro]

    def test_minutes_come_from_the_stamps_whatever_progress_says(self):
        self.transcript([])
        # a task-end has no seconds and counts as the middle of its minute
        log = [f"10:00 task-start vega-1 epoch={epoch_of('10:00') + 30}", "10:45 task-end vega-1 done ok"]
        for said in ("90 min", "45", "task vega-1: 7 min of 120", "parked: a 10 min run"):
            with self.subTest(said):
                row, retro = self.minutes([f"vega-1 · done · b@1 · from main · {said} · runtime off"], log)
                self.assertEqual((row, retro), ([("vega-1", 45)],) * 2)

    def test_minutes_of_a_task_picked_up_again_add_up(self):
        self.transcript([])
        start = lambda clock: f"{clock} task-start vega-1 epoch={epoch_of(clock) + 30}"
        row, retro = self.minutes(["vega-1 · parked: x · 1 min", "vega-1 · done · 2 min"],
                                  [start("10:00"), "10:10 task-end vega-1 parked x", start("11:00"), "11:05 task-end vega-1 done ok"])
        self.assertEqual((row, retro), ([("vega-1", 15)], [("vega-1", 10), ("vega-1", 5)]))

    def test_a_pause_is_not_work(self):
        self.transcript([])
        start = lambda stamp: f"{stamp} task-start vega-1 epoch={epoch_of(stamp) + 30}"
        row, retro = self.minutes(["vega-1 · done"], [start(f"{DAY} 23:00"), start("2020-01-03 08:00"), "2020-01-03 08:20 task-end vega-1 done ok"])
        self.assertEqual((row, retro), ([("vega-1", 20)],) * 2)

    def test_a_sweep_ends_the_work_where_the_log_does(self):
        self.transcript([])
        begun = f"10:00 task-start vega-1 epoch={epoch_of('10:00') + 30}"
        swept = "22:00 task-end vega-1 parked shift-close --force"
        for name, between, want in (("a gate", ["10:25 gate vega-1 exit 0 12 tests"], 25), ("a proof names no task", ["10:25 gate vega-1 exit 0", "10:31 gate-proof 1 app jest"], 31),
                                    ("a line that begins with it", ["10:20 vega-1: shots taken"], 20), ("only the start", [], 0), ("not its own", ["10:10 gate vega-1 exit 0", "10:40 gate vega-10 exit 0", "11:00 resume: x picked up the shift"], 10)):
            with self.subTest(name):
                row, retro = self.minutes(["vega-1 · parked: x"], [begun, *between, swept])
                self.assertEqual((row, retro), ([("vega-1", want)],) * 2)
        again = [f"12:00 task-start vega-1 epoch={epoch_of('12:00') + 30}", "12:05 task-end vega-1 done ok"]
        row, _ = self.minutes(["vega-1 · done"], [begun, "10:25 gate vega-1 exit 0", swept.replace("22:00", "11:55"), *again])
        self.assertEqual(row, [("vega-1", 30)])

    def test_the_clock_starts_where_the_minutes_do(self):
        import runlog
        now = int(time.time())
        st = self.state(f"open {DAY} 10:00", log=[f"10:00 task-start vega-1 epoch={now - 9000}", f"10:00 task-start vega-1 epoch={now - 605}"])
        self.assertIn("task vega-1: 10 min of", self.sh("tick.sh", st).stdout)
        with open(st, encoding="utf-8") as f:
            self.assertEqual(runlog.task_times(f.read())[0]["start"], now - 605)

    def test_each_stretch_has_its_own_numbers(self):
        start = lambda clock: f"{clock} task-start vega-1 epoch={epoch_of(clock)}"
        st = self.state(f"closed {DAY} 15:00 (opened {DAY} 09:00)", log=[start("10:00"), "10:10 task-end vega-1 parked x", start("11:00"), start("12:00"), "12:20 task-end vega-1 done ok"])
        self.event("armed", "09:00", st)
        self.event("off", "15:00", st)
        self.transcript([call("10:05", "a", 1), call("11:05", "b", 2), call("12:05", "c", 4), call("13:00", "d", 100)])
        prompt = {"type": "user", "timestamp": at("10:00"), "message": {"role": "user", "content": "Task: vega-1\nState file: x"}}
        file = self.transcript([prompt, call("10:06", "e", 8), call("10:40", "f", 16), call("12:06", "g", 32), call("13:30", "h", 64),
                                compaction("10:07"), compaction("11:10"), compaction("12:15")], agent="aw-vega-1-x")
        self.write(file[:-len(".jsonl")] + ".meta.json", json.dumps({"agentType": "solo-worker"}))
        out = json.loads(self.run_(RETRO, "--state", st, "--json").stdout)
        # a worker's call outside every stretch goes to the one before it
        self.assertEqual([(t["id"][:8], t["calls"], t["compactions_inside"]) for t in out["tasks"]],
                         [("vega-1", 3, [7]), ("vega-1", 4, [10, 15]), ("(outside", 1, [])])
        self.assertEqual([c["where"] for c in out["compactions"]], ["inside vega-1 at +7 min", "inside vega-1 at +10 min", "inside vega-1 at +15 min"])
        for key in ("calls", "cache_read", "cache_write", "output"):
            self.assertEqual(sum(t[key] for t in out["tasks"]), out["shift_totals"][key], key)

    def test_how_a_task_ended_is_a_word(self):
        words = {"worker_lost": "WORKER-LOST", "review_missing": "REVIEW-MISSING", "user_stop": "USER-STOP"}
        for key, word in words.items():
            for said, n in ((f"{word} no answer", 1), (f"{word}: no answer", 1), (f"{word}, no answer", 1), (f"({word})", 1), (f"green;{word}.", 1),
                            (f"NOT-{word}", 0), (f"{word}S", 0), ("ok", 0)):
                with self.subTest(said):
                    st = self.state(CLOSED, log=["10:00 task-start vega-1 epoch=1", f"11:00 task-end vega-1 parked {said}", f"11:01 gate vega-1 {word}: no end"])
                    self.run_("runlog.py", st, ID_A)
                    self.assertEqual({k: self.last_row()[k] for k in words}, {**dict.fromkeys(words, 0), key: n})

    def test_minutes_nobody_stamped_are_unknown(self):
        row, _ = self.minutes(["vega-1 · done · 9 min", "vega-2 · untouched: removed · 3 min", "vega-3 · done · 4 min"],
                              ["10:00 task-start vega-1 epoch=1", f"10:00 task-start vega-3 epoch={epoch_of('10:00') + 30}", "10:00 task-end vega-3 done ok"])
        self.assertEqual(row, [("vega-1", None), ("vega-2", None), ("vega-3", 0)])

    def test_the_clock_and_the_close_are_read_from_what_happened(self):
        st = self.state(CLOSED, log=self.TASK)
        self.event("armed", "10:00", st)
        self.event("off", "12:00", st)
        out = lambda time_, text: {"type": "user", "timestamp": at(time_), "message": {"content": [{"type": "tool_result", "tool_use_id": "t" + time_, "content": text}]}}
        with open(os.path.join(HERE, "tick.sh"), encoding="utf-8") as f:
            source = f.read()
        self.transcript([call("10:30", "a", 5000), out("10:31", source), out("10:32", "TASK vega-1: 121 min - OVER BUDGET (120); commit what is green"),
                         call("12:00:00", "the close, in the second the event names", 10)])
        p = json.loads(self.run_(RETRO, "--state", st, "--json").stdout)["procedure"]
        self.assertEqual((p["over_budget_ticks"], p["shift_close_called"]), (1, True))

    TASK = ["10:00 task-start vega-1 epoch=" + str(epoch_of("10:00")), "11:00 task-end vega-1 done ok"]

    def test_an_unknown_number_is_never_zero(self):
        late = self.state(CLOSED, log=self.TASK)
        self.event("armed", "10:00", late, open="late")
        self.event("off", "12:00", late)
        self.transcript([call("10:30", "a", 5000), compaction("10:40"), result("10:50", REFUSED)])
        gone = self.state(CLOSED, name=ID_B, log=self.TASK)             # a known window, no transcript
        for st in (late, gone):
            with self.subTest(st):
                r = self.run_(RETRO, "--state", st, "--json")
                out = json.loads(r.stdout)
                [task] = out["tasks"]
                self.assertEqual({k: v for k, v in task.items() if v is not None}, {"id": "vega-1", "outcome": "done", "detail": "ok", "minutes": 60})
                self.assertEqual(set(out["shift_totals"].values()) | set(out["counts"].values()), {None})
                self.assertEqual(out["compactions"], None)
                self.assertEqual({k: v for k, v in out["procedure"].items() if v is not None},
                                 {"tasks_started": 1, "tasks_with_end_line": 1, "incidents_written": 0, "state_status": CLOSED})
                text = self.run_(RETRO, "--state", st).stdout
                self.assertIn("| vega-1 | 60 | done ok | ? | ? | ? | ? | ? | ? |\n", text)
                self.assertIn("calls ? · wall ? min (unknown) · avg context ? · cache read ? · cache write ? · output ? · ~$?\n", text)
                self.assertIn("## Compactions\n- coordinator ?, agents ?\n", text)
                self.assertIn("- guard blocks: coordinator ?, agents ? · over-budget ticks ? · shift-close called: ?", text)
                self.assertIn("journal writes ? (by the close 0 of ? incidents, by hand ?)", text)

    def test_one_transcript_is_not_a_shift_of_two_sessions(self):
        st = self.state(CLOSED, log=self.TASK)
        file = self.transcript([compaction("10:30")])
        self.transcript([compaction("11:30")], sid=ID_B)
        self.event("armed", "10:00", st)
        self.event("armed", "10:20", st)                                # the same session: one file is enough
        self.event("off", "12:00", st)
        self.assertIn("coordinator 1, agents 0", self.run_(RETRO, "--state", st, "--transcript", file).stdout)
        self.write(os.path.join(self.solo, "events.jsonl"), "")
        self.event("armed", "10:00", st)
        self.event("armed", "11:00", st, ID_B)
        self.event("off", "12:00", st, ID_B)
        for more in ((), ("--json",)):
            r = self.run_(RETRO, "--state", st, "--transcript", file, *more)
            self.assertEqual((r.returncode, r.stdout), (1, ""))
            self.assertIn("ran in several sessions", r.stderr)


class QueueMessage(Base):
    """What the user is told about the queue stands in the state file, or nothing starts."""

    def open_(self, state, sid=ID_A):
        return self.sh("shift-open.sh", "--project", "vega", "--shift", sid, "--state", state, "--source", "pm")

    def message(self, state, text, *args):
        return subprocess.run([os.path.join(HERE, "state.py"), state, "message", *args], capture_output=True, text=True, env=self.env, input=text)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_no_message_no_shift(self):
        empty = self.state(f"open {DAY} 10:00", name="empty", message=("", "  "))
        for st in (self.state(f"open {DAY} 10:00", message=()), empty, os.path.join(self.home, "not-there.md")):
            with self.subTest(st):
                before = self.read(st) if os.path.exists(st) else None
                r = self.open_(st)
                self.assertEqual((r.returncode, r.stdout), (1, ""))
                self.assertRegex(r.stderr, r"\Ashift-open: nothing opened - \S+ has no queue message: [^\n]*state\.py[^\n]*\n\Z")
                self.assertEqual(os.listdir(self.solo), [])
                self.assertEqual(self.read(st) if os.path.exists(st) else None, before)

    def test_written_printed_and_then_it_opens(self):
        st = self.state(f"open {DAY} 10:00", message=())
        r = self.message(st, "\nvega-1: a title, one line of scope\n\n## Flags\nruntime: off\tmodel: opus\n\n")
        said = "vega-1: a title, one line of scope\n\nFlags\nruntime: off model: opus\n"
        self.assertEqual((r.returncode, r.stdout), (0, said), r.stderr)
        self.assertRegex(r.stderr, r"NOT SENT YET: the user sees no tool output.*ends the turn")
        self.assertIn(f"## Queue\nvega-1 · a title · todo\n\n## Message\n{said}\n## Progress\n", self.read(st))
        self.assertEqual(self.open_(st).returncode, 0)
        self.assertIn("\nruntime: off model", self.read(st))

    def test_said_again_it_replaces_the_first(self):
        st = self.state(f"open {DAY} 10:00", message=())
        self.message(st, "the first\n")
        once = self.read(st)
        self.message(st, "the second\nof two lines\n")
        self.assertEqual(self.read(st), once.replace("the first", "the second\nof two lines"))

    def test_nothing_said_is_refused(self):
        st = self.state(f"open {DAY} 10:00")
        before = self.read(st)
        for text, args in (("", ()), (" \n\n", ()), ("x", ("as an argument",))):
            r = self.message(st, text, *args)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("message", r.stderr)
        self.assertEqual(self.read(st), before)

    def test_a_resume_needs_none(self):
        for name, log, armed in (("known to the events", (), True), ("from before the events", ["10:00 task-start vega-1 epoch=1"], False)):
            with self.subTest(name):
                self.write(os.path.join(self.solo, "events.jsonl"), "")
                st = self.state(f"open {DAY} 10:00", message=(), log=log)
                if armed:
                    self.event("armed", int(time.time()) - 60, st)
                r = self.open_(st, ID_B)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_row_reads_nothing_out_of_it(self):
        st = self.state(f"open {DAY} 10:00", message=("- vega-9 · done · 7 min", "runtime: web", "flags: --push"), header=["runtime: off"])
        self.transcript([])
        self.open_(st)
        self.sh("shift-close.sh", ID_A)
        row = self.last_row()
        self.assertEqual((row["tasks"], row["runtime"], row["flags"]), ([], "off", ""))


class Source(Base):
    def open_(self, state, *args):
        return subprocess.run([os.path.join(HERE, "shift-open.sh"), "--project", "vega", "--shift", ID_A, "--state", state,
                               *args], capture_output=True, text=True, env=self.env)

    def line(self, state):
        with open(state, encoding="utf-8") as f:
            return [l.strip() for l in f if l.startswith("source:")]

    def recorded(self, state):
        self.assertEqual(self.run_("runlog.py", state, ID_A).returncode, 0)
        with open(os.path.join(self.solo, "runs.jsonl"), encoding="utf-8") as f:
            return json.loads(f.readlines()[-1])["source"]

    def task(self, tid, text=""):
        self.write(os.path.join(self.pm, "vega", f"{tid}-some-title.md"), f"---\nid: {tid}\n---\n{text}\n")

    def fresh(self):
        """As if the state file had never been armed."""
        if os.path.exists(os.path.join(self.solo, "events.jsonl")):
            os.remove(os.path.join(self.solo, "events.jsonl"))

    def test_each_value_reaches_the_run_log(self):
        for value in ("solo-prep", "conversation", "pm", "intake", "mixed"):
            with self.subTest(value):
                self.fresh()
                st = self.state(f"open {DAY} 10:00", header=["source: <solo-prep | conversation | pm | intake | mixed>   (a note)"])
                self.assertEqual(self.recorded(st), "unknown")      # the template's placeholder is no value
                r = self.open_(st, "--source", value)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.line(st), [f"source: {value}"])
                self.assertEqual(self.recorded(st), value)

    def test_no_flag_is_unknown_whatever_the_file_says(self):
        for header in ([], ["source: mixed"], ["source: mixed", "source: pm"]):
            with self.subTest(header):
                self.fresh()
                st = self.state(f"open {DAY} 10:00", header=header)
                r = self.open_(st)
                self.assertEqual(r.returncode, 0)
                self.assertIn("no --source", r.stderr)
                self.open_(st, "--source", "pm")                    # a resume, too late for it
                self.assertEqual(self.line(st), ["source: unknown"])
                self.assertEqual(self.recorded(st), "unknown")

    def test_a_resume_keeps_it(self):
        st = self.state(f"open {DAY} 10:00")
        self.open_(st, "--source", "intake")
        self.assertEqual(self.open_(st, "--source", "pm").returncode, 0)
        self.assertEqual(self.open_(st).stderr.count("no --source"), 0)
        self.assertEqual(self.line(st), ["source: intake"])

    def test_the_flag_beats_a_line_filled_in_before_the_open(self):
        self.task("vega-1", MARK)
        for filled in ("source: pm", "source: pm (ready ids)", "source: mixed"):
            for flag, want in (("pm", "solo-prep"), ("intake", "intake")):
                with self.subTest(filled=filled, flag=flag):
                    self.fresh()
                    st = self.state(f"open {DAY} 10:00", header=[filled])
                    self.open_(st, "--source", flag)
                    self.assertEqual(self.line(st), [f"source: {want}"])
                    self.assertEqual(self.recorded(st), want)

    def test_the_template_leaves_it_to_the_script(self):
        self.task("vega-1", MARK)
        with open(os.path.join(HERE, "..", "templates", "state.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotRegex(text, r"(?m)^source:")
        st = self.write(os.path.join(self.pm, "vega", ".shift", f"{DAY}-{ID_A}.md"), text.replace("<task-id> ·", "vega-1 ·", 1))
        self.assertEqual(self.open_(st, "--source", "pm").returncode, 1)        # the template is no message
        subprocess.run([os.path.join(HERE, "state.py"), st, "message"], input="vega-1: a title", text=True, capture_output=True, env=self.env)
        self.open_(st, "--source", "pm")
        self.assertEqual(self.line(st), ["source: solo-prep"])
        self.assertEqual(self.recorded(st), "solo-prep")

    def test_wrong_value_opens_nothing(self):
        r = self.open_(self.state(f"open {DAY} 10:00"), "--source", "slack")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.listdir(self.solo), [])

    def test_solo_prep_tracker_is_recognised(self):
        self.task("vega-1", MARK)
        self.task("vega-1-1")                                       # its name starts with vega-1 too
        st = self.state(f"open {DAY} 10:00")
        self.open_(st, "--source", "pm")
        self.assertEqual(self.line(st), ["source: solo-prep"])
        for queue in (("vega-1", "vega-1-1"), ("vega-1-1",)):       # one unprepared task is enough
            self.fresh()
            st = self.state(f"open {DAY} 10:00", queue=queue)
            self.open_(st, "--source", "pm")
            self.assertEqual(self.line(st), ["source: pm"])


class RunLogAndRetro(Base):
    def test_close_log_and_retro_agree(self):
        st = self.state(f"open {DAY} 10:00", header=["source: pm", "flags: --max-hours 9"],
                        log=["10:00 task-start vega-1 epoch=" + str(int(datetime(2020, 1, 2, 10).timestamp())),
                             "11:00 task-end vega-1 done ok"])
        self.transcript([compaction("09:00"), compaction("10:30"), result("10:31", REFUSED)])
        self.transcript([compaction("10:40"), compaction("10:50"), result("10:41", REFUSED), result("10:42", REFUSED),
                         result("10:43", REFUSED)], agent="w1")
        self.write(os.path.join(self.solo, f"{ID_A}.active"), f"SHIFT_ID={ID_A}\nSTATE_FILE={st}\nMAX_HOURS=9\nSTARTED=1\n")
        self.event("armed", "10:00", st, max_hours=9)
        r = subprocess.run([os.path.join(HERE, "shift-close.sh"), "--stale"], capture_output=True, text=True, env=self.env)
        self.assertIn("stale markers removed: 1", r.stdout, r.stderr)
        with open(st, encoding="utf-8") as f:
            self.assertIn("- compactions: 1 in the coordinator, 2 in its agents; guard blocks: 1 in the coordinator, 3 in its agents",
                          f.read())
        with open(os.path.join(self.solo, "runs.jsonl"), encoding="utf-8") as f:
            row = json.loads(f.read())
        keys = ("compactions_coordinator", "compactions_agents", "guard_blocks_coordinator", "guard_blocks_agents")
        self.assertEqual([row[k] for k in keys], [1, 2, 1, 3])
        self.assertIn("blocks 1+3 compactions 1+2", self.run_("runlog.py", "--show").stdout)
        retro = json.loads(self.run_(RETRO, ID_A, "--json").stdout)
        self.assertEqual([retro["counts"][k] for k in keys], [1, 2, 1, 3])
        self.assertEqual(retro["tasks"][0]["compactions_inside"], [30, 40, 50])
        text = self.run_(RETRO, ID_A).stdout
        self.assertIn("- coordinator 1, agents 2\n", text)
        self.assertIn("guard blocks: coordinator 1, agents 3", text)

    def test_show_mixes_old_and_new_rows(self):
        old = {"ts": "2029-01-01T00:00:00", "shift": "old", "project": "vega", "mode": "auto", "done": 1, "parked": 0,
               "untouched": 0, "worker_lost": 0, "review_missing": 0, "guard_blocks": 0,
               "compactions": "- compactions.sh: 6 in the coordinator, 0 in 13 worker/agent transcript(s) (transcript)"}
        log = self.write(os.path.join(self.solo, "runs.jsonl"), json.dumps(old) + "\n")
        st = self.state(CLOSED, header=["source: intake"])
        self.transcript([compaction("11:00")])
        self.run_("runlog.py", st, ID_A)
        os.remove(os.path.join(self.home, ".claude", "projects", "-x", f"{ID_A}.jsonl"))
        self.run_("runlog.py", st, ID_A)                            # no transcript: null, not 0
        with open(log, encoding="utf-8") as f:
            self.assertEqual(f.readline(), json.dumps(old) + "\n")
        r = self.run_("runlog.py", "--show")
        rows = r.stdout.splitlines()
        self.assertEqual(len(rows), 3, r.stderr)
        for row, want in zip(rows, ("blocks ? compactions ?", "blocks 0+0 compactions 1+0", "blocks ? compactions ?")):
            self.assertIn(want, row)
        self.assertRegex(rows[0], r"auto +\? +done 1")
        self.assertRegex(rows[1], r"auto +intake +done 0")


if __name__ == "__main__":
    unittest.main()
