# The mother's loop: one worker per task

Read this file before EVERY task and after any compaction of your context
(first `cat` the state file, then this file). You run the queue; you do not do
the tasks. Your context must stay small for the whole shift: never read a
worker's transcript, a diff or a log into it - a worker's RESULT block and the
state file are what you work from.

`<skill>` = this skill's directory, `<state>` = the state file.

## A. Before starting a worker

1. `<skill>/scripts/tick.sh <state>` - only its `run:` line matters here. Over
   `--max-hours`, or `--max-tasks` reached: go to Step Z of SKILL.md.
2. `git status --porcelain` in the shift's checkout must be empty and no
   worker of this shift may be running. Dirty with no worker running: section
   D ("the checkout is not clean").
3. The next id of `## Queue` with no final `## Progress` line. Dependencies
   are the worker's check (`prompts/task.md` step 2): it answers `untouched`
   when one is not satisfied.

## B. Start the worker

ONE Agent call:

- `subagent_type: solo-worker`, `run_in_background: true`, `name: w-<task-id>`
- `model`: the task's `model` field, else the shift's `--model`, else `opus`
- prompt, verbatim with the values filled in and nothing added:

```
Task: <task-id>
State file: <state>
Shift id: <shift-id>
Skill directory: <skill>
Checkout: <repo path>
Base: <base>
Flags: <--push | --pr | none>
Runtime: <sim | web | off>
Screenshots: <shots dir | off>
Read <skill>/prompts/task.md in full and do this one task by it. Your last message is the RESULT block of its step 11.
```

Then, in the same turn:

1. A watchdog: Bash with `run_in_background: true`,
   `sleep $(( (<budget> + 20) * 60 )); echo "WATCHDOG <task-id>"`
   (`<budget>` = the state header's `budget:`). It is the only clock you have
   over a worker that hangs; it is one sleeping process, not a poll.
2. `<skill>/scripts/state.py <state> append Workers "<task-id> · w-<task-id> · <agent id the Agent call returned> · <HH:MM> · watchdog <its task id>"`.
   The agent id is what finds the worker again after this session is killed
   and resumed; the name alone does not.
3. End the turn. No sleep, no Monitor, no polling. The user may talk to you
   while the worker runs: answer, and keep your hands off the shift's checkout
   (no `git switch`, no edits, no builds there) until the worker has reported.

## C. When the worker's notification arrives

1. Stop the watchdog (TaskStop with its task id).
2. Check the artifacts, not the words:
   - the state file's Log has `task-end <task-id>` after its `task-start`
     (`grep -n "task-\(start\|end\) <task-id>" <state>`);
   - `## Progress` has the task's final line;
   - `git status --porcelain` is empty;
   - for `done`: the branch of the RESULT block exists at that sha
     (`git rev-parse <branch>`).
3. All there: section A for the next task. `untouched` needs no branch and no
   task-end (the worker never started the clock) - its `## Progress` line is
   enough.
4. Something missing, the notification says `failed` / `stopped`, or the last
   message is not a RESULT block: section D.

## D. A worker that did not finish

- **One nudge.** `SendMessage` to `w-<task-id>` (after a resume of this
  session: to the agent id in `## Workers`): "You stopped before the task was
  finished. `cat <state>`, re-read <skill>/prompts/task.md, continue at the
  step the state file shows, and end with the RESULT block." End the turn and
  wait as in B. A stopped agent is resumed by the message with its context.
- **Second failure, or the watchdog fired first**: TaskStop the worker. Then
  you close the task yourself, without doing its work:
  `<skill>/scripts/note.sh <state> task-end <task-id> parked WORKER-LOST <reason>`
  (only when it has a `task-start`), a `## Progress` line saying the same, and
  the task's brief gets `Stan: częściowo` with what `git log <base>..<branch>`
  shows was committed.
- **The checkout is not clean**: `git stash push -u -m "solo <shift-id>
  <task-id>: left by a lost worker"`, one line under `## Cleanup` naming the
  stash. Never `git checkout --`, `reset --hard` or `clean`. Then detach or
  switch as section A needs and go on with the next task.
- A watchdog that fires AFTER the worker reported is ignored.

## E. What goes into the state file from you

`## Workers` (B), a `## Decisions` line for every call of section D, and the
`## Log` lines `scripts/note.sh` writes for you at Step 0 and Step Z. The
task's own lines (`task-start`, `task-end`, `## Progress`, `## Checkpoints`)
are the worker's.
