#!/usr/bin/env python3
"""Tests for launch.py (and report_to.py line <id>). Run: python3 test_launch.py"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
ID_ME = "aaaaaaaa-0000-4000-8000-000000000001"
ID_BG = "dddddddd-0000-4000-8000-000000000004"

FAKE_CLAUDE = """#!/bin/bash
# records how it was called; behaves like `claude --bg` / `claude agents --json`
if [ "$1" = "agents" ]; then cat "$FAKE_DIR/agents.json"; exit 0; fi
python3 - "$@" <<'PY'
import json, os, sys
keep = {k: v for k, v in os.environ.items() if k.startswith(("CLAUDE", "ANTHROPIC", "PM_"))}
json.dump({"argv": sys.argv[1:], "cwd": os.getcwd(), "env": keep}, open(os.environ["FAKE_DIR"] + "/call.json", "w"))
PY
[ -n "$FAKE_FAIL" ] && { echo "Not logged in"; exit 1; }
echo "backgrounded · dddddddd · some-name"
"""


class Launch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.dir = os.path.realpath(self.tmp.name)
        self.repo = os.path.join(d, "repo")
        self.pm = os.path.join(d, "pm")
        self.cfg = os.path.join(d, "home", ".claude")
        os.makedirs(os.path.join(d, "sessions"))
        os.makedirs(os.path.join(self.cfg, "skills", "solo"))
        open(os.path.join(self.cfg, "skills", "solo", "SKILL.md"), "w").close()
        os.makedirs(os.path.join(self.pm, "vega", ".shift"))
        with open(os.path.join(self.pm, "vega", "project.yaml"), "w") as fh:
            fh.write(f"name: Vega\npath: {self.repo}\n")
        os.makedirs(self.repo)
        self.git("init", "-q", "-b", "main")
        self.write("a.txt", "a\n")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        fake = os.path.join(d, "claude")
        with open(fake, "w") as fh:
            fh.write(FAKE_CLAUDE)
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        with open(os.path.join(d, "agents.json"), "w") as fh:
            json.dump([{"id": "dddddddd", "sessionId": ID_BG, "name": "solo-vega", "state": "working",
                        "cwd": self.repo, "kind": "background"}], fh)
        # this test process plays the calling session
        with open(os.path.join(d, "sessions", f"{os.getpid()}.json"), "w") as fh:
            json.dump({"pid": os.getpid(), "sessionId": ID_ME, "name": "lead", "cwd": "/x"}, fh)
        self.env = dict(os.environ, HOME=os.path.join(d, "home"), PM_DATA_DIR=self.pm, FAKE_DIR=d,
                        SOLO_CLAUDE_BIN=fake, SOLO_SESSIONS_GLOB=os.path.join(d, "sessions", "*.json"),
                        CLAUDE_CODE_SESSION_ID=ID_ME, CLAUDECODE="1", CLAUDE_PID="1", PM_HEADLESS="1",
                        ANTHROPIC_API_KEY="k")
        for k in ("CLAUDE_CONFIG_DIR", "SOLO_LAUNCH_PROMPT", "FAKE_FAIL"):
            self.env.pop(k, None)

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True)

    def commit(self):
        """Commit everything, also what the developer's global gitignore hides (launch.py runs under a
        HOME without one)."""
        self.git("add", "-A", "-f")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")

    def write(self, rel, text, root=None):
        path = os.path.join(root or self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def run_(self, *args, cwd=None, script="launch.py"):
        return subprocess.run([os.path.join(HERE, script), *args], capture_output=True, text=True,
                              env=self.env, cwd=cwd or self.dir)

    def call(self):
        with open(os.path.join(self.dir, "call.json")) as fh:
            return json.load(fh)

    def started(self):
        return os.path.exists(os.path.join(self.dir, "call.json"))

    def shift(self, status, repo=None, sid=ID_BG):
        self.write(f"vega/.shift/2026-01-01-{sid}.md",
                   f"# solo {sid}\n\n## Status: {status}\nproject: vega · repo: {repo or self.repo} · base: main@abc\n"
                   "report-to: off\n\n## Queue\n\n## Progress\nvega-2 · 10:00 · step 3 · doing\n\n## Log\n", root=self.pm)

    # --- the launch itself
    def test_launch_by_project(self):
        r = self.run_("--project", "vega", "vega-1", "--no-runtime", "--max-hours", "2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.call()
        self.assertEqual(c["cwd"], self.repo)
        self.assertEqual(c["argv"], ["--dangerously-skip-permissions", "--autocompact", "400k", "--settings",
                                     '{"worktree":{"bgIsolation":"none"}}', "--name", "solo-vega", "--bg",
                                     f"/solo vega-1 --no-runtime --max-hours 2 --report-to {ID_ME}"])
        self.assertIn("started: dddddddd · solo-vega", r.stdout)
        self.assertIn(f"report-to: lead ({ID_ME})", r.stdout)
        self.assertIn("claude attach dddddddd", r.stdout)

    def test_env_carries_nothing_of_the_calling_session(self):
        self.run_("--project", "vega", "vega-1")
        env = self.call()["env"]
        for k in ("CLAUDE_CODE_SESSION_ID", "CLAUDECODE", "CLAUDE_PID", "PM_HEADLESS", "ANTHROPIC_API_KEY",
                  "CLAUDE_CONFIG_DIR"):
            self.assertNotIn(k, env)
        self.assertEqual(env["PM_LAUNCH_SOURCE"], "solo-launch")

    def test_project_of_another_config_dir(self):
        other = os.path.join(self.dir, "home", ".claude-company")
        os.makedirs(os.path.join(other, "skills", "solo"))
        open(os.path.join(other, "skills", "solo", "SKILL.md"), "w").close()
        with open(os.path.join(self.pm, "vega", "project.yaml"), "a") as fh:
            fh.write("claude_config_dir: ~/.claude-company\n")
        r = self.run_("--project", "vega", "vega-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.call()["env"]["CLAUDE_CONFIG_DIR"], other)
        self.assertIn("warning: the shift runs under", r.stdout)

    def test_managed_settings_without_bypass_get_auto_mode(self):
        other = os.path.join(self.dir, "home", ".claude-work")
        os.makedirs(os.path.join(other, "skills", "solo"))
        open(os.path.join(other, "skills", "solo", "SKILL.md"), "w").close()
        with open(os.path.join(other, "remote-settings.json"), "w") as fh:
            fh.write('{"permissions":{"disableBypassPermissionsMode":"disable"}}')
        with open(os.path.join(self.pm, "vega", "project.yaml"), "a") as fh:
            fh.write("claude_config_dir: ~/.claude-work\n")
        r = self.run_("--project", "vega", "vega-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        argv = self.call()["argv"]
        self.assertEqual(argv[:2], ["--permission-mode", "auto"])
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertIn("disable bypass", r.stdout)

    def test_repo_from_cwd_finds_the_project_and_model_and_name(self):
        sub = os.path.join(self.repo, "src")
        os.makedirs(sub)
        r = self.run_("--model", "opus", "--name", "night", "PROJ-123", cwd=sub)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.call()
        self.assertEqual(c["cwd"], self.repo)
        self.assertIn("project: vega", r.stdout)
        self.assertEqual(c["argv"][5:9], ["--model", "opus", "--name", "night"])

    def test_worktree_slot_belongs_to_the_main_checkouts_project(self):
        slot = os.path.join(self.dir, "slot")
        self.git("worktree", "add", "-q", "--detach", slot)
        r = self.run_("vega-1", cwd=slot)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.call()["cwd"], slot)
        self.assertIn("project: vega", r.stdout)

    def test_unknown_repo_still_launches(self):
        with open(os.path.join(self.pm, "vega", "project.yaml"), "w") as fh:
            fh.write("name: Vega\npath: /elsewhere\n")
        r = self.run_("--repo", self.repo, "some pasted task")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.call()["argv"][5:7], ["--name", "solo-repo"])

    def test_ask_rules_with_a_mirror_add_setting_sources(self):
        perms = {"permissions": {"ask": ["Bash(pnpm test:*)"], "deny": ["Bash(rm:*)"]}}
        self.write(".claude/settings.json", json.dumps(perms))
        self.write(".claude/settings.local.json", json.dumps({"permissions": {"deny": ["Bash(rm:*)", "x"]}}))
        self.commit()
        r = self.run_("--project", "vega", "vega-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.call()["argv"][5:7], ["--setting-sources", "user,local"])

    def test_envrc_above_the_checkout_goes_through_direnv(self):
        fake = os.path.join(self.dir, "direnv")
        with open(fake, "w") as fh:
            fh.write('#!/bin/bash\n[ "$1" = exec ] || exit 9\necho "$2" > "$FAKE_DIR/direnv-dir"\nshift 2\n'
                     'export FROM_ENVRC=1 PM_SLOT_PORT=5181\nexec "$@"\n')
        os.chmod(fake, 0o755)
        self.env["SOLO_DIRENV_BIN"] = fake
        self.assertEqual(self.run_("--project", "vega", "vega-1").returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "direnv-dir")))  # no .envrc: direnv not used
        self.write(".envrc", "export PM_SLOT_PORT=5181\n", root=self.dir)  # ABOVE the repo, like a client dir
        r = self.run_("--project", "vega", "vega-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("loaded through direnv exec", r.stdout)
        with open(os.path.join(self.dir, "direnv-dir")) as fh:
            self.assertEqual(fh.read().strip(), self.repo)
        self.assertEqual(self.call()["env"].get("PM_SLOT_PORT"), "5181")
        self.assertIn("started: dddddddd", r.stdout)

    # --- who gets the report
    def test_given_report_to_is_kept(self):
        self.run_("--project", "vega", "vega-1", "--report-to", "off")
        self.assertTrue(self.call()["argv"][-1].endswith("/solo vega-1 --report-to off"))

    def test_no_calling_session_leaves_it_to_the_tracker(self):
        os.remove(os.path.join(self.dir, "sessions", f"{os.getpid()}.json"))
        r = self.run_("--project", "vega", "vega-1")
        self.assertEqual(self.call()["argv"][-1], "/solo vega-1")
        self.assertIn("report-to: as the tracker says", r.stdout)

    def test_report_to_line_takes_a_session_id(self):
        r = self.run_("line", ID_ME, script="report_to.py")
        self.assertEqual(r.stdout.strip(), f"report-to: {ID_ME} lead")
        self.assertEqual(self.run_("line", ID_BG, script="report_to.py").returncode, 1)

    # --- refusals: nothing may start
    def refused(self, r, text):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(text, r.stdout + r.stderr)
        self.assertFalse(self.started())

    def test_refuses_a_dirty_tree(self):
        self.write("b.txt", "b\n")
        self.refused(self.run_("--project", "vega", "vega-1"), "REFUSED: 1 uncommitted change(s)")

    def test_refuses_ask_rules_without_a_full_mirror(self):
        self.write(".claude/settings.json", json.dumps({"permissions": {"ask": ["a"], "deny": ["d1", "d2"]}}))
        self.commit()
        self.refused(self.run_("--project", "vega", "vega-1"), "no readable .claude/settings.local.json")
        self.write(".claude/settings.local.json", json.dumps({"permissions": {"deny": ["d1"]}}))
        self.commit()
        self.refused(self.run_("--project", "vega", "vega-1"), "1 shared deny rule(s) missing")

    def marker(self, started):
        state = os.path.join(self.pm, "vega", ".shift", f"2026-01-01-{ID_BG}.md")
        self.write(f".claude/solo/{ID_BG}.active", f"# marker\nSHIFT_ID={ID_BG}\nSTATE_FILE={state}\n"
                   f"MAX_HOURS=4\nSTARTED={int(started)}\n", root=os.path.join(self.dir, "home"))

    def test_refuses_while_a_shift_runs_in_the_checkout_but_not_in_another(self):
        import time
        self.shift("open 2026-01-01T10:00")
        self.marker(time.time() - 3600)
        self.refused(self.run_("--project", "vega", "vega-1"), "a shift is running in this checkout")
        self.shift("open 2026-01-01T10:00", repo="/another/slot")
        self.assertEqual(self.run_("--project", "vega", "vega-1").returncode, 0)

    def test_an_open_shift_nobody_runs_is_a_warning(self):
        import time
        self.shift("open 2026-01-01T10:00")
        for started in (None, time.time() - 7 * 3600):  # no marker, then a stale one
            if started:
                self.marker(started)
            r = self.run_("--project", "vega", "vega-1")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("warning: an earlier shift of this checkout was never closed", r.stdout)

    def test_resume_needs_an_open_shift_and_adds_no_report_to(self):
        self.shift("closed 2026-01-01T12:00")
        self.refused(self.run_("--project", "vega", "resume"), "nothing to resume")
        self.shift("open 2026-01-01T10:00")
        self.write("half-done.txt", "work of the stopped task\n")  # a dirty tree does not stop a resume
        r = self.run_("--project", "vega", "resume")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.call()["argv"][-1], "/solo resume")

    def test_refuses_bad_input(self):
        self.refused(self.run_("--project", "vega"), "nothing to run")
        self.refused(self.run_("--project", "nope", "x-1"), "no pm project 'nope'")
        self.refused(self.run_("x-1", cwd=self.dir), "is not a git checkout")
        self.refused(self.run_("--project", "vega", "a\nb"), "one line")
        self.refused(self.run_("--project", "vega", "--model", "o;rm", "x-1"), "model")

    def test_refuses_a_config_dir_without_the_skill(self):
        os.remove(os.path.join(self.cfg, "skills", "solo", "SKILL.md"))
        self.refused(self.run_("--project", "vega", "vega-1"), "no solo skill under")

    def test_dry_run_starts_nothing(self):
        r = self.run_("--project", "vega", "--dry-run", "vega-1")
        self.assertEqual(r.returncode, 0)
        self.assertIn("dry-run: nothing started", r.stdout)
        self.assertIn('"--bg", "/solo vega-1 --report-to', r.stdout)
        self.assertFalse(self.started())

    def test_a_claude_that_fails_is_an_error_with_its_words(self):
        self.env["FAKE_FAIL"] = "1"
        r = self.run_("--project", "vega", "vega-1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("printed no session id: Not logged in", r.stderr)

    # --- closing a shift (shift-close.sh) is what makes it "not open" for the checks above
    def test_shift_close_sets_the_heading_and_stale_does_not(self):
        import time
        solo = os.path.join(self.dir, "home", ".claude", "solo")
        state = os.path.join(self.pm, "vega", ".shift", f"2026-01-01-{ID_BG}.md")
        self.env["SOLO_DIR"] = solo
        for args, started, want in (("--stale",), time.time() - 9 * 3600, "## Status: open"), \
                                    ((ID_BG,), time.time() - 600, "## Status: closed 20"):
            self.shift("open 2026-01-01T10:00")
            self.marker(started)
            r = self.run_(*args, script="shift-close.sh")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse(os.path.exists(os.path.join(solo, f"{ID_BG}.active")))
            with open(state) as fh:
                self.assertIn(want, fh.read())
        self.assertEqual(self.run_("--project", "vega", "vega-1").returncode, 0)
        self.assertNotIn("never closed", self.run_("--project", "vega", "--dry-run", "vega-2").stdout)

    def test_closing_the_old_marker_of_a_resumed_shift_leaves_it_open(self):
        import time
        solo = os.path.join(self.dir, "home", ".claude", "solo")
        state = os.path.join(self.pm, "vega", ".shift", f"2026-01-01-{ID_BG}.md")
        self.env["SOLO_DIR"] = solo
        self.shift("open 2026-01-01T10:00")
        with open(state, "a") as fh:
            fh.write("- 2026-01-01 10:01 task-start vega-2 epoch=1\n")  # an open task
        self.marker(time.time() - 600)
        self.write(f".claude/solo/{ID_ME}.active", f"SHIFT_ID={ID_ME}\nSTATE_FILE={state}\nMAX_HOURS=4\n"
                   f"STARTED={int(time.time())}\n", root=os.path.join(self.dir, "home"))
        r = self.run_(ID_BG, script="shift-close.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("the shift goes on under", r.stdout)
        self.assertEqual(os.listdir(solo), [f"{ID_ME}.active"])
        with open(state) as fh:
            self.assertIn("## Status: open", fh.read())

    # --- status
    def test_status(self):
        r = self.run_("status", "dddddddd")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("session: dddddddd · solo-vega · working", r.stdout)
        self.assertIn("shift: no state file yet", r.stdout)
        self.shift("open 2026-01-01T10:00")
        out = self.run_("status", "dddddddd").stdout
        self.assertIn("shift: open 2026-01-01T10:00 · ", out)
        self.assertIn("  vega-2 · 10:00 · step 3 · doing", out)
        self.assertEqual(self.run_("status", "zzzzzzzz").returncode, 1)


if __name__ == "__main__":
    sys.exit(unittest.main())
