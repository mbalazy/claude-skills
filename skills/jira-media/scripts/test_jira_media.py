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
HEIC = [{"id": "4", "filename": "IMG_1.HEIC", "mimeType": "image/heic", "size": 2000,
         "created": "2026-01-02", "author": "Reporter One", "content": "https://example.invalid/4"}]


def _adf(*nodes):
    return {"type": "doc", "content": [{"type": "paragraph", "content": list(nodes)}]}


def _link(url, text="link"):
    return {"type": "text", "text": text, "marks": [{"type": "link", "attrs": {"href": url}}]}


# A whole issue (the dict form of JIRA_MEDIA_FAKE_ATTACHMENTS), in Cloud's ADF.
WITH_LINKS = {
    "attachments": [],
    "description": _adf(
        {"type": "inlineCard", "attrs": {"url": "https://example.slack.com/archives/C0ABC/p1700000000123456"}},
        _link("https://acme.example.invalid/browse/ACME-2"),
        _link("https://github.com/org/repo/pull/7"),
        {"type": "text", "text": "design: https://www.figma.com/board/abc/x"}),
    "comments": [
        _adf(_link("https://drive.google.com/file/d/abc/view"),
             _link("https://example.slack.com/archives/C0ABC/p1700000000123456")),  # repeated: listed once
        {"type": "doc", "content": [{"type": "mediaSingle", "content": [
            {"type": "media", "attrs": {"type": "external", "url": "https://private-user-images.githubusercontent.com/1/x.png"}}]}]},
    ],
}
TEXT_ONLY = {"attachments": [], "description": _adf(_link("https://github.com/org/repo/pull/7")), "comments": []}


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

    def test_env_file_value_from_a_command(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.env")
        marker = os.path.join(d, "ran")
        pathlib.Path(p).write_text('JIRA_URL=https://a.example.invalid\nJIRA_API_TOKEN="$(printf \'%s\' abc)"\n'
                                   f"JIRA_USERNAME='$(literal)'\nOTHER=$(touch {marker})\n")
        env = jm._read_env_file(p)
        self.assertEqual((env["JIRA_API_TOKEN"], env["JIRA_USERNAME"]), ("abc", "$(literal)"))
        self.assertFalse(os.path.exists(marker))
        pathlib.Path(p).write_text('JIRA_API_TOKEN="$(true)"\n')
        with self.assertRaises(ValueError):
            jm._read_env_file(p)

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
        self.assertIn("ACME-1 has material outside the issue text.\n- Videos: 2 attachment(s)", ctx["additionalContext"])
        self.assertIn("screen recording.MOV (16.9 MB, 2026-01-02, Reporter One)", ctx["additionalContext"])
        self.assertIn("args `ACME-1 --server jira-acme`", ctx["additionalContext"])
        self.assertNotIn("Slack", ctx["additionalContext"], "no Slack link, no Slack wording")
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
        self.assertEqual(Env(attachments=[]).hook(payload())[1], "", "no attachments, no links")
        self.assertEqual(Env(attachments=TEXT_ONLY).hook(payload())[1], "", "only links nobody needs to open")
        self.assertEqual(Env().hook({**payload(), "tool_input": {}})[1], "", "no issue key")

    def test_images_point_at_the_mcp_tool_and_heic_at_fetch(self):
        out = Env(attachments=IMAGE + HEIC).hook(payload())[1]
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Images: 2 attachment(s): shot.png, IMG_1.HEIC", ctx)
        self.assertIn("`mcp__jira-acme__jira_get_issue_images` with issue_key ACME-1", ctx)
        self.assertIn("It skips HEIC (1: IMG_1.HEIC)", ctx)
        self.assertIn("fetch ACME-1 --server jira-acme --heic", ctx)
        self.assertNotIn("Skill tool", ctx, "images alone need no video agent")

    def test_slack_and_outside_sources(self):
        ctx = json.loads(Env(attachments=WITH_LINKS).hook(payload())[1])["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Slack: 1 linked message(s)/thread(s): https://example.slack.com/archives/C0ABC/p1700000000123456 (description)", ctx)
        self.assertIn("have the Slack threads watched", ctx)
        self.assertIn("args `ACME-1 --server jira-acme`", ctx)
        self.assertIn("Not opened, may hold recordings, screenshots or files: 2 outside source(s)", ctx)
        self.assertIn("Google Drive https://drive.google.com/file/d/abc/view (comment 1)", ctx)
        self.assertIn("GitHub image", ctx)
        self.assertIn("Tell the user explicitly", ctx)
        self.assertIn("Documents and designs linked: 1: Figma https://www.figma.com/board/abc/x (description)", ctx)
        self.assertNotIn("acme.example.invalid/browse", ctx, "links to this Jira are not outside sources")
        self.assertNotIn("github.com/org/repo/pull", ctx, "a pull request is not material")


    def test_error_is_logged_not_raised(self):
        e = Env()
        code, out, err = e.hook(payload(server="jira-broken"))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("could not check ACME-1", out)
        self.assertIn("jira-broken ACME-1", pathlib.Path(e.work, "hook.log").read_text())

    def test_garbage_stdin(self):
        e = Env()
        env = dict(os.environ, JIRA_MEDIA_CONFIG=e.cfg)
        r = subprocess.run([sys.executable, SCRIPT, "hook"], input="not json", capture_output=True, text=True, env=env)
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class LinkTests(unittest.TestCase):
    def test_classify(self):
        j = "https://acme.example.invalid"
        self.assertEqual(jm.classify("https://drive.google.com/drive/u/0/folders/x", j), ("file", "Google Drive"))
        self.assertEqual(jm.classify("https://www.loom.com/share/abc", j), ("file", "Loom"))
        self.assertEqual(jm.classify("https://youtu.be/abc", j), ("file", "YouTube"))
        self.assertEqual(jm.classify("https://acme-my.sharepoint.com/:v:/x", j), ("file", "SharePoint / OneDrive"))
        self.assertEqual(jm.classify("https://github.com/user-attachments/assets/1", j), ("file", "GitHub attachment"))
        self.assertIsNone(jm.classify("https://github.com/org/repo/pull/1", j))
        self.assertEqual(jm.classify("https://www.figma.com/board/abc", j), ("doc", "Figma"))
        self.assertEqual(jm.classify("https://acme.example.invalid/wiki/spaces/X", j), ("doc", "Confluence"))
        self.assertIsNone(jm.classify("https://acme.example.invalid/browse/ACME-2", j))
        self.assertEqual(jm.classify("https://cdn.example.org/a/b/clip.MP4?x=1", j), ("file-url", "cdn.example.org"))
        self.assertIsNone(jm.classify("https://app.example.org/logs?q=1", j))
        self.assertIsNone(jm.classify("https://github.com/org/repo/blob/abc/src/fr-FR.json#L114", j), "code file")
        self.assertEqual(jm.classify("https://github.com/org/repo/blob/abc/docs/diagram.png", j), ("file-url", "github.com"))
        self.assertEqual(jm.classify("https://example.slack.com/archives/C1/p1700000000123456", j), ("slack", "Slack"))
        self.assertIsNone(jm.classify("https://example.slack.com/team/U1", j), "a profile link is not a thread")

    def test_slack_target(self):
        self.assertEqual(jm.slack_target("https://example.slack.com/archives/C0AB/p1700000000123456"),
                         {"channel_id": "C0AB", "message_ts": "1700000000.123456"})
        self.assertEqual(jm.slack_target("https://example.slack.com/archives/C0AB/p1700000100654321?thread_ts=1700000000.123456&cid=C0AB"),
                         {"channel_id": "C0AB", "message_ts": "1700000000.123456", "reply_ts": "1700000100.654321"})
        self.assertEqual(jm.slack_target("https://example.slack.com/files/U1/F0FAKE00001/rec.mp4"), {"file_id": "F0FAKE00001"})

    def test_links_from_adf_and_wiki_text(self):
        got = jm.issue_links(WITH_LINKS, "https://acme.example.invalid")
        self.assertEqual([s["where"] for s in got["slack"]], ["description"])
        self.assertEqual(sorted(o["kind"] for o in got["outside"]), ["doc", "embedded image", "file"])
        wiki = {"attachments": [], "description": "see [video|https://www.dropbox.com/s/x/a.mov] and https://example.slack.com/archives/C9/p1700000000123456.",
                "comments": ["also https://drive.google.com/file/d/z"]}
        got = jm.issue_links(wiki)
        self.assertEqual(got["slack"][0]["url"], "https://example.slack.com/archives/C9/p1700000000123456", "trailing dot stripped")
        self.assertEqual([o["service"] for o in got["outside"]], ["Dropbox", "Google Drive"])


class HeicTests(unittest.TestCase):
    def test_heic_to_jpg(self):
        if subprocess.run(["which", "sips"], capture_output=True).returncode != 0:
            self.skipTest("sips not available (not macOS)")
        d = tempfile.mkdtemp()
        png, heic = os.path.join(d, "a.png"), os.path.join(d, "blob.bin")
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=64x64",
                            "-frames:v", "1", png], capture_output=True)
        if r.returncode != 0:
            self.skipTest("ffmpeg not available")
        subprocess.run(["sips", "-s", "format", "heic", png, "--out", heic], capture_output=True)
        if not os.path.getsize(heic):
            self.skipTest("sips cannot write HEIC here")
        jpg = jm.heic_to_jpg(heic)
        self.assertEqual(jpg, heic + ".jpg")
        with open(jpg, "rb") as f:
            self.assertEqual(f.read(3), b"\xff\xd8\xff", "a JPEG")


if __name__ == "__main__":
    unittest.main(verbosity=1)
