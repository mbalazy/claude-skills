#!/usr/bin/env python3
"""Offline tests for jira_media.py: config parsing, credentials, the hook's contract.
No network, no Jira: attachments come from JIRA_MEDIA_FAKE_ATTACHMENTS.

    python3 test_jira_media.py
"""
import json, os, pathlib, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "jira_media.py")
sys.path.insert(0, HERE)
import jira_media as jm  # noqa: E402

VIDEOS = [
    {"id": "1", "filename": "screen recording.MOV", "mimeType": "video/quicktime", "size": 16_900_000,
     "created": "2026-01-02", "author": "Reporter One", "content": "https://example.invalid/1"},
    {"id": "2", "filename": "clip.mp4", "mimeType": "video/mp4", "size": 7_600_000,
     "created": "2026-01-03", "author": "Reporter Two", "content": "https://example.invalid/2"},
]
IMAGE = [{"id": "3", "filename": "shot.png", "mimeType": "image/png", "size": 1000,
          "created": "2026-01-02", "author": "Reporter One", "content": "https://example.invalid/3"}]


class Env:
    def __init__(self, attachments=VIDEOS, config=True):
        self.dir = tempfile.mkdtemp()
        self.work = os.path.join(self.dir, "work")
        envf = os.path.join(self.dir, "jira.env")
        with open(envf, "w") as f:
            f.write("JIRA_URL=https://acme.example.invalid/\nJIRA_USERNAME=bot@example.com\nJIRA_API_TOKEN='t0k'\n")
        self.cfg = os.path.join(self.dir, "config.yaml")
        if config:
            with open(self.cfg, "w") as f:
                f.write(f"# test\nwork_dir: {self.work}\nmax_mb: 50\nservers:\n"
                        f"  jira-acme: {{ env_file: {envf} }}  # inline\n"
                        f"  jira-broken:\n    env_file: {os.path.join(self.dir, 'missing.env')}\n")
        self.att = os.path.join(self.dir, "att.json")
        with open(self.att, "w") as f:
            json.dump(attachments, f)

    def hook(self, payload):
        env = dict(os.environ, JIRA_MEDIA_CONFIG=self.cfg, JIRA_MEDIA_FAKE_ATTACHMENTS=self.att)
        r = subprocess.run([sys.executable, SCRIPT, "hook"], input=json.dumps(payload),
                           capture_output=True, text=True, env=env, timeout=30)
        return r.returncode, r.stdout.strip(), r.stderr.strip()


def payload(key="ACME-1", server="jira-acme", session="s1", with_server_field=True):
    p = {"session_id": session, "hook_event_name": "PostToolUse", "cwd": "/tmp",
         "tool_name": f"mcp__{server}__jira_get_issue", "tool_input": {"issue_key": key}}
    if with_server_field:
        p["mcp_server"] = {"name": server, "source": "local"}  # the shape Claude Code sends
    return p


class ConfigTests(unittest.TestCase):
    def test_yaml_subset(self):
        cfg = jm.parse_yaml("a: 1\nb: 'x # not a comment'\nc:\n  d: { e: true, f: ~/p }\n  g: 2.5  # comment\nh: no\n")
        self.assertEqual(cfg, {"a": 1, "b": "x # not a comment", "c": {"d": {"e": True, "f": "~/p"}, "g": 2.5}, "h": False})

    def test_bad_line_names_it(self):
        with self.assertRaisesRegex(ValueError, "line 2"):
            jm.parse_yaml("a: 1\njust text\n")

    def test_credentials_basic_and_bearer(self):
        e = Env()
        cfg = jm.parse_yaml(pathlib.Path(e.cfg).read_text())
        c = jm.credentials(cfg, "jira-acme")
        self.assertEqual(c["url"], "https://acme.example.invalid")
        self.assertTrue(c["auth"].startswith("Basic "))
        with open(os.path.join(e.dir, "pat.env"), "w") as f:
            f.write("export JIRA_URL=https://dc.example.invalid\nJIRA_PERSONAL_TOKEN=abc\n")
        cfg["servers"]["dc"] = {"env_file": os.path.join(e.dir, "pat.env")}
        self.assertEqual(jm.credentials(cfg, "dc")["auth"], "Bearer abc")
        self.assertIsNone(jm.credentials(cfg, "not-listed"))

    def test_video_filter(self):
        self.assertTrue(all(jm.is_video(a) for a in VIDEOS))
        self.assertFalse(jm.is_video(IMAGE[0]))
        self.assertTrue(jm.is_video({"filename": "x.MOV", "mimeType": "application/octet-stream"}))


class HookTests(unittest.TestCase):
    def test_names_the_videos_once_per_session_and_issue(self):
        e = Env()
        code, out, _ = e.hook(payload())
        self.assertEqual(code, 0)
        ctx = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(ctx["hookEventName"], "PostToolUse")
        self.assertIn("ACME-1 has 2 video attachment(s)", ctx["additionalContext"])
        self.assertIn("screen recording.MOV (16.9 MB, 2026-01-02, Reporter One)", ctx["additionalContext"])
        self.assertIn("args `ACME-1 --server jira-acme`", ctx["additionalContext"])
        self.assertEqual(e.hook(payload())[1], "", "same session + issue: silent")
        self.assertNotEqual(e.hook(payload(session="s2"))[1], "", "another session: told again")
        self.assertNotEqual(e.hook(payload(key="ACME-2"))[1], "", "another issue: told")

    def test_server_field_as_plain_string(self):
        self.assertIn("ACME-1", Env().hook({**payload(), "mcp_server": "jira-acme"})[1])

    def test_server_from_tool_name_when_field_missing(self):
        self.assertIn("ACME-1", Env().hook(payload(with_server_field=False))[1])

    def test_silent_cases(self):
        self.assertEqual(Env().hook(payload(server="jira-other"))[1], "", "server not in config")
        self.assertEqual(Env(config=False).hook(payload())[1], "", "no config")
        self.assertEqual(Env(attachments=IMAGE).hook(payload())[1], "", "no videos")
        self.assertEqual(Env().hook({**payload(), "tool_input": {}})[1], "", "no issue key")

    def test_error_is_logged_not_raised(self):
        e = Env()
        code, out, err = e.hook(payload(server="jira-broken"))
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertIn("jira-broken ACME-1", pathlib.Path(e.work, "hook.log").read_text())

    def test_garbage_stdin(self):
        e = Env()
        env = dict(os.environ, JIRA_MEDIA_CONFIG=e.cfg)
        r = subprocess.run([sys.executable, SCRIPT, "hook"], input="not json", capture_output=True, text=True, env=env)
        self.assertEqual((r.returncode, r.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main(verbosity=1)
