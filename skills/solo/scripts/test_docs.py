#!/usr/bin/env python3
"""The markdown of solo, solo-prep and solo-retro against the files and scripts it names.
Run: python3 test_docs.py

A prompt that names a file that moved, or an option a script does not take, costs a shift
at the moment nobody is there to fix it. `problems(root)` returns what is wrong in a
`skills` directory; each rule is also run on a copy broken on purpose.

Not checked: section letters and step numbers ("loop.md section G", "step 9"), and a file
named without its folder, except a skill's own SKILL.md."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..")
SKILLS = ("solo", "solo-prep", "solo-retro")

# Names the prose uses for a skill's directory. Without a prefix a path is the skill's own.
NAMED = {"<solo>": "solo", "<prep>": "solo-prep", "<retro>": "solo-retro", "<simulator-verify>": "simulator-verify"}
OWN = ("", "<skill>", "<this skill>", "<Skill directory>", "<absolute path of this skill>")
# The config dir holds agents that are not part of these skills, or installed links.
OUTSIDE = ("<config dir>", "~/.claude")
PATH = re.compile(r"((?:(?:<[^<>\n]+>|[\w.~-]+)/)*)((?:scripts|prompts|templates|checklists|agents|reference)/[\w.-]+\.(?:md|py|sh))\b")

# Any file under a placeholder or a relative path that leads to a skill, and every SKILL.md.
LINKED = re.compile(r"((?:<[^<>\n]+>|\.\.)/(?:[\w.-]+/)*|(?<![\w./>-]))(SKILL\.md|(?<=/)[\w-]+\.(?:md|py|sh))\b")

OPTION_SCRIPTS = {"shift-open.sh": "solo", "shift-close.sh": "solo", "launch-check.sh": "solo", "runlog.py": "solo",
                  "incidents.py": "solo", "check-queue.py": "solo-prep", "retro.py": "solo-retro",
                  "state.py": "solo", "report_to.py": "solo", "note.sh": "solo", "shot.sh": "solo", "shift_counts.py": "solo"}

# How many arguments stand before the subcommand, and where the script's code names its
# subcommands. shot.sh and shift_counts.py have options only, so no bare word is right.
SUBCOMMANDS = {
    "state.py": (1, r'"([a-z-]+)": cmd_'),
    "report_to.py": (0, r'"([a-z-]+)": cmd_'),
    "note.sh": (1, r'"([a-z-]+) "\*|^  ([a-z-]+)\)'),
    "shot.sh": (0, None),
    "shift_counts.py": (0, None),
}
# note.sh takes any text. These first words have a reader: the run log, a later worker, the user.
NOTED = {"worker", "resume:", "gate", "gate-proof", "report-back"}

# After a compaction a skill comes back cut to 5,000 tokens, about 12,750 characters of this
# text; a Bash output over 30,000 characters comes back as a 2,000-character preview.
LIMITS = [
    (12000, ["solo/SKILL.md"]),
    (12000, ["solo-prep/SKILL.md"]),
    (6000, ["solo/prompts/queue-contract.md"]),
    (30000, ["solo/SKILL.md", "solo/prompts/launch.md"]),
    (30000, ["solo/SKILL.md", "solo/prompts/session.md"]),
    (30000, ["solo/SKILL.md", "solo/prompts/loop.md"]),
    (30000, ["solo/prompts/launch.md", "solo/prompts/loop.md"]),
    (30000, ["solo/prompts/acceptance.md", "solo/prompts/report.md"]),
    (30000, ["solo/prompts/queue-contract.md", "solo-prep/templates/tasks.md", "solo-prep/templates/example-sub.md"]),
]

INSTALLED = ".claude/skills/" + "solo"
# settings.json needs one fixed path for the hook: no skill directory is known to it.
INSTALLED_OK = {"solo/README.md": '"command": "python3 ~/' + INSTALLED + '/scripts/guard.py"'}


def read(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8") as fh:
        return fh.read()


def files(root, suffixes):
    for skill in SKILLS:
        for folder, dirs, names in os.walk(os.path.join(root, skill)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in sorted(names):
                if name.endswith(suffixes):
                    yield os.path.relpath(os.path.join(folder, name), root)


def target(root, rel, prefix, path):
    """The file a path in `rel` means, or None when its prefix is not one we know."""
    prefix = prefix.rstrip("/")
    skill = rel.split(os.sep)[0]
    if prefix in OWN:
        return os.path.join(root, skill, path)
    if prefix in NAMED:
        return os.path.join(root, NAMED[prefix], path)
    if prefix.startswith(".."):
        return os.path.join(root, os.path.dirname(rel), prefix, path)
    name = re.sub(r"^(?:~/\.claude/)?skills/", "", prefix)
    return os.path.join(root, name, path) if re.fullmatch(r"[\w-]+", name) and os.path.isdir(os.path.join(root, name)) else None


def missing_paths(root):
    out = []
    for rel in files(root, ".md"):
        for prefix, path in PATH.findall(read(root, rel)):
            if prefix.rstrip("/") in OUTSIDE:
                continue
            full = target(root, rel, prefix, path)
            if full is None or not os.path.isfile(full):
                out.append(f"path: {rel} names {prefix}{path}, which is not there")
    return out


def missing_links(root):
    out = []
    for rel in files(root, ".md"):
        for prefix, name in LINKED.findall(read(root, rel)):
            first = prefix.split("/")[0]
            if first and first != ".." and first not in NAMED and first not in OWN:
                continue                    # a folder of the shift, not of a skill
            skill = NAMED.get(first, rel.split(os.sep)[0])
            base = os.path.join(root, os.path.dirname(rel)) if first == ".." else os.path.join(root, skill)
            if not os.path.isfile(os.path.join(base, prefix[len(first) + 1:] if first != ".." else prefix, name)):
                out.append(f"path: {rel} names {prefix}{name}, which is not there")
    return out


def accepted(root, script):
    """The options a script takes, from the code that handles them: argparse declarations,
    `case` labels and tests of $1 in shell, comparisons with argv in python."""
    code = "\n".join(line for line in read(root, f"{OPTION_SCRIPTS[script]}/scripts/{script}").split("\n")
                     if not line.lstrip().startswith("#"))
    if "add_argument(" in code:
        return set(re.findall(r'add_argument\((?:"-\w", )?"(--[\w-]+)"', code))
    if script.endswith(".sh"):
        return set(re.findall(r'(?:^|\bin)\s*(--[\w-]+)\)', code, re.M)) | set(re.findall(r'"\$\{1:-\}" = "(--[\w-]+)"', code))
    return set(re.findall(r'(?:[!=]= \[?|, )"(--[\w-]+)"\]?(?= |:|\]|\))', code)) | set(re.findall(r'"(--[\w-]+)" in (?:sys\.)?argv', code))


def calls(text):
    """[(script, arguments)] of every call shown in a fence or in backticks."""
    spans, prose, fence = [], [], None
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            if fence is not None:
                # A comment line under a command says which more options it takes.
                spans += re.sub(r"\\\n|\n\s*#", " ", "\n".join(fence)).split("\n")
            fence = [] if fence is None else None
        elif fence is not None:
            fence.append(line)
        else:
            prose.append(line)
    for block in re.split(r"\n\s*\n", "\n".join(prose)):
        spans += [" ".join(s.split()) for s in re.findall(r"`([^`]+)`", block)]
    names = "|".join(re.escape(s) for s in OPTION_SCRIPTS)
    out = []
    for span in spans:
        for m in re.finditer(rf"(?<![\w-])({names})(?![\w-])((?:<[^<>]*>|[^;&)])*)", span):
            out.append((m.group(1), m.group(2)))
    return out


def unknown_options(root):
    known = {script: accepted(root, script) for script in OPTION_SCRIPTS}
    out = []
    for rel in files(root, ".md"):
        for script, args in calls(read(root, rel)):
            for option in re.findall(r"(?<![\w-])--[a-z][\w-]*", re.sub(r"<[^<>]*>", " ", args)):
                if option not in known[script]:
                    out.append(f"option: {rel} shows {script} {option}, which the script does not take")
    return out


def subcommands(root, script):
    where = SUBCOMMANDS[script][1]
    found = re.findall(where, read(root, f"{OPTION_SCRIPTS[script]}/scripts/{script}"), re.M) if where else []
    return {w for m in found for w in ([m] if isinstance(m, str) else m) if w} | (NOTED if script == "note.sh" else set())


def unknown_subcommands(root):
    known = {script: subcommands(root, script) for script in SUBCOMMANDS}
    out = []
    for rel in files(root, ".md"):
        for script, args in calls(read(root, rel)):
            if script not in SUBCOMMANDS:
                continue
            words = re.sub(r"<[^<>]*>", "<>", args.replace('"', " ").replace("$(", " ")).split()[SUBCOMMANDS[script][0]:]
            if words and re.match(r"[\w]", words[0]) and words[0] not in known[script]:
                out.append(f"subcommand: {rel} shows {script} {words[0]}, which the script does not know")
    return out


def too_long(root):
    out = []
    for limit, names in LIMITS:
        size = sum(len(read(root, n)) for n in names)
        if size > limit:
            out.append(f"size: {' + '.join(names)} is {size} characters, the limit is {limit}")
    return out


def installed_paths(root):
    out = []
    for rel in files(root, (".md", ".py", ".sh", ".yaml")):
        for n, line in enumerate(read(root, rel).split("\n"), 1):
            if INSTALLED in line and not (rel in INSTALLED_OK and INSTALLED_OK[rel] in line):
                out.append(f"installed path: {rel}:{n} names ~/{INSTALLED}, so a copy of the skills would use the installed one")
    return out


# Rules one file states and another relies on. They are compared with their line breaks removed.
FIRST_SHIFT = ("**First shift on a project** (no state file in its `.shift/` says `## Status: closed`) when neither the command "
               "nor a `DECIDED:` line names the runtime: `--no-runtime`, and stop after two tasks unless `--max-tasks` says otherwise.")
OPEN_SHIFT = "the newest `~/.claude/pm/<slug>/.shift/*.md` with `## Status: open` whose `repo:` is this checkout"
LINE_RUNTIME = "`DECIDED: runtime <--web|--sim|--no-runtime>, <who>, <date>`"
LINE_BASE = "`DECIDED: base <branch>, <who>, <date>`"
ORDER = "**Runtime and base**, in this order: the command's flag, else the tracker's line, else pm."
SECOND_SHIFT = ("(that name is taken by an earlier shift of this session today: `...-<shift-id>-2.md`, then `-3`; "
                "the report and details files follow the state file's name, the marker and every script still take the bare `<shift-id>`)")
IN_THE_BASE = ("a dependency whose last outcome, in this or an earlier shift, was parked or red is never satisfied by its branch being in the base, "
               "only by the override line. Any other one is in the base when the tip of its branch is an ancestor of `origin/<base>` AND "
               "either its pm status is done, merged or pushed, or the tip is not the commit its branch was created at")
RULES = [
    (IN_THE_BASE, ["solo/prompts/task.md", "solo/prompts/queue-contract.md"]),
    ("off on a project's first shift unless somebody chose it", ["solo/SKILL.md"]),
    (SECOND_SHIFT, ["solo/prompts/launch.md", "solo/prompts/session.md"]),
    (FIRST_SHIFT, ["solo/prompts/launch.md", "solo/prompts/session.md"]),
    (OPEN_SHIFT, ["solo/SKILL.md", "solo-prep/SKILL.md"]),
    ('SKILL.md "Where a shift runs", last point', ["solo/prompts/session.md", "solo/prompts/loop.md"]),
    (ORDER, ["solo/SKILL.md"]),
    ('Runtime and base: SKILL.md "Invocation" has the order.', ["solo/prompts/launch.md", "solo/prompts/session.md"]),
    (LINE_RUNTIME, ["solo/SKILL.md", "solo/prompts/queue-contract.md", "solo-prep/SKILL.md", "solo-prep/templates/tasks.md"]),
    (LINE_BASE, ["solo/SKILL.md", "solo/prompts/queue-contract.md", "solo-prep/SKILL.md", "solo-prep/templates/tasks.md"]),
    # The worker's side and what the queue's author is told about it.
    ("Parked (budget, scope, red gate, rig down with a visual AC)", ["solo/prompts/task.md"]),
    ("A dead rig parks", ["solo/prompts/queue-contract.md", "solo/prompts/runtime.md", "solo/prompts/task.md"]),
    ("the verdict text as the reason", ["solo/prompts/runtime.md"]),
    ("`budget: <minutes>` at the start of a line in", ["solo/prompts/queue-contract.md", "solo/prompts/task.md"]),
    ("`--budget <minutes>`", ["solo/prompts/queue-contract.md"]),
    ("else 120", ["solo/prompts/queue-contract.md"]),
    ("the full check runs once, twice for the first task on a package", ["solo/prompts/queue-contract.md"]),
    ("notes what ate them, commits what is green and PARKS the task", ["solo/prompts/queue-contract.md"]),
    ("Over budget HERE parks nothing that is done and green", ["solo/prompts/task.md"]),
    # Asked for between two calls, the text was never written; at the end of a turn there is always one.
    ("End the turn. After the FIRST worker your text is the state file's `## Message`, word for word", ["solo/prompts/loop.md"]),
    ("when the Agent tool has those parameters", ["solo/prompts/loop.md"]),
    ("a task with a criterion about a screen ends", ["solo/prompts/queue-contract.md", "solo/prompts/task.md"]),
]


def missing_rules(root):
    flat = lambda rel: " ".join(read(root, rel).replace("\\|", "|").split())
    return [f"rule: {rel} no longer says: {text}" for text, rels in RULES for rel in rels if text not in flat(rel)]


def problems(root):
    found = dict.fromkeys(missing_paths(root) + missing_links(root))       # a path both look at is one problem
    return list(found) + unknown_options(root) + unknown_subcommands(root) + too_long(root) + installed_paths(root) + missing_rules(root)


class Docs(unittest.TestCase):
    maxDiff = None

    def broken(self, rel, old, new):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = os.path.join(tmp.name, "skills")
        os.makedirs(root)
        for name in os.listdir(ROOT):
            source = os.path.join(ROOT, name)
            if name in SKILLS:
                shutil.copytree(source, os.path.join(root, name), ignore=shutil.ignore_patterns("__pycache__"))
            elif os.path.isdir(source):
                os.symlink(os.path.realpath(source), os.path.join(root, name))
        text = read(root, rel)
        self.assertIn(old, text)
        with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
            fh.write(text.replace(old, new, 1))
        return problems(root)

    def one(self, found, *parts):
        self.assertEqual(len(found), 1, found)
        for part in parts:
            self.assertIn(part, found[0])

    def test_the_skills_as_they_are(self):
        self.assertEqual(problems(ROOT), [])

    def test_the_rules_look_at_something(self):
        paths = [p for rel in files(ROOT, ".md") for p in PATH.findall(read(ROOT, rel))]
        shown = [(s, o) for rel in files(ROOT, ".md") for s, args in calls(read(ROOT, rel))
                 for o in re.findall(r"--[a-z][\w-]*", args)]
        self.assertGreater(len(paths), 100)
        self.assertEqual({s for s, _ in shown}, set(OPTION_SCRIPTS) - {"state.py", "note.sh", "shift_counts.py"})    # shown without options
        for script in set(OPTION_SCRIPTS) - {"state.py", "note.sh"}:
            self.assertTrue(accepted(ROOT, script), script)
        called = {s for rel in files(ROOT, ".md") for s, args in calls(read(ROOT, rel)) if args.strip()}
        self.assertLessEqual(set(SUBCOMMANDS), called)
        self.assertEqual(subcommands(ROOT, "state.py"), {"append", "set-queue", "set-header", "set-source", "message", "sections", "log"})
        self.assertEqual(subcommands(ROOT, "report_to.py"), {"line", "resolve"})
        self.assertEqual(subcommands(ROOT, "note.sh") - NOTED, {"task-start", "task-end", "incident", "dead-sessions"})
        links = [m for rel in files(ROOT, ".md") for m in LINKED.findall(read(ROOT, rel))]
        self.assertGreater(len(links), 30)

    def test_a_prompt_that_moved(self):
        self.one(self.broken("solo/SKILL.md", "prompts/launch.md", "prompts/lunch.md"), "path:", "prompts/lunch.md")

    def test_a_sibling_script_that_moved(self):
        self.one(self.broken("solo-prep/SKILL.md", "<solo>/scripts/launch-check.sh", "<solo>/scripts/preflight.sh"),
                 "path:", "preflight.sh")

    def test_a_path_under_a_name_nobody_defined(self):
        self.one(self.broken("solo-prep/SKILL.md", "<solo>/prompts/queue-contract.md", "<runner>/prompts/queue-contract.md"),
                 "path:", "<runner>")

    def test_a_skill_file_that_moved(self):
        for rel, old, new in (
                ("solo-prep/SKILL.md", "<solo>/SKILL.md", "<solo>/SKIL.md"),
                ("solo/prompts/session.md", "../../session-digest/SKILL.md", "../session-digest/SKILL.md"),
                ("solo-prep/SKILL.md", "`<solo>/SKILL.md` and `<solo>/prompts/launch.md`", "`../runner/SKILL.md` and `<solo>/prompts/launch.md`")):
            with self.subTest(new):
                self.one(self.broken(rel, old, new), "path:", new.split("`")[1] if "`" in new else new)

    def test_a_subcommand_no_script_has(self):
        for rel, old, new, said in (
                ("solo/prompts/report.md", "report_to.py resolve", "report_to.py find", "report_to.py find"),
                ("solo/prompts/runtime.md", "state.py <state> set-header", "state.py <state> put-header", "state.py put-header"),
                ("solo/prompts/task.md", "note.sh <state-file> task-start", "note.sh <state-file> task-begin", "note.sh task-begin"),
                ("solo/prompts/report.md", "shot.sh --count", "shot.sh count", "shot.sh count"),
                ("solo/prompts/report.md", "shift_counts.py <state-file>", "shift_counts.py count <state-file>", "shift_counts.py count")):
            with self.subTest(said):
                self.one(self.broken(rel, old, new), "subcommand:", said)

    def test_an_option_in_a_call_over_several_lines(self):
        self.one(self.broken("solo/prompts/launch.md", "[--max-hours H]\n   --base <base>", "[--max-hours H]\n   --onto <base>"),
                 "option:", "shift-open.sh --onto")

    def test_an_option_the_script_dropped(self):
        found = self.broken("solo-prep/scripts/check-queue.py", 'add_argument("--start-here"', 'add_argument("--start-now"')
        self.assertTrue(found)
        for line in found:
            self.assertIn("check-queue.py --start-here", line)

    def test_an_option_of_every_other_script(self):
        for rel, old, new in (
                ("solo/prompts/session.md", "shift-close.sh --stale", "shift-close.sh --old"),
                ("solo/prompts/loop.md", "launch-check.sh <repo> --workers", "launch-check.sh <repo> --agents"),
                ("solo-retro/SKILL.md", "runlog.py --show", "runlog.py --print"),
                ("solo/prompts/acceptance.md", "incidents.py <state> --write", "incidents.py <state> --save"),
                ("solo-retro/SKILL.md", "[--project <slug>]\n```", "[--slug <slug>]\n```")):
            with self.subTest(new):
                self.one(self.broken(rel, old, new), "option:", new.split(" ")[0].strip("["))

    def test_a_file_that_grew(self):
        for rel, count in (("solo/SKILL.md", 2000), ("solo-prep/SKILL.md", 2000), ("solo/prompts/queue-contract.md", 2000)):
            with self.subTest(rel):
                self.one(self.broken(rel, "\n# ", "\n" + "x" * count + "\n# ") if rel.endswith("SKILL.md")
                         else self.broken(rel, "# ", "x" * count + "\n# "), "size:", rel)

    def test_two_files_read_together_that_grew(self):
        found = self.broken("solo/prompts/launch.md", "# ", "x" * 20000 + "\n# ")
        self.assertEqual({f.split(" is ")[0] for f in found},
                         {"size: solo/SKILL.md + solo/prompts/launch.md", "size: solo/prompts/launch.md + solo/prompts/loop.md"})

    def test_a_rule_that_went_missing(self):
        for rel, old, new in (
                ("solo/prompts/launch.md", "stop after two tasks", "stop after a few tasks"),
                ("solo/prompts/session.md", "First shift on a project", "First shift"),
                ("solo/prompts/runtime.md", "A dead rig parks", "A dead rig leaves UNVERIFIED"),
                ("solo/prompts/task.md", "A dead rig parks", "A dead rig is no runtime"),
                ("solo-prep/SKILL.md", "whose\n   `repo:` is this checkout", "of\n   this project"),
                ("solo/prompts/queue-contract.md", "A dead rig parks", "A dead rig is UNVERIFIED"),
                ("solo/prompts/task.md", "red gate, rig down with a visual AC", "red gate"),
                ("solo-prep/templates/tasks.md", "DECIDED: base <branch>, <who>, <date>", "DECIDED: base <branch>, ...")):
            with self.subTest(rel):
                self.one(self.broken(rel, old, new), "rule:", rel)

    def test_the_tracker_is_read_before_the_base_is_used(self):
        for rel, used in (("solo/prompts/session.md", "base branch up to date"), ("solo/prompts/launch.md", "**State file**")):
            text = " ".join(read(ROOT, rel).split())
            self.assertLess(text.index("Read the tracker"), text.index("`pm executor show <project>`: base branch"), rel)
            self.assertLess(text.index("Read the tracker"), text.index(used), rel)

    def test_the_queue_message_is_written_before_the_guard_is_armed(self):
        for rel in ("solo/prompts/launch.md", "solo/prompts/session.md"):
            shown = [(script, args.split()[1:2]) for script, args in calls(read(ROOT, rel)) if script in ("state.py", "shift-open.sh")]
            self.assertIn(("state.py", ["message"]), shown, rel)
            armed = next(i for i, (script, _) in enumerate(shown) if script == "shift-open.sh" and _)
            self.assertLess(shown.index(("state.py", ["message"])), armed, rel)

    def test_the_clock_is_read_after_the_review(self):
        text = read(ROOT, "solo/prompts/task.md")
        record = text[text.index("\n## 8. Record"):text.index("\n## 9. ")]
        self.assertLess(record.index("tick.sh"), record.index("**Brief**"))

    def test_the_progress_line_has_one_form(self):
        task = " ".join(read(ROOT, "solo/prompts/task.md").split())
        told = re.search(r"`## Progress` line \(`(<[^`]*)`", task).group(1).split(" · ")
        template = next(line for line in read(ROOT, "solo/templates/state.md").split("\n") if "@<sha> · from" in line).split(" · ")
        self.assertEqual(len(told), len(template))
        self.assertEqual(told[2:5], template[2:5])
        self.assertIn("for the reader only", task)

    def test_a_branch_with_no_commit_of_its_own_is_not_landed(self):
        """The two commands task.md gives, run on real branches."""
        text = read(ROOT, "solo/prompts/task.md")
        block = text[text.index("- **`depends_on` names tasks**"):]
        shown = re.search(r"```\n(.*?)```", block, re.S).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HOME=tmp, GIT_CONFIG_NOSYSTEM="1", **{f"GIT_{who}_{k}": "x@x" for who in ("AUTHOR", "COMMITTER") for k in ("NAME", "EMAIL")})
            git = lambda *a: subprocess.run(["git", "-C", tmp, *a], check=True, capture_output=True, env=env)
            git("init", "-q", "-b", "main")
            git("commit", "-q", "--allow-empty", "-m", "a")
            git("update-ref", "refs/remotes/origin/main", "main")
            git("switch", "-q", "-c", "fix/fresh")
            git("switch", "-q", "-c", "fix/landed")
            git("commit", "-q", "--allow-empty", "-m", "b")
            git("update-ref", "refs/remotes/origin/main", "fix/landed")
            git("update-ref", "refs/remotes/origin/fix/remote", "fix/landed")
            git("switch", "-q", "-c", "fix/ahead")
            git("commit", "-q", "--allow-empty", "-m", "c")
            said = {}
            for branch in ("fix/fresh", "fix/landed", "fix/ahead", "origin/fix/remote"):
                r = subprocess.run(["bash", "-c", shown.replace("<dep-branch>", branch).replace("<base>", "main")], cwd=tmp, env=env, capture_output=True, text=True)
                said[branch] = r.stdout.split("\n")[:-1]
        self.assertEqual(said, {"fix/fresh": ["in origin/main"], "fix/landed": ["in origin/main", "had commits of its own"],
                                "fix/ahead": ["had commits of its own"], "origin/fix/remote": ["in origin/main"]})

    def test_the_smaller_budget_holds(self):
        for rel in ("solo/prompts/task.md", "solo/scripts/README.md"):
            self.assertIn("the smaller of the two", " ".join(read(ROOT, rel).split()), rel)

    def test_the_readme_of_the_scripts_names_each(self):
        text = read(ROOT, "solo/scripts/README.md")
        names = [n for n in os.listdir(os.path.join(ROOT, "solo", "scripts")) if n.endswith((".py", ".sh")) and not n.startswith("test_")]
        self.assertEqual([n for n in sorted(names) if n not in text], [])
        row = " ".join(line.split(" | ")[0] for line in text.split("\n") if line.startswith("| `state.py"))
        self.assertEqual([c for c in sorted(subcommands(ROOT, "state.py")) if not re.search(rf"(?<![\w-]){c}(?![\w-])", row)], [])

    def test_a_path_to_the_installed_skill(self):
        self.one(self.broken("solo-prep/checklists/ready.md", "## ", "Read ~/" + INSTALLED + "/SKILL.md\n\n## "),
                 "installed path:", "ready.md")

    def test_the_hook_line_is_the_only_one_allowed_in_the_readme(self):
        self.one(self.broken("solo/README.md", "## Launch", "See ~/" + INSTALLED + "/prompts.\n\n## Launch"),
                 "installed path:", "README.md")


if __name__ == "__main__":
    unittest.main()
