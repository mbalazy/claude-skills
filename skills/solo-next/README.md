# solo-next

`solo` with the workers as subagents: the session the user talks to
coordinates the queue and every task is done by one background `solo-worker`
subagent. `SKILL.md` is the coordinator's contract, `prompts/loop.md` its
loop, `prompts/task.md` the worker's procedure.

Install (once per config dir):

- link `agents/solo-worker.md` into `<config dir>/agents/`;
- register the guard in `<config dir>/settings.json`, PreToolUse, matcher
  `Bash|Monitor|mcp__.*`, command
  `[ -f ~/.claude/skills/solo-next/scripts/guard.py ] || exit 0; python3 ~/.claude/skills/solo-next/scripts/guard.py`.

`scripts/launch-check.sh` refuses to open a shift when either is missing.
`python3 scripts/test_guard.py` tests the guard.

It shares nothing at run time with `solo`: its own markers
(`~/.claude/solo-next/`), its own copies of the state-file scripts.
`solo launch`, `solo-prep` and `solo-retro` do not know about it.
