#!/usr/bin/env python3
"""Tests for shift_counts.py, the queue's source and what the run log and the
retro make of both. Run: python3 test_shift_counts.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.realpath(__file__))
RETRO = os.path.join(HERE, "..", "..", "solo-retro", "scripts", "retro.py")
ID_A = "aaaaaaaa-0000-4000-8000-000000000001"
ID_B = "bbbbbbbb-0000-4000-8000-000000000002"
DAY = "2030-01-02"
BLOCKED = "solo guard (shift x): BLOCKED - git push is off for this shift: `git push`. "
REFUSED = "PreToolUse:Bash hook error: [[ -f guard.py ] || exit 0; python3 guard.py]: " + BLOCKED
MARK = "<!-- solo-prep:shared:start -->"


def at(clock, day=DAY):
    """A transcript timestamp (UTC) for a local wall clock time."""
    fmt = "%Y-%m-%d %H:%M:%S" if clock.count(":") == 2 else "%Y-%m-%d %H:%M"
    return datetime.strptime(f"{day} {clock}", fmt).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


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

    def state(self, status, name=ID_A, log=(), header=(), queue=("vega-1",), project="vega"):
        body = ["# solo x", "", f"## Status: {status}", "project: vega · repo: /x · base: main@1", "workers: subagents",
                *header, "mode: auto", "", "## Queue", *(f"{q} · a title · todo" for q in queue), "", "## Progress", "",
                "## Compactions noticed", "", "## Log", *(f"- {DAY} {line}" for line in log)]
        return self.write(os.path.join(self.pm, project, ".shift", f"{DAY}-{name}.md"), "\n".join(body) + "\n")

    def run_(self, script, *args, **env):
        return subprocess.run([sys.executable, os.path.join(HERE, script), *args], capture_output=True, text=True,
                              env=dict(self.env, **env))

    def counts(self, state):
        """(compactions coordinator, agents, guard blocks coordinator, agents)"""
        r = self.run_("shift_counts.py", state, "--json")
        return tuple(json.loads(r.stdout).values())


CLOSED = f"closed {DAY} 12:00 (opened {DAY} 10:00)"


class Window(Base):
    def test_only_inside_the_window(self):
        st = self.state(CLOSED)
        self.state(f"open {DAY} 11:30", name=ID_B)                  # another session's shift cuts nothing
        self.transcript([compaction("09:59:59"), compaction("10:00:00"), compaction("11:00"), compaction("12:00:59"),
                         compaction("12:01:00"), compaction("11:00", day="2030-01-03")])
        self.assertEqual(self.counts(st), (3, 0, 0, 0))

    def test_second_shift_of_one_session(self):
        first = self.state(f"closed {DAY} 11:00 (opened {DAY} 10:00)")
        # opened in the minute the first one closed: nothing may count twice
        second = self.state(f"closed {DAY} 12:00 (opened {DAY} 11:00)", name=f"{ID_A}-2", project="lyra")
        self.transcript([compaction("10:30"), compaction("11:00:20"), compaction("11:30"), compaction("11:40")])
        self.assertEqual(self.counts(first), (1, 0, 0, 0))
        self.assertEqual(self.counts(second), (3, 0, 0, 0))

    def test_no_close_stamp(self):
        flags = ["flags: --max-hours 1"]
        self.transcript([compaction("10:30"), compaction("12:59"), compaction("13:30")])
        st = self.state(f"open {DAY} 10:00", header=flags)
        self.assertEqual(self.counts(st), (2, 0, 0, 0))             # 1 h + the 2 h of a stale marker
        self.state(f"open {DAY} 12:00", name=f"{ID_A}-2")
        self.assertEqual(self.counts(st), (1, 0, 0, 0))             # the next shift ends it earlier
        os.remove(os.path.join(os.path.dirname(st), f"{DAY}-{ID_A}-2.md"))
        st = self.state(f"open {DAY} 10:00", header=flags, log=[f"12:00 resume: {ID_A} picked up the shift"])
        self.assertEqual(self.counts(st), (3, 0, 0, 0))             # a resume restarts the clock

    def test_stamps_from_the_log(self):
        self.transcript([compaction("09:00"), compaction("10:30"), compaction("12:30")])
        st = self.state("open", log=["10:00 shift opened, queue vega-1", "12:00 shift closed: 1 done"])
        self.assertEqual(self.counts(st), (1, 0, 0, 0))

    def test_resumed_under_a_new_session(self):
        st = self.state(CLOSED, log=["10:00 task-start vega-1 epoch=1", f"11:00 resume: {ID_B} picked up the shift"])
        self.transcript([compaction("10:30"), compaction("11:30", uuid="old-session-went-on")])
        self.transcript([compaction("10:40", uuid="before-it-took-over"), compaction("11:40"), compaction("11:50")], sid=ID_B)
        self.assertEqual(self.counts(st), (3, 0, 0, 0))

    def test_resumed_after_another_shift_of_the_session(self):
        self.transcript([compaction("10:30"), compaction("12:10"), compaction("12:40"), compaction("13:30"), compaction("14:00"),
                         result("14:10", REFUSED)])
        for line in (f"13:00 resume: {ID_A} picked up the shift", f"13:00 guard armed: {ID_A}"):
            for second in (f"closed {DAY} 12:30 (opened {DAY} 12:00)", f"open {DAY} 12:00"):
                with self.subTest(line=line, second=second):
                    st = self.state(f"closed {DAY} 15:00 (opened {DAY} 10:00)", log=["10:00 shift opened", line])
                    other = self.state(second, name=f"{ID_A}-2", project="lyra")
                    self.assertEqual(self.counts(st), (3, 0, 1, 0))
                    # left open, it ends where the session went back to the first
                    self.assertEqual(self.counts(other), (1 if "closed" in second else 2, 0, 0, 0))

    def test_a_session_takes_over_another_ones_shift(self):
        taken = self.state(f"closed {DAY} 15:00 (opened {DAY} 10:00)", log=["10:00 shift opened", f"13:00 guard armed: {ID_B}"])
        own = self.state(f"open {DAY} 12:00", name=ID_B, project="lyra")
        self.transcript([compaction("10:30")])
        self.transcript([compaction("12:30", uuid="own"), compaction("13:30", uuid="taken")], sid=ID_B)
        self.assertEqual(self.counts(taken), (2, 0, 0, 0))
        self.assertEqual(self.counts(own), (1, 0, 0, 0))

    def test_a_missing_stamp_is_unknown(self):
        self.transcript([compaction("10:30"), compaction("11:30")])
        self.transcript([compaction("11:40")], sid=ID_B)
        self.assertEqual(self.counts(self.state(CLOSED, log=[f"10:00 guard armed: {ID_A}", f"12:00 guard off: {ID_A} closed the shift"])),
                         (2, 0, 0, 0))
        for why, log in (("closed by a session never armed", [f"12:00 guard off: {ID_B} closed the shift"]),
                         ("closed by one that was not armed last", [f"11:00 guard armed: {ID_B}", f"12:00 guard off: {ID_A} closed the shift"]),
                         ("armed again after the close", [f"12:30 guard armed: {ID_A}"])):
            with self.subTest(why):
                self.assertEqual(self.counts(self.state(CLOSED, log=log)), (None,) * 4)
        st = self.state(CLOSED)
        self.state(f"closed {DAY} 11:20 (opened {DAY} 11:00)", name=f"{ID_A}-2")
        self.assertEqual(self.counts(st), (None,) * 4)              # closed after another shift, never armed again

    def test_unknown_is_never_zero(self):
        none = (None,) * 4
        self.assertEqual(self.counts(self.state(CLOSED)), none)     # no transcript
        self.transcript([compaction("11:00")])
        self.assertEqual(self.counts(self.state("open")), none)     # no stamp anywhere
        self.assertEqual(self.run_("shift_counts.py", self.state("open")).returncode, 2)

    def test_every_config_dir_once(self):
        st = self.state(CLOSED)
        self.transcript([compaction("11:00")], config=".claude-work")
        os.symlink(os.path.join(self.home, ".claude-work", "projects"), os.path.join(self.home, ".claude", "projects"))
        self.assertEqual(self.counts(st), (1, 0, 0, 0))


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
        st = self.state(CLOSED, log=[f"11:00 resume: {ID_B} picked up the shift"])
        self.transcript([call("10:30", "a", 5000), call("11:30", "old-session-went-on", 1000)])
        self.transcript([call("10:45", "before-it-took-over", 1000), call("11:30", "b", 3000)], sid=ID_B)
        self.transcript([call("11:40", "w", 20000)], sid=ID_B, agent="aw-vega-1-x")
        for closer in (ID_A, ID_B):
            row, retro = self.totals(st, closer)
            self.assertEqual(row["coordinator"], {"calls": 2, "weighted_k": 8, "peak_ctx_k": 5})
            self.assertEqual(row["workers_weighted_k"], 20)
            self.assertEqual(retro["calls"], 3)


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

    def test_each_value_reaches_the_run_log(self):
        for value in ("solo-prep", "conversation", "pm", "intake", "mixed"):
            with self.subTest(value):
                st = self.state(CLOSED, header=["source: <solo-prep | conversation | pm | intake | mixed>   (a note)"])
                self.assertEqual(self.recorded(st), "unknown")      # the template's placeholder is no value
                r = self.open_(st, "--source", value)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.line(st), [f"source: {value}"])
                self.assertEqual(self.recorded(st), value)

    def test_missing_line_is_unknown(self):
        st = self.state(CLOSED)
        r = self.open_(st)
        self.assertEqual(r.returncode, 0)
        self.assertIn("no --source", r.stderr)
        self.assertEqual(self.recorded(st), "unknown")
        self.open_(st, "--source", "intake")                        # a file written before the line existed
        self.assertEqual(self.recorded(st), "intake")

    def test_a_resume_keeps_it(self):
        st = self.state(CLOSED)
        self.open_(st, "--source", "intake")
        self.assertEqual(self.open_(st, "--source", "pm").returncode, 0)
        self.assertEqual(self.open_(st).stderr.count("no --source"), 0)
        self.assertEqual(self.line(st), ["source: intake"])

    def test_the_flag_beats_a_line_filled_in_before_the_open(self):
        self.task("vega-1", MARK)
        for filled in ("source: pm", "source: pm (ready ids)", "source: mixed"):
            for flag, want in (("pm", "solo-prep"), ("intake", "intake")):
                with self.subTest(filled=filled, flag=flag):
                    st = self.state(CLOSED, header=[filled])
                    self.open_(st, "--source", flag)
                    self.assertEqual(self.line(st), [f"source: {want}"])
                    self.assertEqual(self.recorded(st), want)

    def test_the_template_leaves_it_to_the_script(self):
        self.task("vega-1", MARK)
        with open(os.path.join(HERE, "..", "templates", "state.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotRegex(text, r"(?m)^source:")
        st = self.write(os.path.join(self.pm, "vega", ".shift", f"{DAY}-{ID_A}.md"), text.replace("<task-id> ·", "vega-1 ·", 1))
        self.open_(st, "--source", "pm")
        self.assertEqual(self.line(st), ["source: solo-prep"])
        self.assertEqual(self.recorded(st), "solo-prep")

    def test_wrong_value_opens_nothing(self):
        r = self.open_(self.state(CLOSED), "--source", "slack")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.listdir(self.solo), [])

    def test_solo_prep_tracker_is_recognised(self):
        self.task("vega-1", MARK)
        self.task("vega-1-1")                                       # its name starts with vega-1 too
        st = self.state(CLOSED)
        self.open_(st, "--source", "pm")
        self.assertEqual(self.line(st), ["source: solo-prep"])
        for queue in (("vega-1", "vega-1-1"), ("vega-1-1",)):       # one unprepared task is enough
            st = self.state(CLOSED, queue=queue)
            self.open_(st, "--source", "pm")
            self.assertEqual(self.line(st), ["source: pm"])


class RunLogAndRetro(Base):
    def everywhere(self, state):
        """What the run-log row, the retro and the command line say of one shift."""
        keys = ("compactions_coordinator", "compactions_agents", "guard_blocks_coordinator", "guard_blocks_agents")
        with open(os.path.join(self.solo, "runs.jsonl"), encoding="utf-8") as f:
            row = json.loads(f.readlines()[-1])
        out = [tuple(row[k] for k in keys)]
        for shift in (ID_A, "latest"):
            retro = json.loads(self.run_(RETRO, shift, "--json").stdout)
            out.append(tuple(retro["counts"][k] for k in keys))
        return out + [self.counts(state)]

    def test_closed_by_another_session_without_a_resume_line(self):
        self.transcript([compaction("10:30", "2020-01-01")])
        sh = lambda script, *args: subprocess.run([os.path.join(HERE, script), *args], capture_output=True, text=True, env=self.env)
        # armed by the script: its stamp names the session, whatever the model forgot
        st = self.state("open 2020-01-01 10:00")
        sh("shift-open.sh", "--project", "vega", "--shift", ID_B, "--state", st, "--source", "pm")
        now = datetime.now()
        self.transcript([compaction(now.strftime("%H:%M:%S"), now.strftime("%Y-%m-%d"))], sid=ID_B)
        self.assertEqual(sh("shift-close.sh", ID_B).returncode, 0)
        self.assertEqual(self.everywhere(st), [(2, 0, 0, 0)] * 4)
        # armed before shift-open.sh wrote that stamp: unknown, for every reader
        st = self.state("open 2020-01-01 10:00")
        self.write(os.path.join(self.solo, f"{ID_B}.active"), f"SHIFT_ID={ID_B}\nSTATE_FILE={st}\nMAX_HOURS=4\nSTARTED=1\n")
        self.assertEqual(sh("shift-close.sh", ID_B).returncode, 0)
        self.assertEqual(self.everywhere(st), [(None,) * 4] * 4)

    def test_close_log_and_retro_agree(self):
        st = self.state(f"open {DAY} 10:00", header=["source: pm", "flags: --max-hours 9"],
                        log=["10:00 task-start vega-1 epoch=" + str(int(datetime(2030, 1, 2, 10).timestamp())),
                             "11:00 task-end vega-1 done ok"])
        self.transcript([compaction("09:00"), compaction("10:30"), result("10:31", REFUSED)])
        self.transcript([compaction("10:40"), compaction("10:50"), result("10:41", REFUSED), result("10:42", REFUSED),
                         result("10:43", REFUSED)], agent="w1")
        self.write(os.path.join(self.solo, f"{ID_A}.active"), f"SHIFT_ID={ID_A}\nSTATE_FILE={st}\nMAX_HOURS=9\nSTARTED=1\n")
        # the close stamps the real clock, so the sweep closes it: a dead shift keeps its heading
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

    def test_close_sets_the_stamp_before_counting(self):
        now = datetime.now()
        day, clock = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
        # open far longer than its --max-hours: only the close stamp makes the window reach now
        st = self.state("open 2020-01-01 10:00", header=["flags: --max-hours 1"])
        self.transcript([compaction(clock, day)])
        self.write(os.path.join(self.solo, f"{ID_A}.active"), f"SHIFT_ID={ID_A}\nSTATE_FILE={st}\nMAX_HOURS=1\nSTARTED=1\n")
        subprocess.run([os.path.join(HERE, "shift-close.sh"), ID_A], capture_output=True, text=True, env=self.env)
        with open(os.path.join(self.solo, "runs.jsonl"), encoding="utf-8") as f:
            self.assertEqual(json.loads(f.read())["compactions_coordinator"], 1)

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
