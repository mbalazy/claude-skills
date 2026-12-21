# solo-next (prototype)

`solo` with the workers as subagents: the session the user talks to runs the
queue (the mother) and every task is done by one background `solo-worker`
subagent. `SKILL.md` is the mother's procedure, `prompts/mother.md` her
per-task loop, `prompts/task.md` the worker's procedure, `agents/solo-worker.md`
the worker's definition (link it into `<config dir>/agents/`).

Differences from `solo`, all of them:

- `scripts/guard.py`: with `WORKERS=1` in the marker only calls carrying an
  `agent_id` are checked; `--hook-json` and `--self-test`. Markers live in
  `~/.claude/solo-next/`.
- `scripts/shift-open.sh` writes `WORKERS=1`; `scripts/compactions.sh` counts
  worker transcripts too; `scripts/launch-check.sh` accepts auto mode chosen at
  launch.
- `prompts/task.md`: the header, the reviewer paragraph of step 7, step 11
  (the RESULT block). `templates/state.md`: `## Workers`.
- No `launch.py`, no `--report-to`: the mother is the session that gets the
  result and does the acceptance.
