#!/usr/bin/env python3
"""Tests for recorder.py and run_numbers.py. Run: python3 test_recorder.py"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.realpath(__file__))
RECORDER = os.path.join(HERE, "recorder.py")
sys.path.insert(0, HERE)
import recorder
import run_numbers

ID_A = "aaaaaaaa-0000-4000-8000-000000000001"
ID_B = "bbbbbbbb-0000-4000-8000-000000000002"
# Transcripts of a run that is closed "now" lie in the past of the real clock.
T0 = 1_600_000_000

# Stands in for the pm binary, so no test can reach real pm data. It keeps what
# the recorder relies on: an undeclared journal is an error, add appends a line.
FAKE_PM = """#!/usr/bin/env python3
import json, os, sys
verb, name, _, project, *rest = sys.argv[2:]
folder = os.path.join(os.environ["PM_DATA_DIR"], project)
if os.environ.get("FAKE_PM") == "refuses":
    sys.exit("Error: disk full") if verb == "add" else sys.exit(0)
if not os.path.exists(os.path.join(folder, "declares-" + name)):
    sys.exit("Error: no journals declared for this project - add a `journals:` list to project.yaml:")
if verb == "add":
    e = {"tags": []}
    for a in rest:
        k, v = a[2:].split("=", 1)
        if k == "tag": e["tags"].append(v)
        else: e[k] = v
    os.makedirs(os.path.join(folder, ".journal"), exist_ok=True)
    with open(os.path.join(folder, ".journal", name + ".jsonl"), "a") as f:
        f.write(json.dumps(e) + "\\n")
"""


def stamp(s):
    return datetime.fromtimestamp(T0 + s, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def user(s, text, **more):
    return {"type": "user", "uuid": f"u{s}-{abs(hash(text)) % 10 ** 6}", "timestamp": stamp(s), "message": {"role": "user", "content": text}, **more}


def human(s, text):
    return user(s, text, origin={"kind": "human"})


def queued(s, text):
    return {"type": "attachment", "timestamp": stamp(s), "attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": "human"}}}


def sent_back(s, text="Stop hook feedback:\nThe report is too long", uuid="hook-1"):
    return user(s, text, isMeta=True, hookFeedback={"event": "Stop"}, uuid=uuid)


def says(s, text="", *tools, end=False, mid=None, tokens=0):
    content = ([{"type": "text", "text": text}] if text else []) + [
        {"type": "tool_use", "id": i, "name": name, "input": given} for i, name, given in tools]
    return {"type": "assistant", "timestamp": stamp(s), "message": {
        "id": mid or f"m{s}-{len(text)}", "role": "assistant", "content": content, "stop_reason": "end_turn" if end else "tool_use",
        "usage": {"input_tokens": tokens, "output_tokens": 0}}}


def send(s, to, text, key):
    return says(s, "", (key, "SendMessage", {"to": to, "message": text}))


def given(s, text):
    return user(s, f'<teammate-message teammate_id="lead" summary="x">\n{text}\n</teammate-message>')


def compaction(s):
    return {"type": "system", "subtype": "compact_boundary", "uuid": f"c{s}", "timestamp": stamp(s)}


class Base(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.state, self.pm = os.path.join(self.home, "state"), os.path.join(self.home, "pm")
        self.folder = os.path.join(self.home, "evidence", "run")
        os.chmod(self.write(os.path.join(self.home, "bin", "pm"), FAKE_PM), 0o755)
        self.env = dict(os.environ, HOME=self.home, ORCHESTRATING_DIR=self.state, PM_DATA_DIR=self.pm, CLAUDE_CODE_SESSION_ID=ID_A,
                        PATH=os.path.join(self.home, "bin") + os.pathsep + os.environ["PATH"])
        for k in ("CLAUDE_CONFIG_DIR", "SOLO_DIR", "FAKE_PM"):
            self.env.pop(k, None)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.clear()
        os.environ.update(self.env)

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def transcript(self, records, sid=ID_A, agent=None, **meta):
        folder = os.path.join(self.home, ".claude", "projects", "-x")
        path = os.path.join(folder, sid, "subagents", f"agent-{agent}.jsonl") if agent else os.path.join(folder, f"{sid}.jsonl")
        self.write(path, "".join(json.dumps(r) + "\n" for r in records))
        if agent:
            self.write(path[:-len(".jsonl")] + ".meta.json", json.dumps({"name": agent, "agentType": agent, **meta}))

    def rec(self, *args, text="", **env):
        return subprocess.run([sys.executable, RECORDER, *args], capture_output=True, text=True, input=text, env=dict(self.env, **env))

    def ok(self, *args, **more):
        r = self.rec(*args, **more)
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stdout)
        return r.stdout

    def open_(self, *args, **more):
        return self.ok("open", self.folder, "--topic", "a topic", *args, **more)

    def note(self, kind, *args, text="a text"):
        return re.match(rf"{kind} ([0-9a-f]{{8}}) noted", self.ok("note", kind, *args, text=text)).group(1)

    def lines(self, path):
        try:
            return [json.loads(line) for line in self.read(path).splitlines()]
        except FileNotFoundError:
            return []

    def events(self):
        return self.lines(os.path.join(self.folder, "events.jsonl"))

    def rows(self):
        return self.lines(os.path.join(self.state, "runs.jsonl"))

    def entries(self, project="orbit"):
        return self.lines(os.path.join(self.pm, project, ".journal", "method.jsonl"))

    def declare(self, config=True):
        self.write(os.path.join(self.pm, "orbit", "declares-method"), "")
        if config:
            self.write(os.path.join(self.state, "config.json"), json.dumps({"journal": "method", "journal_project": "orbit"}))

    def since(self, start=0):
        """The run as if it had been opened at T0 + start."""
        path = os.path.join(self.folder, "events.jsonl")
        events = self.events()
        events[0]["epoch"] = T0 + start
        self.write(path, "".join(json.dumps(e) + "\n" for e in events))


class Open(Base):
    def test_a_new_run(self):
        said = self.open_("--task", "vega-1", "--project", "vega")
        for kind in recorder.KINDS:
            self.assertIn(f"  {kind} ", said)
        run = json.loads(self.read(os.path.join(self.folder, "run.json")))
        self.assertEqual((run["topic"], run["task"], run["project"], run["sessions"]), ("a topic", "vega-1", "vega", [ID_A]))
        [o] = self.lines(os.path.join(self.state, "opened.jsonl"))
        self.assertEqual((o["session"], o["run"], o["project"]), (ID_A, self.folder, "vega"))

    def test_opened_again_keeps_everything(self):
        self.open_()
        self.note("veto", text="no push")
        before = self.events()
        said = self.ok("open", self.folder, "--resume", "--topic", "another", "--project", "vega", CLAUDE_CODE_SESSION_ID=ID_B)
        self.assertIn("the topic stays: a topic", said)
        self.assertIn("run resumed: a topic", said)
        self.assertIn("no push", said)
        self.assertEqual(self.events()[:-1], before)
        run = json.loads(self.read(os.path.join(self.folder, "run.json")))
        self.assertEqual((run["topic"], run["project"], run["sessions"]), ("a topic", "vega", [ID_A, ID_B]))
        # the session that took over writes to it without naming it
        self.ok("note", "promise", text="p", CLAUDE_CODE_SESSION_ID=ID_B)
        self.assertEqual(self.events()[-1]["session"], ID_B)

    def test_what_is_refused(self):
        self.write(os.path.join(self.home, "other", "x.md"), "")
        for args, env, why in ((("open", self.folder), {}, "needs --topic"), (("open", self.folder, "--topic", " "), {}, "needs --topic"),
                               (("open", os.path.join(self.home, "other"), "--topic", "x"), {}, "holds files of something else"),
                               (("open", self.folder, "--topic", "x"), {"CLAUDE_CODE_SESSION_ID": ""}, "no session id"),
                               (("open", self.folder, "--topic", "two", "words"), {}, "does not take"),
                               (("ledger",), {}, "opened no run"), (("close",), {}, "opened no run"), (("close", "--run", self.home), {}, "no run.json"),
                               (("show", "x"), {}, "whole number"), ((), {}, "required")):
            with self.subTest(args):
                r = self.rec(*args, **env)
                self.assertEqual(r.returncode, 1)
                self.assertIn(why, r.stderr)
        self.assertFalse(os.path.exists(self.folder))
        self.assertFalse(os.path.exists(self.state))

    def test_one_folder_one_run(self):
        self.open_()
        self.note("veto", text="no push")
        before = {n: self.read(os.path.join(self.folder, n)) for n in os.listdir(self.folder)}, self.read(os.path.join(self.state, "opened.jsonl"))
        r = self.rec("open", self.folder, "--topic", "an unrelated run", CLAUDE_CODE_SESSION_ID=ID_B)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        for part in ("holds a run already: a topic", "--resume", "another folder"):
            self.assertIn(part, r.stderr)
        self.assertEqual(({n: self.read(os.path.join(self.folder, n)) for n in os.listdir(self.folder)}, self.read(os.path.join(self.state, "opened.jsonl"))), before)
        r = self.rec("open", os.path.join(self.home, "nothing"), "--resume", "--topic", "x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("holds no run to resume", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.home, "nothing")))

    def test_an_open_cut_off_anywhere_can_be_resumed(self):
        files = ("run.json", "events.jsonl")
        for left in (("run.json",), ("events.jsonl",), files):
            with self.subTest(left):
                self.open_("--project", "vega")
                for name in set(files) - set(left):
                    os.remove(os.path.join(self.folder, name))
                # the registry is written last
                os.remove(os.path.join(self.state, "opened.jsonl"))
                self.ok("ledger", "--run", self.folder)
                self.ok("open", self.folder, "--resume")
                self.note("promise")
                run = json.loads(self.read(os.path.join(self.folder, "run.json")))
                self.assertEqual((run["topic"], run["project"], run["sessions"]), ("a topic", "vega", [ID_A]))
                self.ok("close")
                self.folder += "x"
        # before run.json was whole there is no run yet: the same command again starts it
        self.write(os.path.join(self.folder, "run.json.tmp"), '{"topic": "a')
        self.open_()
        self.assertEqual(sorted(os.listdir(self.folder)), ["events.jsonl", "run.json"])
        # a run.json that is damaged later
        self.write(os.path.join(self.folder, "run.json"), "{")
        self.assertIn("# Run: a topic", self.ok("ledger"))

    def test_an_empty_folder_made_before(self):
        os.makedirs(self.folder)
        self.open_()

    def test_the_run_opened_last_is_the_default(self):
        self.open_()
        first, self.folder = self.folder, os.path.join(self.home, "second")
        self.open_()
        self.note("promise")
        self.ok("note", "veto", "--run", first, text="v")
        self.assertEqual([e["kind"] for e in self.events()], ["open", "promise"])


GOOD = {"piece": ("--piece", "api"), "check": ("--piece", "api"), "round": ("--piece", "api", "--n", "3"), "redesign": ("--piece", "api"),
        "refuted": ("--agent", "builder-api"), "inline": (), "gate": (), "dropin": (), "promise": (), "veto": (), "decision": (), "incident": ()}
FIELDS = {"decision": "chosen: x", "incident": "symptom: x"}


class Notes(Base):
    def setUp(self):
        super().setUp()
        self.open_()

    def test_every_kind(self):
        keys = {k: self.note(k, *args, text=FIELDS.get(k, "x")) for k, args in GOOD.items()}
        self.note("gate-lifted", "--key", keys["gate"])
        self.note("dropin-done", "--key", keys["dropin"])
        events = self.events()[1:]
        self.assertEqual({e["kind"] for e in events}, set(recorder.KINDS))
        self.assertEqual(recorder.read_events(self.folder)[1], [])
        self.assertEqual(len({e["id"] for e in events}), len(events))
        self.assertTrue(all(isinstance(e["epoch"], int) for e in events))
        self.assertEqual(next(e["n"] for e in events if e["kind"] == "round"), 3)

    def test_any_text_survives_the_shell(self):
        nasty = "it didn't `touch RAN` $HOME $(touch RAN) | \\n \"q\" {\"x\": 1}"
        for shell in ("zsh", "bash"):
            for kind, text, read in (("veto", f"- --flag {nasty}\n  second line", lambda e: e["text"]),
                                     ("decision", f"chosen: {nasty}", lambda e: "chosen: " + e["fields"]["chosen"])):
                r = subprocess.run([shell, "-c", f"'{RECORDER}' note {kind} <<'EOF'\n{text}\nEOF\n"], capture_output=True, text=True,
                                   env=self.env, cwd=self.home)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(read(self.events()[-1]), text)
        self.assertFalse(os.path.exists(os.path.join(self.home, "RAN")))

    def test_what_does_not_fit_is_refused_whole(self):
        before = self.read(os.path.join(self.folder, "events.jsonl"))
        for why, args, text in (
                ("unknown kind 'idea'", ("idea",), "x"), ("unknown kind 'note x'", ("note x",), "x"), ("unknown kind 'open'", ("open",), "x"),
                ("needs --piece", ("check",), "x"), ("needs --n", ("round", "--piece", "api"), "x"), ("needs --agent", ("refuted",), "x"),
                ("needs --key", ("dropin-done",), "x"), ("no open dropin has the id", ("dropin-done", "--key", "00000000"), "x"),
                ("takes no --n", ("check", "--piece", "api", "--n", "1"), "x"), ("takes no --piece", ("veto", "--piece", "api"), "x"),
                ("whole number", ("round", "--piece", "api", "--n", "ten"), "x"), ("whole number", ("round", "--piece", "api", "--n=-1"), "x"),
                ("without spaces", ("check", "--piece", "the api"), "x"), ("without spaces", ("check", "--piece="), "x"),
                ("expected one argument", ("check", "--piece"), "x"), ("never as an argument", ("veto", "no push"), "x"),
                ("never as an argument", ("veto", "--text", "no push"), "x"), ("the text is missing", ("veto",), ""),
                ("the text is missing", ("veto",), " \n"), ("the text is missing", ("veto",), "-"),
                ("did not see the end", ("veto",), "x\n  EOF\ntouch RAN\n"), ("did not see the end", ("veto",), "x\nEOF \n"),
                ("'symptom:' line is missing", ("incident",), ""), ("'symptom:' line is missing", ("incident",), "cause: y"),
                ("'chosen:' line is missing", ("decision",), "why: y"), ("not one of the lines", ("incident",), "symptom: x\nit went on"),
                ("not one of the lines", ("decision",), "symptom: x"), ("stands there twice", ("incident",), "symptom: x\n- SYMPTOM: y"),
                ("did not see the end", ("incident",), "symptom: x\nEOF \n")):
            with self.subTest(why, args=args, text=text):
                r = self.rec("note", *args, text=text)
                self.assertEqual((r.returncode, r.stdout), (1, ""))
                self.assertIn(why, r.stderr)
                self.assertIn("Nothing was noted. The form:", r.stderr)
                self.assertIn("<<'EOF'", r.stderr)
        self.assertEqual(self.read(os.path.join(self.folder, "events.jsonl")), before)

    def test_an_incident_is_as_strict_as_solos(self):
        sys.path.insert(0, os.path.join(HERE, "..", "..", "solo", "scripts"))
        import incidents
        for text in ("symptom: x y\nassumed: a: b\ncause: c\n", "  - Symptom:x y\n\n * ASSUMED : a: b\n\t-cause:   c", "symptom: x\nassumed: -\ncause:",
                     "cause:c\r\nsymptom:\x0bx\x00y\u2028\r\n-assumed:a: b", "", "symptom: -", "cause: y", "symptom: x\nmore", "symptom: x\nsymptom: y",
                     "symptom: x\n EOF", "symptom: x\nEOF; ls", "chosen: x"):
            with self.subTest(text):
                theirs, _ = incidents.read_fields(text)
                try:
                    ours = recorder.read_text("incident", text)["fields"]
                except recorder.Refused:
                    ours = None
                self.assertEqual(ours, theirs and {k: v for k, v in theirs.items() if v})

    def test_a_drop_in_is_done_once(self):
        key = self.note("dropin", text="also the logo")
        self.assertIn(f"[{key}]", self.ok("ledger"))
        self.note("dropin-done", "--key", key)
        self.assertNotIn(key, self.ok("ledger"))
        self.assertEqual(self.rec("note", "dropin-done", "--key", key, text="x").returncode, 1)


class Ledger(Base):
    def test_the_state_of_the_run(self):
        self.open_("--project", "vega")
        self.note("piece", "--piece", "api", "--agent", "builder-api", text="planned")
        self.note("piece", "--piece", "api", "--agent", "builder-api", text="under test")
        self.note("piece", "--piece", "web", text="waits for api")
        self.note("check", "--piece", "api", text="12 passed")
        self.note("round", "--piece", "api", "--n", "3")
        self.note("round", "--piece", "api", "--n", "0", text="clean")
        self.note("veto", text="Nie pushuj!\nI żadnych PR-ów.")
        self.note("gate", text="log in")
        self.note("promise", text="the size of the file")
        self.note("decision", text="chosen: a\nrejected: b\nwhy: c")
        self.note("refuted", "--agent", "builder-api", text="said green, was red")
        said = self.ok("ledger")
        for part in ("# Run: a topic (project vega)", "- api (builder-api): under test", "12 passed", "2 review round(s), findings: 3 -> 0",
                     "- web: waits for api\n  - not checked yet", "Nie pushuj!\n  I żadnych PR-ów.", ": log in", "the size of the file",
                     "a; rejected: b; why: c", "refuted builder-api: said green, was red", "## Drop-ins still open: none"):
            self.assertIn(part, said)
        self.assertNotIn("planned", said)

    def test_malformed_lines_are_skipped_and_named(self):
        self.open_()
        good = {"id": "0000aaaa", "epoch": T0, "kind": "check", "session": ID_A, "piece": "api", "text": "fine"}
        bad = ["{torn", "[]", "null", "7", json.dumps(dict(good, kind="later")), json.dumps(dict(good, kind=[])), json.dumps(dict(good, epoch="x")),
               json.dumps(dict(good, text=None)), json.dumps(dict(good, piece=["a"])), json.dumps(dict(good, kind="round", n="3")),
               json.dumps(dict(good, kind="round")), json.dumps(dict(good, kind="incident", fields={"cause": "x"})),
               json.dumps({k: v for k, v in good.items() if k != "id"}), json.dumps(dict(good, kind="open", topic=3)), "[" * 100000]
        with open(os.path.join(self.folder, "events.jsonl"), "a", encoding="utf-8") as f:
            f.write("\n".join(bad + [json.dumps(good)]) + "\n{\"cut")
        self.note("promise", text="after the torn line")
        said = self.ok("ledger")
        self.assertIn(f"{len(bad) + 1} malformed line(s) of events.jsonl skipped: 2, 3, 4", said)
        self.assertIn("fine", said)
        self.assertIn("after the torn line", said)
        self.ok("close")
        self.assertEqual(self.rows()[-1]["malformed_events"], len(bad) + 1)


class Stretches(unittest.TestCase):
    def held(self, *events):
        return recorder.stretches([{"kind": k, "session": s, "epoch": t} for k, s, t in events])

    def test_who_held_the_run(self):
        self.assertEqual(self.held(("open", "a", 1), ("open", "a", 5), ("close", "a", 9)), [("a", 1, 9)])
        self.assertEqual(self.held(("open", "a", 1), ("open", "b", 5), ("close", "b", 9)), [("a", 1, 5), ("b", 5, 9)])
        # work went on after a close: the next opening starts a stretch of its own
        self.assertEqual(self.held(("open", "a", 1), ("close", "a", 3), ("open", "a", 7), ("close", "a", 9)), [("a", 1, 3), ("a", 7, 9)])
        # a close again without an opening takes what came in between
        self.assertEqual(self.held(("open", "a", 1), ("close", "a", 3), ("close", "a", 6)), [("a", 1, 6)])
        # opened again and not closed: that part has no end yet
        self.assertEqual(self.held(("open", "a", 1), ("close", "a", 3), ("open", "a", 7)), [("a", 1, 3)])
        self.assertEqual(self.held(("open", "a", 1), ("close", "a", 3), ("open", "a", 7), ("open", "b", 8)), [("a", 1, 3)])
        self.assertEqual(self.held(("open", "a", 9), ("close", "a", 3)), [("a", 9, 9)])


class Close(Base):
    def run_with(self, *main):
        self.transcript([says(0, "start", tokens=1000), *main])
        self.open_("--project", "vega")
        self.since()

    def test_the_row(self):
        self.run_with(human(5, "go"), says(10, "", ("a1", "Agent", {"name": "builder-api"})), queued(100, "and the logo"), compaction(150),
                      says(310, "", ("b1", "Bash", {"command": "test"})), says(320, "", ("a2", "Agent", {"name": "reviewer-api-r1"})),
                      sent_back(700), says(710, "Od Ciebie: nic", end=True))
        self.transcript([given(10, "do it"), says(20, "", ("t", "Bash", {}), tokens=5000), compaction(30), says(300, "done", end=True, tokens=7000)],
                        agent="builder-api")
        self.transcript([given(320, "review"), says(620, "1. a\n2. b\nFINDINGS: 4", end=True)], agent="reviewer-api-r1")
        self.note("refuted", "--agent", "builder-api", text="it said 12 passed, 11 did")
        self.ok("close")
        [r] = self.rows()
        self.assertEqual({k: r[k] for k in ("topic", "project", "sessions", "run", "agents", "reviewers", "roles", "main_weighted_k", "agents_weighted_k",
                                            "main_peak_ctx_k", "compactions_main", "compactions_agents", "user_messages", "user_messages_agent_running",
                                            "agent_running_min", "returns", "returns_then_own_command", "reports_sent_back", "messages", "messages_to_busy",
                                            "busy_wait_max_min", "incidents_found", "incidents_written")},
                         {"topic": "a topic", "project": "vega", "sessions": [ID_A], "run": self.folder, "agents": 2, "reviewers": 1,
                          "roles": {"builder": 1, "reviewer": 1}, "main_weighted_k": 1, "agents_weighted_k": 12, "main_peak_ctx_k": 1,
                          "compactions_main": 1, "compactions_agents": 1, "user_messages": 2, "user_messages_agent_running": 1, "agent_running_min": 10,
                          "returns": 1, "returns_then_own_command": 1, "reports_sent_back": 1, "messages": 0, "messages_to_busy": 0,
                          "busy_wait_max_min": None, "incidents_found": 2, "incidents_written": None})
        self.assertEqual(r["rounds"], {"api": {"findings": [4], "from": "names"}})
        self.assertEqual(r["recorded"]["refuted"], 1)
        text = self.read(os.path.join(self.folder, "summary.md"))
        for part in ("| builder-api | 12 |", "it said 12 passed", "| compactions_main | 1 |"):
            self.assertIn(part, text)
        self.assertIn("| vega | a topic |", self.ok("show"))

    def test_an_opening_that_cannot_be_read_makes_the_window_unknown(self):
        path = os.path.join(self.folder, "events.jsonl")
        for cut in (0, 1):
            with self.subTest(cut=cut):
                self.transcript([says(0, "x", tokens=20000), says(5, "y", tokens=20000)])
                self.transcript([says(6, "z", tokens=30000)], sid=ID_B)
                self.open_("--project", "vega")
                self.ok("open", self.folder, "--resume", CLAUDE_CODE_SESSION_ID=ID_B)
                lines = self.read(path).splitlines()
                lines[cut] = lines[cut][:60]
                self.write(path, "\n".join(lines) + "\n")
                self.ok("note", "inline", text="x", CLAUDE_CODE_SESSION_ID=ID_B)
                self.assertIn("an open event could not be read", self.ok("close", CLAUDE_CODE_SESSION_ID=ID_B))
                r = self.rows()[-1]
                self.assertEqual({r[k] for k in recorder.FROM_TRANSCRIPTS + ("late_reminders", "reports_sent_back", "rounds", "incidents_found")}, {None})
                self.assertIn("an open event could not be read", r["window_unknown"])
                self.assertEqual((r["topic"], r["project"], r["sessions"], r["recorded"]["inline"]), ("a topic", "vega", [ID_A, ID_B], 1))
                self.assertEqual(r["opened"], self.lines(os.path.join(self.state, "opened.jsonl"))[-2]["epoch"])
                # without run.json the registry still knows
                os.remove(os.path.join(self.folder, "run.json"))
                meta = recorder.meta_of(self.folder, recorder.read_events(self.folder)[0])
                self.assertEqual((meta["topic"], meta["project"], sorted(meta["sessions"]), meta["opened"]), ("a topic", "vega", [ID_A, ID_B], r["opened"]))
                self.folder += "x"
                path = os.path.join(self.folder, "events.jsonl")

    def test_which_lost_lines_cost_the_window(self):
        for line, lost in (('{"id": "x", "epo', True), ('{"kind": "open", "epoch": "x"}', True), ('{"kind": "close"', True), ('{"kind": "check", "pie', False),
                           ('{"kind": "check", "te{"kind": "open"}', True), ('{"kind": "veto", "text": "\\"kind\\": \\"open\\"', False)):
            with self.subTest(line):
                self.assertEqual(bool(recorder.window_lost([(1, line)])), lost)
        self.assertIsNone(recorder.window_lost([]))

    def test_noted_rounds_win_over_names(self):
        self.run_with()
        for name in ("reviewer-api-r1", "reviewer-web-r1", "reviewer-r1"):
            self.transcript([given(1, "x"), says(2, "FINDINGS: 9", end=True)], agent=name)
        self.note("round", "--piece", "api", "--n", "3")
        self.note("round", "--piece", "api", "--n", "1")
        self.ok("close")
        self.assertEqual(self.rows()[0]["rounds"], {"api": {"findings": [3, 1], "from": "events"}, "web": {"findings": [9], "from": "names"},
                                                    "(run)": {"findings": [9], "from": "names"}})

    def test_without_a_transcript(self):
        self.open_()
        self.declare()
        self.note("inline", text="fixed a typo")
        said = self.ok("close")
        self.assertIn("a transcript of the run is not on disk", said)
        [r] = self.rows()
        for k in ("agents", "main_weighted_k", "messages", "reports_sent_back", "incidents_found", "rounds"):
            self.assertIsNone(r[k], k)
        self.assertIn("| ? (?) | ? | ?+? |", self.ok("show"))
        self.assertEqual((r["wall_min"], r["recorded"]["inline"], r["incidents_written"]), (0, 1, 1))
        self.assertIn("?", self.ok("show"))

    def test_no_journal_no_pm_and_a_pm_that_fails(self):
        self.run_with()
        self.note("inline")
        said = self.ok("close")
        self.assertEqual([x for x in said.splitlines() if "journal" in x],
                         ["journal: none is set (config.json, or --journal and --journal-project): 1 incident(s) found, nothing written"])
        self.assertIn("no journals declared", self.ok("close", "--journal", "method", "--journal-project", "vega"))
        self.declare()
        self.assertIn("NOT journaled", self.ok("close", FAKE_PM="refuses"))
        self.assertIn("pm could not be used", self.ok("close", PATH="/usr/bin:/bin"))
        self.write(os.path.join(self.state, "config.json"), "{broken")
        self.assertIn("config.json cannot be read", self.ok("close"))
        self.assertEqual([r["incidents_written"] for r in self.rows()], [None, None, 0, 0, None])
        self.assertEqual(self.entries(), [])

    def test_a_broken_part_leaves_the_row(self):
        self.run_with()
        # the same scripts without solo next to them
        alone = os.path.join(self.home, "alone", "orchestrating", "scripts")
        for name in ("recorder.py", "run_numbers.py"):
            self.write(os.path.join(alone, name), self.read(os.path.join(HERE, name)))
        r = subprocess.run([sys.executable, os.path.join(alone, "recorder.py"), "close"], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("numbers from the transcripts: not computed: ModuleNotFoundError", r.stdout)
        self.assertIsNone(self.rows()[0]["agents"])
        os.remove(os.path.join(self.folder, "summary.md"))
        os.mkdir(os.path.join(self.folder, "summary.md"))
        self.assertIn("summary.md: not computed", self.ok("close"))
        self.assertEqual(len(self.rows()), 2)

    def test_closed_twice(self):
        self.run_with(sent_back(50))
        self.declare()
        self.note("incident", "--piece", "api", "--n", "20", text="symptom: it hung\nassumed: a loop\ncause: a full disk")
        self.note("redesign", "--piece", "api", text="one file instead of two")
        self.ok("close")
        first = self.entries()
        self.assertEqual(len(first), 3)
        hung = first[0]
        self.assertRegex(hung["symptom"], rf"^\d{{4}}-\d\d-\d\d \d\d:\d\d vega api: it hung \[{ID_A[:8]}:[0-9a-f]{{8}}\]$")
        self.assertEqual((hung["false"], hung["cause"], hung["cost"], hung["tags"], hung["session"]),
                         ("a loop", "a full disk", "20", ["incident", "vega"], ID_A))
        self.assertTrue(first[2]["symptom"].endswith(f"The report is too long [{ID_A[:8]}:hook-1]"))
        self.assertIn("3 already there, 0 written", self.ok("close"))
        self.note("inline", text="later")
        self.ok("close")
        self.assertEqual(self.entries()[:3], first)
        self.assertEqual(len(self.entries()), 4)
        # every close appends, readers take the newest row of the run
        self.assertEqual([r["incidents_written"] for r in self.rows()], [3, 3, 4])
        self.assertEqual([r["incidents_written"] for r in recorder.rows()], [4])
        self.assertEqual(len(self.ok("show").splitlines()), 3)

    def test_a_dry_run_writes_nothing(self):
        self.run_with()
        self.declare()
        self.note("inline", text="a small fix")
        before = self.events()
        said = self.ok("close", "--dry-run")
        self.assertIn('"agents": 0', said)
        self.assertIn("a small fix", said)
        self.assertIn("1 to write", said)
        self.assertEqual((self.events(), self.rows(), self.entries()), (before, [], []))
        self.assertEqual(sorted(os.listdir(self.folder)), ["events.jsonl", "run.json"])

    def test_a_session_that_took_over(self):
        self.run_with()
        self.transcript([says(1, "x", tokens=3000)], agent="builder-api")
        self.ok("open", self.folder, "--resume", CLAUDE_CODE_SESSION_ID=ID_B)
        path = os.path.join(self.folder, "events.jsonl")
        events = self.events()
        events[1]["epoch"] = T0 + 1000
        self.write(path, "".join(json.dumps(e) + "\n" for e in events))
        # both sessions went on outside the time they held the run
        self.transcript([says(0, "x", tokens=1000), says(1001, "y", tokens=50000)])
        self.transcript([says(999, "x", tokens=70000), says(1001, "y", tokens=2000)], sid=ID_B)
        self.ok("close", CLAUDE_CODE_SESSION_ID=ID_B)
        [r] = self.rows()
        self.assertEqual((r["main_weighted_k"], r["agents_weighted_k"], r["sessions"]), (3, 3, [ID_A, ID_B]))


class Messages(Base):
    """run_numbers.py on the messages of a run."""

    def numbers(self, main, agent):
        self.transcript(main)
        self.transcript(agent, agent="builder-api")
        return run_numbers.collect([(ID_A, T0, T0 + 10000)])

    def test_a_reminder_to_a_busy_agent(self):
        n = self.numbers(
            [send(100, "builder-api", "fix the three findings", "s1"), send(520, "builder-api", "already sent, start now", "s2"),
             send(1500, "builder-api", "next piece", "s3")],
            [given(0, "build"), says(500, "built", end=True), given(501, "fix the three findings"), says(900, "fixed", end=True),
             given(901, "already sent, start now"), says(950, "was done", end=True), given(1500, "next piece"), says(1600, "ok", end=True)])
        self.assertEqual((n["messages"], n["messages_to_busy"], n["busy_wait_median_min"], n["busy_wait_max_min"]), (3, 2, 6.5, 6.7))
        [r] = n["late_reminders"]
        self.assertEqual((r["key"], r["ts"] - T0, r["first_ts"] - T0, r["delivered"] - T0), ("s2", 520, 100, 501))

    def test_a_message_nobody_was_seen_to_read(self):
        late = send(700, "builder-api", "and the logo", "s2")
        for name, agent, busy in (("still at work", [given(501, "fix it"), says(600, "", ("t", "Bash", {}))], 2),
                                  ("idle since", [given(501, "fix it"), says(600, "fixed", end=True)], 1)):
            with self.subTest(name):
                n = self.numbers([send(100, "builder-api", "fix it", "s1"), late], [given(0, "build"), says(500, "built", end=True), *agent])
                self.assertEqual((n["messages_to_busy"], n["busy_wait_median_min"], n["busy_wait_max_min"], n["deliveries_not_seen"]), (busy, 6.7, 6.7, 1))
                self.assertEqual(n["not_seen"], [{"ts": T0 + 700, "to": "builder-api", "busy": busy == 2}])
                # read or not, the second message after the first one is a reminder
                self.assertEqual(len(n["late_reminders"]), busy - 1)
        n = self.numbers([late], [given(0, "build"), says(5, "", ("t", "Bash", {}))])
        self.assertEqual((n["messages_to_busy"], n["busy_wait_median_min"]), (1, None))

    def test_what_is_not_a_reminder(self):
        for name, main, agent in (
                ("an idle agent", [send(600, "builder-api", "fix it", "s1"), send(610, "builder-api", "and that", "s2")],
                 [given(0, "build"), says(500, "built", end=True), given(600, "fix it"), says(700, "ok", end=True), given(701, "and that")]),
                ("after the return that answers", [send(100, "builder-api", "fix it", "s1"), send(950, "builder-api", "next", "s2")],
                 [given(0, "build"), says(500, "built", end=True), given(501, "fix it"), says(900, "fixed", end=True), given(950, "next")]),
                ("long after it was read", [send(100, "builder-api", "fix it", "s1"), send(850, "builder-api", "one more piece", "s2")],
                 [given(0, "build"), says(500, "built", end=True), given(501, "fix it"), says(900, "fixed", end=True)]),
                ("both waited for the same turn", [send(100, "builder-api", "fix it", "s1"), send(200, "builder-api", "and that", "s2")],
                 [given(0, "build"), says(500, "built", end=True), user(501, "<teammate-message>fix it</teammate-message> <teammate-message>and that</teammate-message>")]),
                ("another agent", [send(100, "builder-api", "fix it", "s1"), send(520, "builder-web", "start", "s2")],
                 [given(0, "build"), says(500, "built", end=True), given(501, "fix it")])):
            with self.subTest(name):
                self.assertEqual(self.numbers(main, agent)["late_reminders"], [])

    def test_two_messages_in_one_record_are_both_delivered(self):
        n = self.numbers([send(100, "builder-api", "fix it", "s1"), send(200, "builder-api", "and that", "s2")],
                         [given(0, "build"), says(500, "built", end=True), user(501, "<teammate-message>fix it</teammate-message> <teammate-message>and that</teammate-message>")])
        self.assertEqual(n["messages_to_busy"], 2)

    def test_the_same_text_twice_is_two_deliveries(self):
        n = self.numbers([send(100, "builder-api", "start", "s1"), send(520, "builder-api", "start", "s2")],
                         [given(0, "build"), says(500, "built", end=True), given(501, "start"), says(900, "x", end=True), given(901, "start")])
        self.assertEqual((n["busy_wait_max_min"], len(n["late_reminders"])), (6.7, 1))

    def test_a_reminder_is_counted_and_not_journaled(self):
        self.declare()
        self.numbers([send(100, "builder-api", "fix it", "s1"), send(520, "builder-api", "start", "s2")],
                     [given(0, "build"), says(500, "built", end=True), given(501, "fix it"), says(900, "x", end=True)])
        self.open_()
        self.since()
        self.note("inline", text="a typo")
        self.ok("close")
        self.assertEqual([e["tags"] for e in self.entries()], [["inline"]])
        [r] = self.rows()
        self.assertEqual((r["late_reminders"], r["incidents_found"], r["incidents_written"]), (1, 1, 1))
        self.assertRegex(self.read(os.path.join(self.folder, "summary.md")), r"may be new work[^#]* to builder-api, after the one from")

    def test_one_message_in_several_records_is_one_return(self):
        n = self.numbers([], [given(0, "x"), says(60, "a", end=True, mid="m"), says(61, "b", end=True, mid="m"), given(120, "y"), says(180, "c", end=True)])
        self.assertEqual((n["returns"], n["agent_running_min"]), (2, 2))

    def test_the_users_messages(self):
        n = self.numbers([human(1, "go"), human(20, "go"), human(500, "go"), queued(600, "wait"), user(700, "a tool said"), sent_back(800),
                          user(900, "x", origin={"kind": "task-notification"})], [given(550, "x"), says(650, "y", end=True)])
        self.assertEqual((n["user_messages"], n["user_messages_agent_running"]), (3, 1))

    def test_findings_of_a_reviewer(self):
        for said, count in ((["1. a\n2. b"], 2), (["1. a", "FINDINGS: 0"], 0), (["FINDINGS: 2", "**FINDINGS: 5**"], 5), (["No defects or AC gaps found."], 0),
                            (["**No defects found:** criteria 2.\n1. a\n2. b"], 2), (["looks good"], None), (["2. b\n3. c"], None)):
            with self.subTest(said):
                self.assertEqual(run_numbers.findings(said), count)


if __name__ == "__main__":
    unittest.main()
