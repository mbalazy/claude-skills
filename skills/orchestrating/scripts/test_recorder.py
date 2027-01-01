#!/usr/bin/env python3
"""Tests for recorder.py and run_numbers.py. Run: python3 test_recorder.py"""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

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
    if os.environ.get("FAKE_PM") == "someone notes":
        import subprocess
        subprocess.run([sys.executable, os.environ["RECORDER"], "note", "promise", "--run", os.environ["RUN"]], input="later", text=True, check=True)
    if os.environ.get("FAKE_PM") == "slow":
        import time
        time.sleep(0.4)
    if os.environ.get("FAKE_PM") == "someone closes":
        import subprocess
        env = {k: v for k, v in os.environ.items() if k != "FAKE_PM"}
        for args in (["close", "--run", env["RUN"]], ["ledger", "--run", env["RUN"]], ["show"]):
            with open(os.path.join(os.environ["PM_DATA_DIR"], "meanwhile"), "a") as f:
                subprocess.run([sys.executable, env["RECORDER"], *args], env=env, stdout=f, check=True)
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
    return {"type": "user", "uuid": f"u{s}-{abs(hash(str(text))) % 10 ** 6}", "timestamp": stamp(s), "message": {"role": "user", "content": text}, **more}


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


def result(s, key, text="ok"):
    return user(s, [{"type": "tool_result", "tool_use_id": key, "content": text}])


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

    def at(self, *times):
        """The run as if its first events had happened at T0 + these seconds."""
        events = self.events()
        for e, s in zip(events, times):
            e["epoch"] = T0 + s
        self.write(os.path.join(self.folder, "events.jsonl"), "".join(json.dumps(e) + "\n" for e in events))
        path = os.path.join(self.folder, "run.json")
        self.write(path, json.dumps(dict(json.loads(self.read(path)), opened=T0 + times[0])))

    def since(self):
        self.at(0)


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
        left = os.path.basename(self.write(os.path.join(self.folder, "run.json.x1"), '{"topic": "a'))
        self.open_()
        self.assertEqual(sorted(os.listdir(self.folder)), ["events.jsonl", "run.json", left])
        # a run.json that is damaged later
        self.write(os.path.join(self.folder, "run.json"), "{")
        self.assertIn("# Run: a topic", self.ok("ledger"))

    def test_a_resume_in_the_middle_of_another(self):
        self.open_()
        replace, inside = os.replace, []

        def after_another(*args):
            if not inside:
                inside.append(self.rec("open", self.folder, "--resume", CLAUDE_CODE_SESSION_ID=ID_B))
            replace(*args)
        with mock.patch("os.replace", after_another), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(recorder.main(["open", self.folder, "--resume", "--session", "c"]), 0)
        self.assertEqual((inside[0].returncode, inside[0].stderr), (0, ""))
        self.assertEqual([e["session"] for e in self.events()], [ID_A, ID_B, "c"])
        self.assertIn("3 session(s)", self.ok("ledger"))

    def test_commands_at_the_same_time(self):
        self.open_()
        ids = [f"{i:08x}-0000-4000-8000-000000000003" for i in range(12)]
        for args, text in ((("open", self.folder, "--resume"), ""), (("note", "promise", "--run", self.folder), "p"), (("close", "--run", self.folder), "")):
            with self.subTest(args[0]):
                running = [subprocess.Popen([sys.executable, RECORDER, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                            env=dict(self.env, CLAUDE_CODE_SESSION_ID=i)) for i in ids]
                for p in running:
                    p.stdin.write(text)
                    p.stdin.close()
                said = [(p.stdout.read(), p.stderr.read(), p.wait()) for p in running]
                for p in running:
                    p.stdout.close()
                    p.stderr.close()
                self.assertEqual([(err, code) for _, err, code in said], [("", 0)] * len(ids))
                self.assertNotIn("not computed", "".join(out for out, _, _ in said))
        # `said` is of the closes: one at a time, the others leave at once
        closes = 12 - sum("a close is already running since" in out for out, _, _ in said)
        self.assertGreater(closes, 0)
        self.assertEqual(len(self.rows()), closes)
        kinds = [e["kind"] for e in self.events()]
        self.assertEqual({k: kinds.count(k) for k in ("open", "promise", "close")}, {"open": 13, "promise": 12, "close": closes})
        # the session whose run.json was written over is not lost
        self.assertEqual(set(self.rows()[-1]["sessions"]), {ID_A, *ids})
        self.assertEqual(sorted(os.listdir(self.folder)), ["events.jsonl", "run.json", "summary.md"])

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

    def test_text_is_stored_as_given(self):
        text = "  a   b\t\tc \x1b[1m \x00 \x0b \u2028 d  \r\n\n  e\n"
        for kind, args in (("veto", ()), ("check", ("--piece", "api"))):
            self.note(kind, *args, text=text + "\n")
            self.assertEqual(self.last()["text"], text)
        self.note("decision", text="chosen: grep  'a   b'\t| x \x01 \nwhy:  c\n")
        self.assertEqual(self.last()["fields"], {"chosen": "grep  'a   b'\t| x \x01 ", "why": "c"})
        self.note("incident", text="symptom: grep  'a   b'\n")
        self.assertEqual(self.last()["fields"], {"symptom": "grep  'a   b'"})
        self.declare()
        self.ok("ledger")
        self.ok("close")
        [e] = self.entries()
        self.assertRegex(e["symptom"], r": grep 'a b' \[[^ ]+\]$")

    def last(self):
        return json.loads(self.read(os.path.join(self.folder, "events.jsonl")).split("\n")[-2])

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
                     "symptom: x\n EOF", "symptom: x\nEOF; ls", "chosen: x", "symptom: a   b"):
            with self.subTest(text):
                theirs, _ = incidents.read_fields(text)
                try:
                    # the grammar is one, the spaces inside a value are kept here
                    ours = {k: recorder.flat(v) for k, v in recorder.read_text("incident", text)["fields"].items()}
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

    def test_any_extra_key_on_a_line(self):
        self.open_()
        self.declare()
        good = {"id": "0000aaaa", "epoch": T0, "session": ID_A, "piece": "api", "text": "fine"}
        odd = [dict({"agent": "x", "n": 1}, **good, kind=k, key=["y"], fields=f, later={"a": [1]})
               for k in ("check", "piece", "round", "redesign", "refuted", "inline", "veto", "promise", "gate", "dropin") for f in ({"a": "b"}, "text", 7, [1])]
        odd += [dict(good, kind="incident", fields={"symptom": "s", "later": 1}), dict(good, kind="decision", n="x", fields={"chosen": "c", "later": [1]}),
                dict(good, kind="open", fields=3, later=1), dict(good, kind="close", text=3)]
        with open(os.path.join(self.folder, "events.jsonl"), "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(e) + "\n" for e in odd))
        said = self.ok("ledger")
        self.assertNotIn("malformed", said)
        self.assertIn("fine", said)
        self.assertEqual(said.count("\n- api"), 1)
        self.assertNotIn("not computed", self.ok("close"))

    def test_the_state_says_whether_something_came_after_the_close(self):
        self.open_()
        self.assertIn("open since its last event at ", self.ok("ledger"))
        self.ok("close")
        self.assertIn("; closed", self.ok("ledger"))
        self.assertIn("| closed", self.ok("show"))
        self.assertIn("; closed", self.read(os.path.join(self.folder, "summary.md")))
        for more in (("note", "promise"), ("open", self.folder, "--resume")):
            self.ok(*more, text="p")
            self.assertIn("open since its last event at ", self.ok("ledger"))
            self.assertIn("| open since its last event at ", self.ok("show"))
            self.ok("close")
            self.assertIn("| closed", self.ok("show"))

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


class Window(unittest.TestCase):
    def test_from_the_opening_to_the_last_event(self):
        def window(opened, *events):
            return recorder.window_of({"opened": opened}, [{"kind": k, "epoch": t} for k, t in events])
        self.assertEqual(window(1, ("open", 1), ("open", 5), ("close", 9)), (1, 9))
        self.assertEqual(window(1, ("open", 1), ("close", 9), ("dropin", 12)), (1, 12))
        # the opening is run.json's, whatever the events say
        self.assertEqual(window(1, ("check", 7)), (1, 7))
        self.assertEqual(window(1), (1, 1))
        self.assertEqual(window(9, ("close", 3)), (9, 9))
        self.assertIsNone(window(None, ("open", 1), ("close", 9)))

    def test_idle_time_is_said(self):
        h = 3600
        def idle(*events):
            return recorder.idle_time({"opened": 0.5}, [{"kind": k, "epoch": t} for k, t in events])
        self.assertIsNone(idle(("open", 1), ("check", 6 * h), ("close", 12 * h)))
        self.assertIn("includes idle time: 1 gap(s) over 6 h", idle(("open", 1), ("check", 6 * h + 2), ("close", 12 * h)))
        self.assertIn("includes idle time: 2 gap(s) over 6 h", idle(("check", 7 * h), ("close", 14 * h)))
        self.assertIn("includes idle time: 0 gap(s) over 6 h", idle(("open", 1), ("close", 5), ("check", 6), ("close", 7)))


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
        self.assertEqual(r["rounds"], {"api": {"findings": [4], "from": ["reviewer"]}})
        self.assertEqual(r["recorded"]["refuted"], 1)
        text = self.read(os.path.join(self.folder, "summary.md"))
        for part in ("| builder-api | 12 |", "it said 12 passed", "| compactions_main | 1 |"):
            self.assertIn(part, text)
        self.assertIn("| vega | a topic |", self.ok("show"))

    def reviewers(self, **said):
        for name, (s, text) in said.items():
            self.transcript([given(s - 1, "x"), says(s, text, end=True)], agent=name.replace("_", "-"))

    def rounds(self, *notes):
        """The rounds of a close at T0 + 1000, each note made at its time."""
        self.run_with()
        for _, more, n in notes:
            self.note("round", "--piece", "api", "--n", str(n), *more)
        self.at(0, *(s for s, _, _ in notes))
        self.ok("close")
        return self.rows()[-1]["rounds"]

    def test_rounds_are_the_notes_and_the_names(self):
        self.reviewers(reviewer_api_r1=(100, "FINDINGS: 9"), reviewer_api_r2=(200, "it was long"), reviewer_api_r3=(300, "FINDINGS: 2"),
                       reviewer_web_r1=(50, "FINDINGS: 1"), reviewer_r1=(60, "hm"))
        others = {"web": {"findings": [1], "from": ["reviewer"]}, "(run)": {"findings": [None], "from": ["name"]}}
        for notes, findings, sources in (
                ([(150, (), 3)], [3, None, 2], ["note", "name", "reviewer"]),
                ([(250, (), 3)], [9, 3, 2], ["reviewer", "note", "reviewer"]),
                ([(250, ("--agent", "reviewer-api-r1"), 3)], [3, None, 2], ["note", "name", "reviewer"]),
                ([(250, ("--agent", "reviewer-api-r2"), 4), (260, ("--agent", "reviewer-api-r1"), 3)], [3, 4, 2], ["note", "note", "reviewer"]),
                # noted together at the end
                ([(400, (), 5), (401, (), 4), (402, (), 3)], [5, 4, 3], ["note"] * 3),
                # a round by a reviewer whose name does not say it
                ([(150, (), 5), (151, (), 4)], [5, 4, None, 2], ["note", "note", "name", "reviewer"])):
            with self.subTest(notes):
                self.folder += "x"
                self.assertEqual(self.rounds(*notes), {"api": {"findings": findings, "from": sources}, **others})
                self.assertIn(f"| {len(findings) + 2} in 3 |", self.ok("show"))

    def test_a_note_after_the_close_moves_the_end(self):
        self.run_with(says(100, "", tokens=1000), says(5000, "", tokens=5000), says(30000, "", tokens=90000))
        self.ok("close")
        self.note("dropin", text="one more thing")
        self.at(0, 200, 6000)
        self.ok("close")
        self.at(0, 200, 6000, 6100)
        for command in ("show",), ("ledger",):
            self.assertNotIn("open since", self.ok(*command))
        r = self.rows()[-1]
        self.assertEqual(r["recorded"]["dropin"], 1)
        self.assertIn("includes idle time: ", r["idle_time"])
        self.assertIn("includes idle time: ", self.read(os.path.join(self.folder, "summary.md")))
        self.assertIn("includes idle time: ", self.ok("show"))
        self.assertIn("includes idle time: ", self.ok("close", "--dry-run"))

    def test_an_opening_that_is_lost_makes_the_window_unknown(self):
        for text in ("{", '{"topic": "a topic", "sessions": ["x"]}', None):
            with self.subTest(text):
                self.folder += "x"
                path = os.path.join(self.folder, "run.json")
                self.transcript([says(0, "x", tokens=20000)])
                self.open_("--project", "vega")
                self.write(path, text) if text else os.remove(path)
                # a resume cannot know it either, and must not make one up
                self.ok("open", self.folder, "--resume", CLAUDE_CODE_SESSION_ID=ID_B)
                self.note("inline", text="x")
                self.assertIn("run.json does not say when the run was opened", self.ok("close"))
                r = self.rows()[-1]
                self.assertEqual({r[k] for k in recorder.FROM_TRANSCRIPTS + ("opened", "late_reminders", "reports_sent_back", "rounds", "incidents_found")}, {None})
                self.assertIn("run.json does not say", r["numbers_unknown"])
                for said in (self.ok("show"), self.read(os.path.join(self.folder, "summary.md"))):
                    self.assertIn("numbers unknown: run.json does not say when the run was opened", said)
                self.assertEqual((r["topic"], r["project"], r["recorded"]["inline"]), ("a topic", "vega", 1))
                self.assertLessEqual({ID_A, ID_B}, set(r["sessions"]))

    def test_sessions_of_which_little_is_known(self):
        self.run_with(says(50, "", tokens=4000))
        self.ok("note", "promise", "--run", self.folder, text="p", CLAUDE_CODE_SESSION_ID=ID_B)
        self.transcript([says(60, "z", tokens=3000)], sid=ID_B)
        self.ok("close")
        r = self.rows()[-1]
        self.assertEqual((r["main_weighted_k"], r["joined"]), (5, "sessions: 2; bbbbbbbb wrote here without joining, not counted"))
        # only run.json names it: nothing says when it joined
        path = os.path.join(self.folder, "run.json")
        self.write(path, json.dumps(dict(json.loads(self.read(path)), sessions=[ID_A, "c" * 36])))
        self.transcript([says(60, "z", tokens=3000)], sid="c" * 36)
        self.ok("close")
        r = self.rows()[-1]
        self.assertEqual(r["main_weighted_k"], 8)
        self.assertIn("cccccccc joined at ?, its earlier activity inside the window is counted", r["joined"])

    def test_a_lost_open_line_costs_nothing(self):
        self.run_with(says(50, "", tokens=4000))
        self.ok("open", self.folder, "--resume", CLAUDE_CODE_SESSION_ID=ID_B)
        self.transcript([says(60, "z", tokens=3000)], sid=ID_B)
        path = os.path.join(self.folder, "events.jsonl")
        self.write(path, "\n".join(line[:40] for line in self.read(path).splitlines()) + "\n")
        self.ok("close")
        [r] = self.rows()
        self.assertEqual((r["main_weighted_k"], r["sessions"], r["malformed_events"], r["numbers_unknown"], r["opened"]), (5, [ID_A, ID_B], 2, None, T0))
        # the registry says when the second one joined
        self.assertRegex(r["joined"], "bbbbbbbb joined at [^?]*, counted from there$")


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
        for said in (self.ok("show"), self.read(os.path.join(self.folder, "summary.md"))):
            self.assertIn("numbers unknown: a transcript of the run is not on disk", said)
        self.assertEqual((r["wall_min"], r["recorded"]["inline"], r["incidents_written"]), (0, 1, 1))
        self.assertIn("?", self.ok("show"))

    def test_rounds_whose_reviewers_could_not_be_read(self):
        self.open_()
        self.note("round", "--piece", "api", "--n", "3")
        self.note("round", "--piece", "api", "--n", "1")
        self.ok("close")
        for said in (self.ok("show"), self.read(os.path.join(self.folder, "summary.md"))):
            self.assertIn("at least 2 in 1 (reviewer names not known)", said)

    def test_no_wait_is_not_unknown(self):
        self.run_with()
        self.ok("close")
        self.assertIn("| busy_wait_max_min | none |", self.read(os.path.join(self.folder, "summary.md")))

    def test_a_note_while_the_close_works(self):
        self.run_with()
        self.declare()
        self.note("inline", text="a typo")
        self.ok("close", FAKE_PM="someone notes", RECORDER=RECORDER, RUN=self.folder)
        self.assertEqual([e["kind"] for e in self.events()], ["open", "inline", "close", "promise"])
        self.assertEqual(self.rows()[-1]["recorded"]["promise"], 0)
        for command in ("show", "ledger"):
            self.assertIn("open since its last event at ", self.ok(command))
        self.ok("close")
        self.assertEqual(self.rows()[-1]["recorded"]["promise"], 1)
        self.assertNotIn("open since", self.ok("show"))

    def test_a_close_that_was_cut_off(self):
        self.run_with()
        self.ok("close")
        rows = os.path.join(self.state, "runs.jsonl")
        first = self.read(rows)
        self.ok("close")
        self.write(rows, first)
        for command in ("show", "ledger"):
            self.assertIn("closed without a row", self.ok(command))
        self.ok("close")
        self.assertNotIn("without a row", self.ok("show"))

    def test_two_closes_started_together(self):
        self.run_with()
        self.declare()
        for n in range(3):
            self.note("incident", text=f"symptom: boom {n}")
        running = [subprocess.Popen([sys.executable, RECORDER, "close", "--run", self.folder], env=dict(self.env, FAKE_PM="slow"),
                                    stdout=subprocess.PIPE, text=True) for _ in range(2)]
        said = [(p.communicate()[0], p.returncode) for p in running]
        self.assertEqual([code for _, code in said], [0, 0])
        self.assertEqual(len(self.entries()), 3)
        self.assertEqual(len(self.rows()), 1)
        [other] = [out for out, _ in said if "run recorded" not in out]
        self.assertRegex(other, r"^a close is already running since \d\d-\d\d \d\d:\d\d[^\n]*\n$")

    def test_a_close_while_another_works(self):
        self.run_with()
        self.declare()
        self.note("incident", text="symptom: boom")
        self.ok("close", FAKE_PM="someone closes", RECORDER=RECORDER, RUN=self.folder)
        self.assertEqual((len(self.entries()), len(self.rows()), [e["kind"] for e in self.events()]), (1, 1, ["open", "incident", "close"]))
        meanwhile = self.read(os.path.join(self.pm, "meanwhile"))
        self.assertIn("a close is already running since ", meanwhile.splitlines()[0])
        self.assertIn("; a close is running", meanwhile)
        self.assertNotIn("another one writes it", meanwhile)
        self.assertNotIn("is running", self.read(os.path.join(self.folder, "summary.md")))
        self.assertEqual(sorted(os.listdir(self.folder)), ["events.jsonl", "run.json", "summary.md"])

    def test_the_lock_of_a_close_that_was_killed(self):
        self.run_with()
        lock = os.path.join(self.folder, "close.lock")
        now = int(datetime.now().timestamp())
        for text, age, free in ((f"999999 {now - 590}", 0, False), (f"999999 {now - 610}", 0, True), ("", 0, False), ("", 610, True), ("x y", 610, True)):
            with self.subTest(text=text, age=age):
                before = len(self.rows())
                self.note("promise")
                self.write(lock, text)
                os.utime(lock, (now - age, now - age))
                self.assertIn('"agents": 0', self.ok("close", "--dry-run"))
                self.assertEqual(self.read(lock), text)
                (self.assertNotIn if free else self.assertIn)("a close is running", self.ok("ledger"))
                said = self.ok("close")
                self.assertEqual(len(self.rows()) - before, int(free))
                self.assertIn("taken over" if free else "a close is already running since", said)
                self.assertEqual(os.path.exists(lock), not free)

    def test_a_lock_that_cannot_be_written_costs_no_row(self):
        self.run_with()
        os.mkdir(os.path.join(self.folder, "close.lock"))
        self.assertIn("the lock: ", self.ok("close"))
        self.assertEqual(len(self.rows()), 1)

    def test_what_cannot_be_encoded(self):
        self.run_with()
        self.declare()
        bad = "x \ud800 y"
        with open(os.path.join(self.folder, "events.jsonl"), "a") as f:
            for n, kind in enumerate(("veto", "inline", "refuted")):
                f.write(json.dumps({"id": f"0000aaa{n}", "epoch": T0 + 1, "kind": kind, "session": ID_A, "text": bad, "agent": bad}) + "\n")
        for env in {}, {"PYTHONIOENCODING": "ascii"}:
            self.assertIn("x ? y", self.ok("ledger", **env))
            self.assertIn("x ? y", self.ok("close", "--dry-run", **env))
            said = self.ok("close", **env)
            self.assertNotIn("not computed", said)
            self.assertIn("x ? y", self.read(os.path.join(self.folder, "summary.md")))
            self.assertEqual(len(self.entries()), 2)
        rows = self.rows()
        self.write(os.path.join(self.state, "runs.jsonl"), json.dumps(dict(rows[-1], topic=bad)) + "\n")
        self.assertIn("x ? y", self.ok("show"))

    def test_the_newest_row_is_the_newest_close(self):
        row = {"run": "/x", "topic": "t"}
        self.write(os.path.join(self.state, "runs.jsonl"), "".join(json.dumps(dict(row, closed=c, n=n)) + "\n" for c, n in ((5, 1), (9, 2), (7, 3), (9, 4))))
        self.assertEqual([r["n"] for r in recorder.rows()], [4])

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
        self.assertIn("numbers unknown: not computed: ModuleNotFoundError", r.stdout)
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
        # one window for both sessions: what either did before the opening is outside
        self.transcript([says(-5, "x", tokens=50000), says(0, "x", tokens=1000)])
        # nor is what the second one did, itself or through an agent, before it joined
        self.transcript([says(-5, "x", tokens=70000), human(400, "something else"), says(500, "x", tokens=500000), says(1001, "y", tokens=2000)], sid=ID_B)
        self.transcript([says(600, "x", tokens=40000)], sid=ID_B, agent="scout-x")
        self.assertIn(said := "sessions: 2; bbbbbbbb joined at ", self.ok("close", CLAUDE_CODE_SESSION_ID=ID_B))
        [r] = self.rows()
        self.assertEqual((r["user_messages"], r["agents"]), (0, 1))
        self.assertRegex(r["joined"], r"^sessions: 2; bbbbbbbb joined at \d\d-\d\d \d\d:\d\d, counted from there$")
        self.assertIn(said, self.read(os.path.join(self.folder, "summary.md")))
        self.assertIn(said, self.ok("show"))
        self.assertEqual((r["main_weighted_k"], r["agents_weighted_k"], r["sessions"]), (3, 3, [ID_A, ID_B]))


class Messages(Base):
    """run_numbers.py on the messages of a run."""

    def test_agents_without_names(self):
        # a version of the Agent tool takes no name: the files of the agents hold their type alone
        builder, reviewer = [given(0, "build"), says(60, "built", end=True, tokens=1000)], [given(70, "review"), says(90, "FINDINGS: 2", end=True)]
        self.transcript([says(0, "start"), says(900, "end", end=True)])
        self.transcript(builder, agent="a1", name=None, agentType="general-purpose")
        self.transcript(reviewer, agent="a2", name=None, agentType="general-purpose")
        got = run_numbers.collect([(ID_A, T0)], T0, T0 + 1000)
        self.assertEqual((got["agents"], got["agents_without_a_name"], got["agents_weighted_k"]), (2, 2, 1))
        self.assertEqual((got["roles"], got["reviewers"], got["rounds_by_name"]), (None, None, None))
        self.assertEqual([recorder.found_by(a) for a in got["agent_list"]], ["unknown", 2])
        self.assertIsNone(recorder.rounds_of([], got))
        self.open_()
        self.since()
        self.ok("close")
        [row] = self.rows()
        self.assertEqual((row["roles"], row["reviewers"], row["rounds"], row["agents"]), (None, None, None, 2))
        self.assertIn("| 2 (?) | ? |", self.ok("show"))
        self.note("round", "--piece", "api", "--n", "2")
        self.ok("close")
        said = "at least 1 in 1 (reviewer names not known)"
        self.assertIn(said, self.ok("show"))
        self.assertIn(said, self.read(os.path.join(self.folder, "summary.md")))
        # some have names: what these tell is known, and is not all
        self.transcript(builder, agent="builder-api")
        self.transcript(reviewer, agent="reviewer-web-r1")
        got = run_numbers.collect([(ID_A, T0)], T0, T0 + 1000)
        self.assertEqual((got["roles"], got["reviewers"]), ({"(no name)": 2, "builder": 1, "reviewer": 1}, 1))
        self.assertEqual(list(got["rounds_by_name"]), ["web"])
        self.assertFalse(recorder.names_known(got))

    def test_a_type_tells_what_a_missing_name_does_not(self):
        self.transcript([says(0, "start"), says(900, "end", end=True)])
        self.transcript([given(0, "look"), says(60, "seen", end=True)], agent="a1", name=None, agentType="Explore")
        got = run_numbers.collect([(ID_A, T0)], T0, T0 + 1000)
        self.assertEqual((got["agents_without_a_name"], got["roles"], got["reviewers"], got["rounds_by_name"]), (0, {"Explore": 1}, 0, {}))
        # a reviewer by its type, and nothing says of which piece and round
        self.transcript([given(0, "review"), says(60, "FINDINGS: 1", end=True)], agent="a2", name=None, agentType="diff-reviewer")
        got = run_numbers.collect([(ID_A, T0)], T0, T0 + 1000)
        self.assertEqual((got["agents_without_a_name"], got["reviewers"], got["rounds_by_name"]), (1, 1, None))

    def test_the_types_of_a_reviewer(self):
        self.transcript([says(0, "start"), says(900, "end", end=True)])
        review = [given(0, "review"), says(60, "FINDINGS: 1", end=True)]
        for kind, is_one in (("diff-reviewer", True), ("code-reviewer", True), ("plugin:cv-reviewer", True), ("reviewer-of-nothing", False), ("Explore", False)):
            for name in (None, "check-api"):
                with self.subTest(kind=kind, name=name):
                    self.transcript(review, agent="a1", name=name, agentType=kind)
                    got = run_numbers.collect([(ID_A, T0)], T0, T0 + 1000)
                    self.assertEqual((got["reviewers"], got["returns"], got["agents_without_a_name"]), (int(is_one), int(not is_one), int(is_one and not name)))
                    self.assertEqual(got["rounds_by_name"], None if is_one and not name else {})
                    self.assertEqual(recorder.found_by(got["agent_list"][0]), 1 if is_one else "")
        # by its name, whatever its type
        for name, is_one in (("reviewer-api-r1", True), ("reviewer-final", True), ("reviewers-list", False)):
            self.transcript(review, agent="a1", name=name, agentType="general-purpose")
            self.assertEqual(run_numbers.collect([(ID_A, T0)], T0, T0 + 1000)["reviewers"], int(is_one), name)

    def test_reviewers_are_a_lower_bound_next_to_an_agent_without_a_name(self):
        self.transcript([says(0, "start"), says(900, "end", end=True)])
        for agent, kind in (("a1", "general-purpose"), ("a2", "general-purpose"), ("a3", "diff-reviewer")):
            self.transcript([given(0, "review"), says(60, "FINDINGS: 1", end=True)], agent=agent, name=None, agentType=kind)
        self.open_()
        self.since()
        self.ok("close")
        self.assertEqual(self.rows()[0]["reviewers"], 1)
        self.assertIn("| 3 (at least 1) |", self.ok("show"))
        self.assertIn("| reviewers | at least 1 |", self.read(os.path.join(self.folder, "summary.md")))

    def test_messages_to_agents_without_names_are_not_mixed_up(self):
        self.transcript([says(0, "start"), send(100, "a1", "fix it", "s1"), send(520, "a2", "start", "s2"), says(900, "end", end=True)])
        self.transcript([given(0, "build"), says(500, "built", end=True), given(501, "fix it"), says(800, "x", end=True)], agent="a1", name=None, agentType="general-purpose")
        self.transcript([given(0, "build"), says(400, "built", end=True), given(521, "start"), says(800, "x", end=True)], agent="a2", name=None, agentType="general-purpose")
        got = run_numbers.collect([(ID_A, T0)], T0, T0 + 1000)
        self.assertEqual((got["messages_to_busy"], got["late_reminders"]), (1, []))

    def test_two_sessions_are_one_line_of_time(self):
        # the second session did the early part, the first one went on after it
        self.transcript([says(900, "", ("z", "Agent", {})), send(910, "builder-api", "more", "s3"), human(800, "b"), sent_back(810, uuid="h2"), says(990, "the last", end=True)])
        self.transcript([send(100, "builder-api", "fix it", "s1"), human(300, "a"), sent_back(310, uuid="h1"), says(510, "", ("b", "Bash", {})), send(530, "builder-api", "start", "s2"), says(950, "not the last", end=True)], sid=ID_B)
        self.transcript([given(0, "build"), says(500, "built", end=True), given(501, "fix it"), says(980, "x", end=True)], agent="builder-api", sid=ID_B)
        got = run_numbers.collect([(ID_A, T0), (ID_B, T0)], T0, T0 + 1000)
        self.assertEqual((got["returns"], got["returns_then_own_command"]), (2, 1))
        self.assertEqual([(r["ts"] - T0, r["first_ts"] - T0) for r in got["late_reminders"]], [(530, 100)])
        self.assertEqual([r["key"] for r in got["sent_back"]], ["h1", "h2"])
        self.assertEqual(got["last_text"], "the last")

    def numbers(self, main, agent, end=10000):
        self.transcript(main)
        self.transcript(agent, agent="builder-api")
        return run_numbers.collect([(ID_A, T0)], T0, T0 + end)

    def test_a_reminder_to_a_busy_agent(self):
        n = self.numbers(
            [send(100, "builder-api", "fix the three findings", "s1"), send(520, "builder-api", "already sent, start now", "s2"),
             send(1500, "builder-api", "next piece", "s3")],
            [given(0, "build"), says(500, "built", end=True), given(501, "fix the three findings"), says(900, "fixed", end=True),
             given(901, "already sent, start now"), says(950, "was done", end=True), given(1500, "next piece"), says(1600, "ok", end=True)])
        self.assertEqual((n["messages"], n["messages_to_busy"], n["busy_wait_median_min"], n["busy_wait_max_min"]), (3, 2, 6.5, 6.7))
        [r] = n["late_reminders"]
        self.assertEqual((r["key"], r["ts"] - T0, r["first_ts"] - T0, r["delivered"] - T0), ("s2", 520, 100, 501))

    def test_a_turn_cut_off_ends_at_its_last_record(self):
        for resumed in (given(5001, "go on"), given(5020, "go on"), user(5001, "go on", origin={"kind": "human"})):
            with self.subTest(resumed["timestamp"]):
                n = self.numbers([human(3000, "where are we?"), send(5000, "builder-api", "go on", "s1"), human(5050, "and now?")],
                                 [given(0, "build"), says(60, "", ("t", "Bash", {})), user(120, [{"type": "tool_result", "content": "ok"}]),
                                  resumed, says(5120, "done", end=True)])
                self.assertEqual((n["agent_running_min"], n["messages_to_busy"], n["user_messages"], n["user_messages_agent_running"], n["returns"]),
                                 (4, 0, 2, 1, 1))
        # what a hook or a compaction puts into a turn does not end it
        for inside in (user(900, "a hint", isMeta=True), user(900, "the story so far", isCompactSummary=True),
                       user(900, [{"type": "tool_result", "content": "ok"}, {"type": "text", "text": "ok"}])):
            n = self.numbers([], [given(0, "build"), says(60, "", ("t", "Bash", {})), inside, says(1200, "done", end=True)])
            self.assertEqual(n["agent_running_min"], 20)

    def test_a_call_without_a_result_at_the_end_is_running(self):
        main = [send(400, "builder-api", "and the logo", "s1"), human(410, "well?")]
        agent = [given(0, "build"), says(100, "", ("a", "Read", {})), result(110, "a"), says(150, "", ("t", "Bash", {}), ("u", "Bash", {})), result(160, "u"),
                 result(600, "t"), says(700, "built", end=True), given(701, "and the logo")]
        n = self.numbers(main, agent, end=420)
        self.assertEqual((n["agent_running_min"], n["messages_to_busy"], n["user_messages_agent_running"], n["returns"]), (7, 1, 1, 0))
        self.assertEqual(n["not_seen"], [{"ts": T0 + 400, "to": "builder-api", "busy": True}])
        # with every result in, silence at the end is not work
        n = self.numbers(main, [*agent[:5], result(170, "t")], end=420)
        self.assertEqual((n["agent_running_min"], n["messages_to_busy"]), (3, 0))

    def test_a_message_that_waited_for_an_idle_agent(self):
        n = self.numbers([send(600, "builder-api", "fix it", "s1")], [given(0, "build"), says(500, "built", end=True), given(660, "fix it")])
        self.assertEqual((n["messages_to_busy"], n["busy_wait_max_min"]), (0, None))

    def test_a_message_nobody_was_seen_to_read(self):
        late = send(700, "builder-api", "and the logo", "s2")
        for name, agent, busy in (("still at work", [given(501, "fix it"), says(800, "", ("t", "Bash", {}))], 2),
                                  ("in a long call", [given(501, "fix it"), says(600, "", ("t", "Bash", {}))], 2),
                                  ("silent since", [given(501, "fix it"), says(600, "", ("t", "Bash", {})), result(610, "t")], 1),
                                  ("idle since", [given(501, "fix it"), says(600, "fixed", end=True)], 1)):
            with self.subTest(name):
                n = self.numbers([send(100, "builder-api", "fix it", "s1"), late], [given(0, "build"), says(500, "built", end=True), *agent])
                self.assertEqual((n["messages_to_busy"], n["busy_wait_median_min"], n["busy_wait_max_min"], n["deliveries_not_seen"]), (busy, 6.7, 6.7, 1))
                self.assertEqual(n["not_seen"], [{"ts": T0 + 700, "to": "builder-api", "busy": busy == 2}])
                # read or not, the second message after the first one is a reminder
                self.assertEqual(len(n["late_reminders"]), name != "idle since")
        n = self.numbers([late], [given(0, "build"), says(705, "", ("t", "Bash", {}))])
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
        for said, count in ((["1. a\n2. b\nFINDINGS: 7\n"], 7), (["1. a", "FINDINGS: 0"], 0), (["FINDINGS: 2", "**FINDINGS: 5**"], 5), (["  `FINDINGS: 5` "], 5),
                            (["1. a\nFINDINGS: 4\n\nLeft behind: nothing."], 4), (["FINDINGS: 9\ncorrected:\nFINDINGS: 8\nbye", "", " \n"], 8),
                            # only the final message counts
                            (["FINDINGS: 3", "the file is there"], None),
                            (["1. a\n2. b"], None), (["What I read: 1. the diff\n2. the callers\nAll fine."], None), (["No defects or AC gaps found."], None),
                            (["the last line is FINDINGS: 4"], None), (["FINDINGS: 4 or so"], None), (["- FINDINGS: 4"], None), (["FINDINGS: some 3"], None), ([], None)):
            with self.subTest(said):
                self.assertEqual(run_numbers.findings(said), count)


if __name__ == "__main__":
    unittest.main()
