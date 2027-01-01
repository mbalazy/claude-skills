#!/usr/bin/env python3
"""Tests for review_numbers.py and open_entries.py. Run: python3 test_review_numbers.py"""
import json
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "orchestrating", "scripts"))
from test_recorder import ID_A, ID_B, T0, Base, given, human, says, send, sent_back, user

LOADED = says(0, "", ("s", "Skill", {"skill": "orchestrating"}), tokens=1000)


class Helpers(Base):
    def script(self, name, *args):
        return subprocess.run([sys.executable, os.path.join(HERE, name), *args], capture_output=True, text=True, env=self.env)

    def review(self, *args):
        r = self.script("review_numbers.py", *args, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def text(self, *args):
        r = self.script("review_numbers.py", *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def closed_at(self, end):
        """The run as if it had been opened at T0 and closed at T0 + end."""
        self.since()
        self.ok("close")
        events = self.events()
        events[-1]["epoch"] = T0 + end
        self.write(os.path.join(self.folder, "events.jsonl"), "".join(json.dumps(e) + "\n" for e in events))


class Review(Helpers):
    def recorded(self):
        self.transcript([LOADED, human(5, "go"), says(500, "closing"), sent_back(520), says(530, "the final report", end=True),
                         human(900, "something else"), says(910, "other work", tokens=90000)])
        self.transcript([given(10, "review"), says(300, "FINDINGS: 2", end=True, tokens=3000)], agent="reviewer-api-r1")
        self.open_("--project", "vega")
        self.note("dropin-done", "--key", self.note("dropin", text="the logo"), text="done")
        self.note("dropin", text="the font")
        self.note("promise", text="the size")
        self.note("inline", text="a typo")
        self.closed_at(505)

    def test_a_recorded_run(self):
        self.recorded()
        for target in ((), ("latest",), (ID_A,), (ID_A[:8],), (self.folder,), ("latest", "--project", "vega")):
            with self.subTest(target):
                r = self.review(*target)
                self.assertEqual((r["mode"], r["folder"], r["numbers_from"]), ("recorded", self.folder, "transcripts"))
        # the closing turn is part of the run, what the user asked next is not
        self.assertEqual((r["end"] - T0, r["last_message"], r["numbers"]["reports_sent_back"], r["numbers"]["main_weighted_k"]),
                         (900, "the final report", 1, 1))
        self.assertEqual(r["rounds"], {"api": {"findings": [2], "from": "names"}})
        self.assertEqual((r["recorded"]["dropin"], r["recorded"]["gate"], r["promises"]), (2, 0, ["the size"]))
        self.assertEqual([(d["text"], d["minutes_to_done"]) for d in r["dropins"]], [("the logo", 0), ("the font", None)])
        said = self.text()
        for part in ("a topic: orchestrated run, recorded", "the logo - done after 0 min", "the font - no done noted", "- the size", "[inline]", "| reviewer-api-r1 | 3 |"):
            self.assertIn(part, said)
        self.assertEqual(self.text("--last-message"), "the final report\n")

    def test_a_recorded_run_outlives_its_transcript(self):
        self.recorded()
        shutil.rmtree(os.path.join(self.home, ".claude"))
        r = self.review(ID_A)
        self.assertEqual((r["numbers_from"], r["numbers"]["agents"], r["rounds"]["api"]["findings"], r["promises"], r["agents"]),
                         ("the row of the close", 1, [2], ["the size"], None))
        said = self.text(ID_A)
        self.assertIn("## Reports the Stop hook sent back\n\nunknown", said)
        shutil.rmtree(self.folder)
        r = self.review(ID_A)
        self.assertEqual((r["recorded"]["promise"], r["promises"], r["numbers"]["agents"]), (1, "unknown: the run folder is gone", 1))
        self.text(ID_A)

    def test_a_run_never_closed(self):
        self.transcript([LOADED, says(600, "the end", end=True)])
        self.open_()
        self.since()
        r = self.review()
        self.assertEqual((r["state"], r["end"] - T0, r["numbers"]["wall_min"], r["incidents"]["found"]), ("open", 601, 10, None))
        self.assertIn("never closed", self.text())
        shutil.rmtree(os.path.join(self.home, ".claude"))
        r = self.review()
        self.assertIn("nothing: the transcripts are gone", r["numbers_from"])
        self.assertIsNone(r["rounds"])
        self.assertIn("## Review rounds\n\nnot known", self.text())

    def test_reopened_and_never_closed(self):
        self.recorded()
        self.ok("open", self.folder, "--resume")
        for reopened, end in ((86400, 900), (600, 600)):
            events = self.events()
            events[-1]["epoch"] = T0 + reopened
            self.write(os.path.join(self.folder, "events.jsonl"), "".join(json.dumps(e) + "\n" for e in events))
            r = self.review()
            self.assertEqual((r["state"], r["end"] - T0, r["numbers"]["wall_min"]), ("reopened", end, end // 60))
        said = self.text()
        self.assertIn("reopened and never closed", said)
        self.assertNotIn("The run was never closed", said)

    def test_an_opening_that_cannot_be_read(self):
        self.recorded()
        path = os.path.join(self.folder, "events.jsonl")
        text = self.read(path)
        self.write(path, text[:40] + text[text.index("\n"):])
        r = self.review(ID_A)
        self.assertEqual((set(r["numbers"].values()), r["rounds"], r["topic"], r["project"], r["sessions"]), ({None}, None, "a topic", "vega", [ID_A]))
        self.assertIn("an open event could not be read", r["numbers_from"])
        self.assertEqual(r["promises"], ["the size"])
        self.assertIn("an open event could not be read", self.text(ID_A))

    def test_a_delivery_not_seen(self):
        self.transcript([LOADED, send(100, "builder-api", "fix it", "s1"), says(1000, "end", end=True)])
        self.transcript([given(0, "build"), says(50, "", ("t", "Bash", {}))], agent="builder-api")
        said = self.text(ID_A)
        self.assertIn("| messages_to_busy | 1 |", said)
        self.assertRegex(said, r"## Messages: delivery not seen\n\n- [^\n]* to builder-api, working then")

    def test_late_reminders_are_listed_as_uncertain(self):
        self.transcript([LOADED, send(100, "builder-api", "fix it", "s1"), send(520, "builder-api", "start", "s2"), says(1000, "end", end=True)])
        self.transcript([given(0, "build"), says(500, "built", end=True), given(501, "fix it"), says(900, "x", end=True)], agent="builder-api")
        said = self.text(ID_A)
        self.assertIn("| late_reminders | 1 |", said)
        self.assertRegex(said, r"## Late reminders\n\nThe close journals none of these: each may be new work[^\n]*\n\n- [^\n]* to builder-api: ")

    def test_an_unrecorded_run(self):
        for load in (LOADED, user(0, "<command-name>/orchestrating</command-name>"), user(0, "Base directory for this skill: /x/orchestrating\n")):
            self.transcript([says(-500, "before", tokens=50000), load, says(60, "x", tokens=1000), says(600, "end", end=True)])
            r = self.review(ID_A)
            self.assertEqual((r["mode"], r["start"] - T0, r["folder"]), ("unrecorded", 0, None))
            self.assertEqual({r[k] for k in ("recorded", "dropins", "promises", "incidents")}, {"not recorded"})
            self.assertEqual(self.review("latest")["sessions"], [ID_A])
        said = self.text(ID_A)
        self.assertIn("orchestrated run, not recorded", said)
        self.assertEqual(said.count("\nnot recorded\n"), 4)

    def test_latest_takes_no_headless_session(self):
        self.transcript([dict(LOADED, entrypoint="sdk-cli"), says(1, "x")])
        r = self.script("review_numbers.py")
        self.assertEqual(r.returncode, 2)
        self.assertIn("nothing found", r.stderr)

    def test_a_plain_session(self):
        self.transcript([{"type": "custom-title", "customTitle": "my talk"}, human(0, "the orchestrating skill, what is it?"), says(60, "an answer", end=True, tokens=2000),
                         sent_back(70), human(120, "ok"), says(180, "bye", end=True)], sid=ID_B)
        self.transcript([given(10, "look"), says(40, "seen", end=True, tokens=4000)], sid=ID_B, agent="scout-x")
        for target in (ID_B, "my talk"):
            r = self.review(target)
            self.assertEqual((r["mode"], r["numbers"]["wall_min"], r["numbers"]["user_messages"], r["numbers"]["reports_sent_back"],
                              r["numbers"]["agents_weighted_k"]), ("session", 3, 2, 1, 4))
            for k in ("recorded", "rounds", "late_reminders"):
                self.assertNotIn(k, r)
        said = self.text(ID_B)
        self.assertIn("plain session", said)
        self.assertNotIn("recorded", said)
        self.assertEqual(self.script("review_numbers.py", "no such name").returncode, 2)


class OpenEntries(Helpers):
    def test_one_journal_of_every_project(self):
        def journal(project, name, *entries):
            self.write(os.path.join(self.pm, project, ".journal", f"{name}.jsonl"), "".join(json.dumps(e) + "\n" for e in entries))
        entry = {"id": "1", "ts": "2020-01-02T00:00:00Z", "symptom": "it crossed", "tags": ["refuted"]}
        journal("orbit", "method", entry, dict(entry, id="2", symptom="closed one"), dict(entry, id="3", symptom="review", fix="x", resolves=["2"]))
        journal("vega", "method", dict(entry, symptom="in vega", tags=["inline"]))
        journal("vega", "solo", dict(entry, symptom="of another journal"))
        said = self.script("open_entries.py", "method", "--list").stdout
        self.assertIn("2 open of 4 entries", said)
        for part, there in (("orbit 1 [refuted] it crossed", True), ("in vega", True), ("closed one", False), ("of another journal", False)):
            (self.assertIn if there else self.assertNotIn)(part, said)
        self.assertIn("1 open", self.script("open_entries.py", "method", "--tag", "inline").stdout)
        self.assertNotIn("vega", self.script("open_entries.py", "method", "--list", "--project", "orbit").stdout)
        self.assertIn("no project has entries", self.script("open_entries.py", "nope").stdout)


# Only its helpers are wanted here; its own tests run in its own file.
del Base

if __name__ == "__main__":
    unittest.main()
