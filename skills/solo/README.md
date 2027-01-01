# solo

A queue of pm tasks worked unattended, in one of two shapes:

- `/solo launch [queue]` - the session the user talks to coordinates and one
  background `solo-worker` subagent does each task (`prompts/launch.md`,
  `prompts/loop.md`, `agents/solo-worker.md`). No queue = the plan agreed in
  the conversation.
- `/solo <queue>` - the session is the shift and does the tasks itself
  (`SKILL.md`), for a session started only to run the queue.

Both share `prompts/task.md` (one task, start to finish), the state file
(`templates/state.md`), the scripts in `scripts/` and the guard hook.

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
  --autocompact 400k` (bypass rather than `auto`, because the auto classifier
  falls back to prompting after a few blocks and nobody is there to answer).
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

`/solo resume` continues a shift that a session left open. The morning after,
`/solo-retro` reads what the shift left behind.

Every closed shift is recorded in `~/.claude/solo/runs.jsonl`
(`scripts/runlog.py --show`). Its compactions and guard blocks, and those
`/solo-retro` prints, are counted by `scripts/shift_counts.py` over the time the
guard was in force, which the scripts log in `~/.claude/solo/events.jsonl`. Tests:
`python3 scripts/test_guard.py`, `test_report_back.py`, `test_shift_counts.py`,
`test_incidents.py`. `scripts/incidents.py` turns what went wrong in a shift into
entries of the project's `solo` journal at the close.

When a `/solo <queue>` shift ends it messages the Claude Code session that prepared the queue
with `solo-prep`, and that session does the acceptance
(`prompts/acceptance.md`); `--report-to <session-name>|off` changes that. The
run's screenshots are copied to the project's pm folder
(`~/.claude/pm/<slug>/.shift/screenshots/<date>-<first queue id>/`) and linked
from the tasks; `--shots <dir>|off` changes that.
