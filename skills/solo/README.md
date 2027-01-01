# solo

A queue of pm tasks worked unattended. It replaces the chain `batch-prep ->
pm run-epic -> pm finish / batch-finish-auto` with the part of it that
delivered: a session with its hands on the runtime. Two shapes:

- `/solo launch [queue]` - the session the user talks to coordinates and one
  background `solo-worker` subagent does each task (`prompts/launch.md`,
  `prompts/loop.md`, `agents/solo-worker.md`). No queue = the plan agreed in
  the conversation.
- `/solo <queue>` - the session is the shift and does the tasks itself
  (`prompts/session.md`), for a session started only to run the queue.

`SKILL.md` holds what both share and says which file each follows. Both use `prompts/task.md` (one task, start to finish), the state file
(`templates/state.md`), the scripts in `scripts/` (`scripts/README.md`:
which enforces what) and the guard hook.

## Requires

- **pm-cli 0.66.0 or newer** - <https://github.com/mbalazy/pm-cli>. The skill
  reads the queue and the project's executor profile from pm (`pm session-id`,
  `pm executor show`, `pm executor doctor`, the `pm` MCP tools) and pm reads the
  shift's state file and report back from the project's `.shift/` directory.
  The report's section headings are a contract with pm's parser: change them in
  both places or in neither.
- **Claude Code** with the guard hook installed as a `PreToolUse` hook:

  ```json
  {"matcher": "Bash|Monitor|mcp__.*",
   "hooks": [{"type": "command", "command": "python3 ~/.claude/skills/solo/scripts/guard.py"}]}
  ```

  The hook only acts in a session that carries a marker under
  `~/.claude/solo/<session-id>.active`; every other session passes through.
- A launcher for unattended runs: `claude --dangerously-skip-permissions
  --autocompact 400k`, plus `--setting-sources user,local` in a repo whose
  shared `.claude/settings.json` has `ask` rules (`scripts/launch-check.sh` says
  which). Bypass, not `auto`: the auto classifier falls back to prompts after
  three blocks in a row, and at 02:00 nobody answers - the guard hook and the
  settings deny rules are what hold the line instead. Where the config dir's
  managed settings disable bypass (an organization's Claude account pushes
  `remote-settings.json`), the flag is ignored without an error and the session
  runs in auto anyway: launch with `--permission-mode auto` instead (the pm
  cockpit does it itself); `launch-check.sh` reports the mode the session really
  runs in. One small task measured there (2026-12-21, `--no-runtime`, full gate,
  reviewer and verifier) hit zero blocks and zero prompts; a long night is not
  measured. The smaller compaction window is per launch (the interactive window
  stays as configured), keeps every call cheaper and pushes the account's usage
  ceiling out.
  Most people keep it behind a shell abbreviation and name it in their
  CLAUDE.md; `solo-prep` writes the launch block with that launcher.

## Launch

```
cd <repo>
<launcher> --model <model>
/solo <tracker-or-task-ids> <--web|--sim|--no-runtime> [--base <branch>] [--max-hours H]
```

Or, in the session you are already talking to (it stays yours and gives you
the result): `/solo launch [<tracker-or-task-ids>] [flags]`. It needs the
worker agent linked into the config dir (`install.sh` does it):
`<config dir>/agents/solo-worker.md -> skills/solo/agents/solo-worker.md`.

The first shift on a project runs with `--no-runtime` and stops after two tasks
when nobody chose the runtime: that proves the loop, the state file and the
report before the runtime is added. Name `--web` / `--sim` to run it at once.

`/solo resume` continues a shift that a session left open. The morning after,
`/solo-retro` (its own skill) reads the state file, the report, the transcript
and the journal and answers cost, time, where the compactions fell and whether
the procedure left its marks - that is where the `--autocompact` window and this
skill's prompts get tuned from.

Every closed shift is recorded in `~/.claude/solo/runs.jsonl`
(`scripts/runlog.py --show`). Its compactions and guard blocks, and those
`/solo-retro` prints, are counted by `scripts/shift_counts.py` over the time the
guard was in force, which the scripts log in `~/.claude/solo/events.jsonl`; when
those events do not add up the numbers are unknown (`?`), never partial. Tests:
`python3 scripts/test_guard.py`, `test_report_back.py`, `test_shift_counts.py`,
`test_incidents.py`, and `test_docs.py`, which holds the markdown of the three
solo skills to the files, options and sizes it names: run it after every edit of
a prompt. At the close `scripts/incidents.py` turns what was noted during the
shift, and each call the guard refused, into entries of the project's `solo`
journal.

When a `/solo <queue>` shift ends it messages the Claude Code session that prepared the queue
with `solo-prep`, and that session does the acceptance
(`prompts/acceptance.md`); `--report-to <session-name>|off` changes that. The
run's screenshots are copied to the project's pm folder
(`~/.claude/pm/<slug>/.shift/screenshots/<date>-<first queue id>/`) and linked
from the tasks; `--shots <dir>|off` changes that.
