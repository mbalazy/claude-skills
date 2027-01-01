#!/usr/bin/env python3
"""Tests for review_numbers.py and open_entries.py. Run: python3 test_review_numbers.py"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "orchestrating", "scripts"))
import recorder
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
        # closed, sent back by the Stop hook, closed again
        self.since()
        self.ok("close")
        self.ok("close")
        self.at(0, 20, 20, 30, 40, 50, 505, 525)

    def test_a_recorded_run(self):
        self.recorded()
        for target in ((), ("latest",), (ID_A,), (ID_A[:8],), (self.folder,), ("latest", "--project", "vega")):
            with self.subTest(target):
                r = self.review(*target)
                self.assertEqual((r["mode"], r["folder"], r["numbers_from"]), ("recorded", self.folder, "transcripts"))
        # the numbers end with the last event, the final report is what the session said after it
        self.assertEqual((r["end"] - T0, r["last_message"], r["numbers"]["reports_sent_back"], r["numbers"]["main_weighted_k"]),
                         (525, "the final report", 1, 1))
        self.assertEqual(r["state"], "closed")
        self.assertEqual(r["rounds"], {"api": {"findings": [2], "from": ["reviewer"]}})
        self.assertEqual((r["recorded"]["dropin"], r["recorded"]["gate"], r["promises"]), (2, 0, ["the size"]))
        self.assertEqual([(d["text"], d["minutes_to_done"]) for d in r["dropins"]], [("the logo", 0), ("the font", None)])
        said = self.text()
        for part in ("a topic: orchestrated run, recorded", "the logo - done after 0 min", "the font - no done noted", "- the size", "[inline]", "| reviewer-api-r1 | 3 |",
                     "State: closed.", "includes idle time: 0 gap(s) over 6 h"):
            self.assertIn(part, said)
        self.assertEqual(self.text("--last-message"), "the final report\n")

    def test_a_recorded_run_outlives_its_transcript(self):
        self.recorded()
        shutil.rmtree(os.path.join(self.home, ".claude"))
        r = self.review(ID_A)
        self.assertEqual((r["numbers_from"][:20], r["numbers"]["agents"], r["rounds"]["api"]["findings"], r["promises"], r["agents"]),
                         ("the row of the close", 1, [2], ["the size"], None))
        said = self.text(ID_A)
        self.assertIn("## Reports the Stop hook sent back\n\nunknown", said)
        shutil.rmtree(self.folder)
        for target in (ID_A, self.folder, self.folder + "/", "latest"):
            r = self.review(target)
            self.assertEqual((r["recorded"]["promise"], r["promises"], r["numbers"]["agents"]), (1, "unknown: the run folder is gone", 1))
            self.assertIn("The run folder is gone", self.text(target))
        self.assertEqual(self.script("review_numbers.py", self.folder + "x").returncode, 2)

    def test_a_run_never_closed(self):
        self.transcript([LOADED, says(600, "the end", end=True)])
        self.open_()
        self.note("promise")
        self.at(0, 300)
        r = self.review()
        self.assertEqual((r["end"] - T0, r["numbers"]["wall_min"], r["incidents"]["found"], r["last_message"]), (300, 5, None, "the end"))
        self.assertIn("open since its last event at ", r["state"])
        self.assertIn("State: open since its last event at ", self.text())
        self.assertIn("Incidents\n\nAt the close: unknown found, unknown in the journal.", self.text())
        shutil.rmtree(os.path.join(self.home, ".claude"))
        r = self.review()
        self.assertIn("nothing: the transcripts are gone", r["numbers_from"])
        self.assertIsNone(r["rounds"])
        self.assertIn("## Review rounds\n\nnot known", self.text())

    def test_the_next_run_of_the_session_is_not_in_it(self):
        self.transcript([LOADED, says(300, "one", tokens=1000), says(390, "the report of one"), says(500, "two", tokens=90000), says(900, "the report of two", end=True)])
        self.open_()
        self.note("promise")
        self.at(0, 310)
        first, self.folder = self.folder, os.path.join(self.home, "second")
        self.open_()
        self.at(400)
        path = os.path.join(self.state, "opened.jsonl")
        self.write(path, "".join(json.dumps(dict(o, epoch=T0 + s)) + "\n" for o, s in zip(self.lines(path), (0, 400))))
        r = self.review(first)
        self.assertEqual((r["end"] - T0, r["numbers"]["wall_min"], r["numbers"]["main_weighted_k"], r["last_message"]), (310, 5, 2, "the report of one"))

    def test_work_after_the_close(self):
        self.recorded()
        self.note("dropin", text="one more")
        self.at(0, 20, 20, 30, 40, 50, 505, 525, 905 + 7 * 3600)
        r = self.review()
        self.assertEqual((r["end"] - T0, r["numbers"]["main_weighted_k"]), (905 + 7 * 3600, 91))
        said = self.text()
        for part in ("State: open since its last event at ", "includes idle time: 1 gap(s) over 6 h"):
            self.assertIn(part, said)
        self.assertNotIn("ever closed", said)
        # an older row does not hold what came later
        shutil.rmtree(os.path.join(self.home, ".claude"))
        said = self.text()
        self.assertIn("Numbers from: the row of the close at ", said)
        self.assertRegex(said, r"\nafter the last close: 1 event\(s\)\n- \S+ \S+ dropin: one more\n")

    def test_a_take_over_after_the_row(self):
        self.transcript([LOADED, says(200, "x", tokens=5000, end=True)])
        self.open_()
        self.since()
        with mock.patch("recorder.time.time", lambda: T0 + 300), contextlib.redirect_stdout(io.StringIO()):
            recorder.main(["close", "--session", ID_A])
        os.remove(os.path.join(self.home, ".claude", "projects", "-x", f"{ID_A}.jsonl"))
        self.transcript([says(40 * 86400, "y", tokens=7000, end=True)], sid=ID_B)
        self.ok("open", self.folder, "--resume", CLAUDE_CODE_SESSION_ID=ID_B)
        self.at(0, 300, 40 * 86400)
        r = self.review()
        self.assertEqual((r["numbers"]["wall_min"], r["numbers"]["main_weighted_k"], r["idle_time"], r["joined"], r["end"] - T0), (5, 6, None, None, 300))
        self.assertEqual(len(r["after_last_close"]), 1)
        said = self.text()
        self.assertNotIn("The numbers: ", said)
        self.assertRegex(said, r"\nafter the last close: 1 event\(s\)\n- \S+ \S+ open: bbbbbbbb\n")

    def test_a_round_after_the_row(self):
        self.open_()
        self.ok("close")
        self.assertIn("not known: no round was noted", self.text())
        self.note("round", "--piece", "api", "--n", "3")
        said = self.text()
        self.assertNotIn("no round was noted", said)
        self.assertIn("| api | 3 | note |", said)
        self.assertIn("at least 1 in 1", said)

    def test_a_round_after_a_row_with_rounds(self):
        self.transcript([LOADED, says(600, "end", end=True)])
        for piece, text in (("api", "FINDINGS: 2"), ("web", "it was long"), ("db", "FINDINGS: 4")):
            self.transcript([given(10, "review"), says(300, text, end=True)], agent=f"reviewer-{piece}-r1")
        self.open_()
        self.since()
        self.ok("close")
        self.at(0, 400)
        shutil.rmtree(os.path.join(self.home, ".claude"))
        self.assertEqual(self.review()["rounds_told"], "3 in 3")
        # late words on a round the row has, and a round it does not have
        for piece, n in (("api", 2), ("web", 5), ("db", 1), ("cli", 0)):
            self.note("round", "--piece", piece, "--n", str(n))
        r = self.review()
        self.assertEqual({p: (v["findings"], v["from"]) for p, v in r["rounds"].items()},
                         {"api": ([2], ["note"]), "web": ([5], ["note"]), "db": ([4, 1], ["reviewer", "note"]), "cli": ([0], ["note"])})
        self.assertEqual(r["rounds_told"], "at least 5 in 4 (reviewer names not known)")

    def test_what_the_journal_holds_is_read_there(self):
        self.declare()
        self.transcript([LOADED, says(600, "end", end=True)])
        self.open_()
        self.note("incident", text="symptom: boom")
        self.since()
        said = self.text()
        self.assertIn("Now 1, of which 0 in the journal:", said)
        self.assertNotIn("ever closed", said)
        # a close killed after its journal and before its row
        self.ok("close")
        os.remove(os.path.join(self.state, "runs.jsonl"))
        said = self.text()
        self.assertIn("closed without a row", said)
        self.assertIn("Now 1, of which 1 in the journal:", said)
        self.assertNotIn("not in the journal", said)
        self.ok("close")
        self.note("inline", text="later")
        self.assertIn("Now 2, of which 1 in the journal:", self.text())
        self.assertEqual(self.review()["incidents"]["in_journal"], 1)
        path = os.path.join(self.pm, "orbit", ".journal", "method.jsonl")
        os.remove(path)
        self.assertIn("Now 2, of which 0 in the journal:", self.text())
        os.mkdir(path)
        for broken in (None, '{"journal": "method", "journal_project": "nowhere"}', '{"journal": 1, "journal_project": 2}', "{", "{}"):
            with self.subTest(broken):
                if broken:
                    self.write(os.path.join(self.state, "config.json"), broken)
                self.assertIn("Now 2, of which not known in the journal:", self.text())
                self.assertIsNone(self.review()["incidents"]["in_journal"])

    def test_a_close_at_work_invites_no_other(self):
        self.transcript([LOADED, says(600, "end", end=True)])
        self.open_()
        self.assertIn("Only if the user asks for it", self.text())
        self.write(os.path.join(self.folder, "close.lock"), f"1 {int(time.time())}")
        said = self.text()
        self.assertIn("State: a close is running", said)
        self.assertNotIn("Only if the user asks for it", said)

    def test_what_cannot_be_encoded(self):
        self.transcript([LOADED, says(600, "the \ud800 end", end=True)])
        self.open_()
        self.since()
        with open(os.path.join(self.folder, "events.jsonl"), "a") as f:
            f.write(json.dumps({"id": "0000aaaa", "epoch": T0 + 9, "kind": "promise", "session": ID_A, "text": "x \ud800 y"}) + "\n")
        self.assertIn("- x ? y", self.text())
        self.assertEqual(self.review()["promises"], ["x ? y"])
        self.assertEqual(self.text("--last-message"), "the ? end\n")

    def test_an_opening_that_is_lost(self):
        self.recorded()
        self.write(os.path.join(self.folder, "run.json"), "{")
        r = self.review(ID_A)
        # what an earlier close measured still holds
        self.assertEqual((r["numbers"]["agents"], r["rounds"]["api"]["findings"], r["topic"], r["project"], r["sessions"]), (1, [2], "a topic", "vega", [ID_A]))
        self.assertRegex(r["numbers_from"], r"^the row written at \S+ \S+; the window cannot be recomputed: run.json does not say when the run was opened$")
        self.assertEqual(r["promises"], ["the size"])
        for more in (), ("dropin",):
            [self.note(k, text="more") for k in more]
            said = self.text(ID_A)
            self.assertNotIn("ever closed", said)
        self.assertIn("State: open since its last event at ", said)
        os.remove(os.path.join(self.state, "runs.jsonl"))
        self.note("round", "--piece", "api", "--n", "3")
        r = self.review(ID_A)
        self.assertEqual(set(r["numbers"].values()), {None})
        self.assertEqual(r["numbers_from"], "nothing: run.json does not say when the run was opened")
        said = self.text(ID_A)
        self.assertIn("at least 1 in 1 (reviewer names not known)", said)
        self.assertNotIn("went to a second round", said)

    def test_a_close_without_numbers_gives_the_reason(self):
        self.open_()
        self.ok("close")
        self.assertRegex(self.review()["numbers_from"], "^the row of the close at .*, which has no numbers: a transcript of the run is not on disk$")

    def test_the_review_closes_nothing_and_its_chat_is_no_report(self):
        report = [LOADED, says(600, "the final report", end=True)]
        chat = [human(5000, "how did it go?"), says(5001, "", ("r", "Skill", {"skill": "reviewing-runs"})), says(5010, "the review")]
        self.transcript(report)
        self.transcript(chat, sid=ID_B)
        self.open_()
        self.note("promise")
        self.at(0, 300)
        said = self.text()
        self.assertRegex(said, rf"Only if the user asks for it: python3 \S+/recorder.py close --run {self.folder}\n")
        before = self.events()
        self.assertEqual(self.text("--last-message"), "the final report\n")
        self.assertEqual((self.events(), self.rows()), (before, []))
        later = [human(2000, "other thing"), says(2010, "other work", end=True)]
        by_hand = [human(5000, "<command-name>/reviewing-runs</command-name>"), says(5010, "the review")]
        for name, sid, records in (("another session", ID_B, report), ("another session, after other work", ID_B, report + later),
                                   ("the run's own, after other work", ID_A, report + later + by_hand), (
                                   "asked for in the turn after the review", ID_A, report + later + by_hand + [human(5020, "close it"), says(5030, "closed")]), ("the run's own session, later", ID_A, report + chat),
                                   ("its own, after the skill by hand", ID_A, report + [human(5000, "<command-name>/reviewing-runs</command-name>"), says(5010, "the review")])):
            with self.subTest(name):
                self.transcript(records)
                self.write(os.path.join(self.folder, "events.jsonl"), "".join(json.dumps(e) + "\n" for e in before))
                self.ok("close", "--run", self.folder, CLAUDE_CODE_SESSION_ID=sid)
                self.at(*(0, 300, *range(5023, 5040))[:len(self.events())])
                self.assertEqual(self.text("--last-message"), "the final report\n")

    def test_a_later_close_does_not_move_the_report(self):
        self.transcript([LOADED, says(290, "noted"), human(400, "close it"), says(510, "the report", end=True), sent_back(520), says(530, "the final report", end=True),
                         human(2000, "other thing"), says(2010, "other work", end=True)])
        self.open_()
        self.note("promise")
        self.ok("close")
        self.at(0, 300, 500)
        self.assertEqual(self.text("--last-message"), "the final report\n")
        for sid in ID_A, ID_B:
            self.ok("close", "--run", self.folder, CLAUDE_CODE_SESSION_ID=sid)
            self.at(0, 300, 500, 2005, 2006)
            self.assertEqual(self.text("--last-message"), "the final report\n")

    def test_the_report_of_a_run_that_was_taken_over(self):
        self.transcript([LOADED, says(300, "one"), says(900, "chat of the first", end=True)])
        self.transcript([says(100, "other work", tokens=500000), says(950, "closing"), says(990, "the report", end=True), human(1500, "x"), says(1510, "y")], sid=ID_B)
        self.open_()
        self.ok("open", self.folder, "--resume", CLAUDE_CODE_SESSION_ID=ID_B)
        self.ok("close", CLAUDE_CODE_SESSION_ID=ID_B)
        self.at(0, 400, 960)
        r = self.review()
        self.assertEqual((r["last_message"], r["numbers"]["main_weighted_k"]), ("the report", 1))
        self.assertIn("sessions: 2; bbbbbbbb joined at ", self.text())
        self.assertIn(", counted from there", self.text())

    def test_unknown_findings_are_not_none(self):
        self.transcript([LOADED, says(1000, "end", end=True)])
        for piece, *said in (("api", "FINDINGS: 3", "it was long"), ("web", "FINDINGS: 2", "FINDINGS: 1"), ("db", "FINDINGS: 2", "FINDINGS: 0"), ("cli", "FINDINGS: 1")):
            for n, text in enumerate(said, 1):
                self.transcript([given(10 * n, "review"), says(10 * n + 5, text, end=True)], agent=f"reviewer-{piece}-r{n}")
        said = self.text(ID_A)
        self.assertIn("| api | 3 -> unknown | reviewer -> name |", said)
        self.assertIn("unknown: the reviewer's final message has no line `FINDINGS: <n>`, and no round was noted", said)
        self.assertIn("| reviewer-api-r2 | 0 | 1 | 0 | 0 | 0 | unknown |", said)
        self.assertIn("4 piece(s) reviewed, 3 went to a second round, 1 of those still had findings in the last one, unknown for 1.", said)

    def test_agents_without_names(self):
        self.transcript([LOADED, says(1000, "end", end=True)])
        self.transcript([given(10, "review"), says(300, "FINDINGS: 2", end=True)], agent="a1", name=None, agentType="general-purpose")
        said = self.text(ID_A)
        for part in ("| roles | unknown |", "| reviewers | unknown |", "| agents_without_a_name | 1 |", "## Review rounds\n\nnot known: no round was noted, and no name of an agent tells one"):
            self.assertIn(part, said)
        self.assertNotIn("none seen", said)
        # the same from the row, when the transcripts are gone
        self.open_()
        self.note("round", "--piece", "api", "--n", "3")
        self.since()
        self.ok("close")
        for gone in False, True:
            if gone:
                shutil.rmtree(os.path.join(self.home, ".claude"))
            self.assertEqual(self.review(self.folder)["rounds_told"], "at least 1 in 1 (reviewer names not known)")

    def test_reviewers_are_a_lower_bound_next_to_an_agent_without_a_name(self):
        self.transcript([LOADED, says(1000, "end", end=True)])
        self.transcript([given(10, "review"), says(300, "FINDINGS: 2", end=True)], agent="reviewer-api-r1")
        self.assertIn("| reviewers | 1 |", self.text(ID_A))
        self.transcript([given(10, "work"), says(300, "done", end=True)], agent="a1", name=None, agentType="general-purpose")
        self.assertIn("| reviewers | at least 1 |", self.text(ID_A))
        self.open_()
        self.since()
        self.ok("close")
        shutil.rmtree(os.path.join(self.home, ".claude"))
        self.assertIn("| reviewers | at least 1 |", self.text(self.folder))

    def test_a_delivery_not_seen(self):
        self.transcript([LOADED, send(100, "builder-api", "fix it", "s1"), says(1000, "end", end=True)])
        self.transcript([given(0, "build"), says(150, "", ("t", "Bash", {}))], agent="builder-api")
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
