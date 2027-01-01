#!/usr/bin/env python3
"""The markdown of orchestrating and reviewing-runs against the files and scripts it names.
Run: python3 test_docs.py

A file that moved or an option a script does not take costs a run at the moment the
session trusts the text most, right after a compaction. `problems(root)` returns what is
wrong in a `skills` directory; each rule is also run on a copy broken on purpose."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "orchestrating", "scripts"))
import recorder
import run_numbers

SKILLS = ("orchestrating", "reviewing-runs")
SCRIPTS = {"recorder.py": "orchestrating", "review_numbers.py": "reviewing-runs", "open_entries.py": "reviewing-runs"}
PATH = re.compile(r"((?:<[^<>\n]+>/|\.\./)*)((?:[\w-]+/)?(?:scripts|templates|modes|reference)/[\w.-]+\.(?:md|py|sh))\b")
# orchestrating/SKILL.md comes back after a compaction cut to about 12,500 characters: what
# a session needs then must not move down, and the whole must not grow. In characters.
LIMITS = {"orchestrating/SKILL.md": 16736, "reviewing-runs/SKILL.md": 9000}
BEFORE_THE_CUT = ("recorder.py ledger", "templates/report.md", "--resume", "## Boundaries", "## The run ledger", "## Step 2", "## Step 3", "Never send a reminder")
CUT = 12000


def read(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8") as f:
        return f.read()


def files(root):
    for skill in SKILLS:
        for folder, _, names in os.walk(os.path.join(root, skill)):
            yield from (os.path.relpath(os.path.join(folder, n), root) for n in sorted(names) if n.endswith(".md"))


def missing_paths(root):
    out = []
    for rel in files(root):
        for prefix, path in PATH.findall(read(root, rel)):
            skill = {"": rel.split(os.sep)[0], "<skill>/": rel.split(os.sep)[0], "<orchestrating>/": "orchestrating"}.get(prefix)
            full = (os.path.join(root, os.path.dirname(rel), prefix, path) if prefix.startswith("..") else skill and os.path.join(root, skill, path))
            if not full or not os.path.isfile(full):
                out.append(f"path: {rel} names {prefix}{path}, which is not there")
    return out


def calls(text):
    """[(script, arguments)] of every call shown in a fence or in backticks."""
    spans = [line for block in re.findall(r"(?ms)^```\w*\n(.*?)^```", text) for line in block.splitlines()]
    spans += [" ".join(s.split()) for s in re.findall(r"`([^`]+)`", re.sub(r"(?ms)^```.*?^```", "", text))]
    return [(m.group(1), m.group(2)) for s in spans for m in [re.search(rf"(?<![\w-])({'|'.join(map(re.escape, SCRIPTS))})\b(.*)", s)] if m]


def unknown_options(root):
    out, helps = [], {}
    for rel in files(root):
        for script, args in calls(read(root, rel)):
            command = (args.split() or [""])[0] if script == "recorder.py" else ""
            if (script, command) not in helps:
                # note takes its kind first; --help alone answers for all of them
                r = subprocess.run([sys.executable, os.path.join(root, SCRIPTS[script], "scripts", script), *([command] if command else []), "--help"],
                                   capture_output=True, text=True)
                helps[script, command] = r.stdout.split("usage:", 1)[-1] if r.returncode == 0 else None
            known = helps[script, command]
            if known is None:
                out.append(f"command: {rel} shows {script} {command}, which the script does not take")
                continue
            for option in re.findall(r"(?<![\w-])--[a-z][\w-]*", args):
                if not re.search(rf"{option}(?![\w-])", known):
                    out.append(f"option: {rel} shows {script} {command} {option}, which the script does not take")
    return out


def sizes(root):
    out = [f"size: {rel} is {len(read(root, rel))} characters, the limit is {limit}" for rel, limit in LIMITS.items() if len(read(root, rel)) > limit]
    top = read(root, "orchestrating/SKILL.md")[:CUT]
    return out + [f"cut: {part!r} is not in the first {CUT} characters of orchestrating/SKILL.md" for part in BEFORE_THE_CUT if part not in top]


def kinds(root):
    """The kinds SKILL.md lists are the recorder's."""
    shown = re.search(r"`recorder\.py note <kind>[^`]*`(.*?)\n- ", read(root, "orchestrating/SKILL.md"), re.S)
    named = set(re.findall(r"`([a-z-]+)`", shown.group(1))) if shown else set()
    return [f"kind: {k} is in only one of orchestrating/SKILL.md and recorder.py" for k in sorted(named ^ set(recorder.KINDS))]


def problems(root):
    return missing_paths(root) + unknown_options(root) + sizes(root) + kinds(root)


class Docs(unittest.TestCase):
    maxDiff = None

    def broken(self, rel, old, new):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name in os.listdir(ROOT):
            if name in SKILLS:
                shutil.copytree(os.path.join(ROOT, name), os.path.join(tmp.name, name), ignore=shutil.ignore_patterns("__pycache__"))
            else:
                os.symlink(os.path.join(ROOT, name), os.path.join(tmp.name, name))
        text = read(tmp.name, rel)
        self.assertIn(old, text)
        with open(os.path.join(tmp.name, rel), "w", encoding="utf-8") as f:
            f.write(text.replace(old, new, 1))
        return problems(tmp.name)

    def test_the_skills_as_they_are(self):
        self.assertEqual(problems(ROOT), [])

    def test_the_rules_look_at_something(self):
        shown = [c for rel in files(ROOT) for c in calls(read(ROOT, rel))]
        self.assertEqual({s for s, _ in shown}, set(SCRIPTS))
        self.assertEqual({a.split()[0] for s, a in shown if s == "recorder.py" and a.strip()}, {"open", "note", "ledger", "close", "show"})
        self.assertGreater(sum(len(PATH.findall(read(ROOT, rel))) for rel in files(ROOT)), 15)

    def test_each_rule_on_a_broken_copy(self):
        for rel, old, new, says in (
                ("orchestrating/SKILL.md", "templates/brief.md", "templates/briefs.md", "path:"),
                ("reviewing-runs/SKILL.md", "modes/session.md", "modes/plain.md", "path:"),
                ("reviewing-runs/modes/orchestrated.md", "<orchestrating>/scripts", "<orch>/scripts", "path:"),
                ("orchestrating/SKILL.md", "--topic <words>", "--title <words>", "option:"),
                ("orchestrating/SKILL.md", "`recorder.py open <run folder>\n--resume`", "`recorder.py open <run folder>\n--continue`", "option:"),
                ("reviewing-runs/SKILL.md", "[--project <slug>]\n```", "[--slug <slug>]\n```", "option:"),
                ("reviewing-runs/modes/orchestrated.md", "recorder.py show 10", "recorder.py print 10", "command:"),
                ("orchestrating/SKILL.md", "`promise`", "`promised`", "kind:"),
                ("reviewing-runs/SKILL.md", "\n# ", "\n" + "x" * 9000 + "\n# ", "size:")):
            with self.subTest(new[:40]):
                found = self.broken(rel, old, new)
                self.assertTrue(found)
                self.assertTrue(all(f.startswith(says) for f in found), found)
        found = self.broken("orchestrating/SKILL.md", "## The run ledger", "x" * 9000 + "\n## The run ledger")
        self.assertEqual({f.split(":")[0] for f in found}, {"size", "cut"})

    def test_the_names_and_the_last_line_of_a_review_are_what_the_numbers_read(self):
        brief = read(ROOT, "orchestrating/templates/brief.md")
        for text in (brief, read(ROOT, "orchestrating/SKILL.md")):
            self.assertIn("`reviewer-<piece>-r<n>`", text)
        self.assertEqual(run_numbers.REVIEWER.match("reviewer-api-v2-r1").groups(), ("api-v2", "1"))
        self.assertIn("\nFINDINGS: <n>\n", brief)
        self.assertEqual(run_numbers.findings(["1. a\nFINDINGS: 7"]), 7)


if __name__ == "__main__":
    unittest.main()
