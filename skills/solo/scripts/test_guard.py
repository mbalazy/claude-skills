#!/usr/bin/env python3
"""Run: python3 test_guard.py   (stdlib only; builds a throwaway git repo)"""
import os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard

OFF = {"PUSH": "0", "PR": "0", "BASE": "main"}
PUSH = {"PUSH": "1", "PR": "0", "BASE": "main"}
PR = {"PUSH": "1", "PR": "1", "BASE": "main"}


def sh(d, *a):
    subprocess.run(a, cwd=d, check=True, capture_output=True)


class Repo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = cls.d = os.path.realpath(cls.tmp.name)
        sh(d, "git", "init", "-q", "-b", "main")
        sh(d, "git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "init")
        os.makedirs(os.path.join(d, "sub"))
        with open(os.path.join(d, "sub", "f"), "w") as f:
            f.write("a\n" * 5)
        sh(d, "git", "add", "-A")
        sh(d, "git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "f")
        sh(d, "git", "switch", "-q", "-c", "feat")
        with open(os.path.join(d, "sub", "f"), "w") as f:
            f.write("b\n" * 60)   # 65 changed lines, uncommitted

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def blocked(self, cmd, flags=OFF):
        self.assertIsNotNone(guard.check_bash(cmd, flags, self.d), f"should be BLOCKED: {cmd}")

    def allowed(self, cmd, flags=OFF):
        self.assertIsNone(guard.check_bash(cmd, flags, self.d), f"should PASS: {cmd}")

    def test_push_shapes_blocked(self):
        for c in ["git push", "git push origin feat", "GH_TOKEN=$(gh auth token --user a) git push origin x",
                  "direnv exec . git push", "(git push)", "{ git push; }", "echo $(git push)", "echo `git push`",
                  'bash -c "git push"', "if true; then git push; fi", "! git push", "sleep 1 & git push",
                  "timeout -s KILL 5 git push", "echo x | xargs git push", "git \\\npush", "cd sub && git push",
                  "git -C . push", "nice -n 15 git push", "env -u X git push", "eval git push",
                  "bash <<'EOF'\ngit push\nEOF"]:
            self.blocked(c)

    def test_push_with_flag(self):
        self.allowed("git push -u origin feat", PUSH)
        for c in ["git push -f origin feat", "git push -uf origin feat", "git push --force-with-lease", "git push --mirror",
                  "git push origin :feat", "git push origin +feat", "git push --delete origin feat",
                  "git push origin HEAD:main", "git push origin main", "git push origin feat:refs/heads/main"]:
            self.blocked(c, PUSH)

    def test_words_in_quotes_pass(self):
        for c in ["git commit -m 'note: git push is off; gh pr create later'",
                  'scripts/note.sh st "wanted: commit; git push origin feat"',
                  'rg "x|git push origin" .',
                  "cat > /tmp/record.md <<'EOF'\nblocked call: git push origin feat\nEOF",
                  "git log --oneline | head", "git status --porcelain", "git commit -am x && git log -1"]:
            self.allowed(c)

    def test_forge(self):
        for c in ["gh pr create", "gh -R o/r pr create", "gh pr -R o/r create", "gh pr create --repo=o/r",
                  "GH_TOKEN=$(gh auth token --user a) gh pr create", "direnv exec . gh pr create", "glab mr create"]:
            self.blocked(c)
            self.allowed(c, PR)
        for c in ["gh pr merge 1", "gh pr comment 1 -b x", "gh issue create", "gh release create v1", "glab mr merge 1",
                  "gh api -X POST repos/o/r/pulls", "gh api repos/o/r/issues -f title=x", "gh api --method=DELETE x"]:
            self.blocked(c, PR)
        for c in ["gh pr view 1 --comments", "gh pr list", "gh api repos/o/r/pulls/1/comments", "gh pr checks 1",
                  "gh api graphql -f query='{viewer{login}}'", "gh auth token --user a"]:
            self.allowed(c)

    def test_destructive_git(self):
        for c in ["git reset --hard HEAD~1", "git clean -fd", "git stash drop", "git branch -D x", "git branch -Df x",
                  "git branch -f main feat", "git checkout -f", "git switch -f main", "git switch --discard-changes main",
                  "git checkout -- sub/f", "git checkout .", "git checkout sub/f", "git checkout HEAD sub/f",
                  "git restore sub/f", "cd sub && git checkout -- f", "git switch main && git merge feat",
                  "git checkout main; git pull"]:
            self.blocked(c)
        for c in ["git switch -c other", "git checkout feat", "git merge main", "git rebase main", "git pull origin main",
                  "git restore --staged sub/f", "git stash push -u -m x", "git branch --list", "git branch -vv",
                  "git switch --detach", "git merge --abort"]:
            self.allowed(c)

    def test_pm_cli(self):
        for c in ["pm done proj a-1", "pm mv proj a-1 done", "pm mv proj a-1 archived", "pm add proj x"]:
            self.blocked(c)
        for c in ["pm show a-1", "pm mv proj a-1 doing", "pm session-id", "pm executor show proj", "pm context"]:
            self.allowed(c)


class Mcp(unittest.TestCase):
    def test_pm(self):
        d = lambda t, i: guard.decide(t, i, OFF)
        self.assertIsNotNone(d("mcp__pm__pm_move_task", {"new_status": "done"}))
        self.assertIsNotNone(d("mcp__pm__pm_move_task", {"status": "archived"}))
        self.assertIsNotNone(d("mcp__pm__pm_update_task", {"status": "Done"}))
        self.assertIsNotNone(d("mcp__pm__pm_add_task", {}))
        self.assertIsNotNone(d("mcp__pm-vps__pm_delete_task", {}))
        self.assertIsNone(d("mcp__pm__pm_move_task", {"new_status": "doing"}))
        self.assertIsNone(d("mcp__pm__pm_update_task", {"brief": "x"}))
        self.assertIsNone(d("mcp__pm__pm_journal_add", {}))

    def test_external(self):
        block = ["mcp__slack__slack_send_message", "mcp__notion-acme__API-update-page-markdown",
                 "mcp__azure-devops__repo_create_pull_request", "mcp__datadog-mcp__execute_code_write",
                 "mcp__claude-artifacts__db_write", "mcp__x__resolve_comment", "mcp__jira-acme__jira_add_comment",
                 "mcp__linear__save_issue", "mcp__google-chat__mark_as_read", "mcp__x__createIssue",
                 "mcp__datadog-mcp__upsert_datadog_dashboard", "mcp__x__reply_comment"]
        allow = ["mcp__jira-acme__jira_get_issue", "mcp__slack__conversations_history", "mcp__notion-acme__API-post-search",
                 "mcp__figma-acme__create_session", "mcp__context7__resolve-library-id", "mcp__x__resolve-library-id",
                 "mcp__playwright__browser_click", "mcp__claude-in-chrome__form_input", "mcp__x__read_comments",
                 "mcp__datadog-mcp__search_datadog_logs", "mcp__x__aggregate_events", "mcp__linear__list_comments"]
        for t in block:
            self.assertEqual(guard.classify_mcp(t)[0], "block", t)
        for t in allow:
            self.assertEqual(guard.classify_mcp(t)[0], "allow", t)

    def test_monitor_is_checked(self):
        self.assertIsNotNone(guard.decide("Monitor", {"command": "git push"}, OFF))


class Scope(unittest.TestCase):
    """main(): which calls a marker makes the guard look at."""

    def run_hook(self, marker, payload):
        import io, json
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "s1.active"), "w") as f:
                f.write(marker)
            old_dir, old_in, old_err = guard.MARKER_DIR, sys.stdin, sys.stderr
            guard.MARKER_DIR, sys.stdin, sys.stderr = d, io.StringIO(json.dumps(payload)), io.StringIO()
            try:
                return guard.main()
            finally:
                guard.MARKER_DIR, sys.stdin, sys.stderr = old_dir, old_in, old_err

    def test_scopes(self):
        import time
        now = int(time.time())
        push = {"session_id": "s1", "tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": "/tmp"}
        worker = dict(push, agent_id="a1")
        session = f"PUSH=0\nMAX_HOURS=4\nSTARTED={now}\n"
        workers = session + "SCOPE=workers\n"
        stale = f"PUSH=0\nMAX_HOURS=4\nSTARTED={now - 7 * 3600}\n"
        self.assertEqual(self.run_hook(session, push), 2)            # the session is the shift
        self.assertEqual(self.run_hook(session, worker), 2)          # and so are its subagents
        self.assertEqual(self.run_hook(workers, push), 0)            # a coordinator is not checked
        self.assertEqual(self.run_hook(workers, worker), 2)          # its workers are
        self.assertEqual(self.run_hook(stale, push), 0)              # a stale marker frees its own session
        self.assertEqual(self.run_hook(stale + "SCOPE=workers\n", worker), 2)   # never a worker
        self.assertEqual(self.run_hook(session, dict(push, session_id="other")), 0)


if __name__ == "__main__":
    unittest.main()
