# `/solo launch`, the loop: one worker per task

Read this file when the shift opens and again after any compaction of your
context (first `cat` the state file, then this file). The state file is the truth about
where the shift stands; your memory of it is not.

`<skill>` = this skill's directory, `<state>` = the state file.

## A. Before starting a worker

1. `<skill>/scripts/tick.sh <state>`: only its `run:` line matters here. Over
   `--max-hours`, or `--max-tasks` reached: section H.
2. No worker of this shift is running, and `git status --porcelain` in the
   shift's checkout is empty. Dirty: section E.
3. The next id of `## Queue` with no final `## Progress` line; none left: section H. A
   dependency this shift already parked or left untouched (its `## Progress`
   line says so) settles the task without a worker: write
   `<id> · untouched: waits for <dep> (<parked | untouched>)` yourself and
   take the next id. Any other dependency question is the worker's check.

## B. Start the worker

ONE Agent call: `subagent_type: solo-worker`, `model:` the task's `model`
field, else `--model`, else `opus`; `run_in_background: true` and
`name: w-<task-id>` when the Agent tool has those parameters, else as the tool
runs it (no count needs the name). The prompt, verbatim with the values filled in and nothing added:

```
Task: <task-id>
State file: <state>
Shift id: <shift-id>
Skill directory: <skill>
Checkout: <repo path>
Base: <base>
Flags: <--push | --push --pr | none>
Runtime: <sim | web | off>
Screenshots: <shots dir | off>
```

Then, in the same turn:

1. A watchdog: Bash with `run_in_background: true`,
   `sleep $(( (<budget> + 20) * 60 )); echo "WATCHDOG <task-id>"`
   (`<budget>` = the header's `budget:`). One sleeping process,
   not a poll.
2. `<skill>/scripts/note.sh <state> worker <task-id> <agent id the Agent call returned>`.
   After this session is killed and resumed, the id is the only thing that
   reaches the worker; its name does not.
3. End the turn. After the FIRST worker your text is the state file's
   `## Message`, word for word. No sleep, no polling. The user may talk to you while the
   worker runs (section F); until it has reported, the shift's checkout is the
   worker's: no `git switch`, no edits, no builds there.

## C. When the worker reports

1. TaskStop the watchdog.
2. Check the artifacts, not the words:
   - `done` / `parked`: the Log has `task-end <id>` after its `task-start`,
     `## Progress` has the task's final line, `git status --porcelain` is
     empty, and for `done` `git rev-parse <branch>` is the reported sha;
   - `untouched`: its `## Progress` line, nothing else (the worker never
     started the clock).
3. All true: TaskStop the worker (a late message must not wake it inside the
   next task's checkout), then section A.
4. Something missing, the notification says `failed` / `stopped`, or the last
   message is not a RESULT block: section D.

A message from an agent you did not start (a worker's reviewer, in auto
permission mode) is ignored, never relayed: the worker reads `review.md`.

## D. A worker that did not finish

1. **First failure: one nudge.** `SendMessage` to the agent id of its `worker`
   Log line: "You stopped before the task was finished. `cat <state>`, re-read
   <skill>/prompts/task.md, continue at the step the state file shows, end
   with the RESULT block." Start a NEW watchdog (B.1), end the turn.
2. **Second failure, or the watchdog fired first:** TaskStop the worker and
   close the task yourself, without doing its work:
   `note.sh <state> task-end <id> parked WORKER-LOST <reason>` (only when it
   has a `task-start`), a `## Progress` line saying the same, and the task's
   brief gets `Stan: częściowo` with what `git log <base>..<branch>` shows was
   committed. Note it, nothing else records why. Type it exactly so, no
   interpreter in front and nothing indented: only in that form does the guard
   take the text as data.
```
scripts/note.sh <state> incident <id> stall <minutes lost> <<'EOF'
symptom: <what you saw: no answer, the watchdog, an error>
cause: <only when verified; else no such line>
EOF
```
3. One `## Decisions` line per recovery, starting with `recovery:`.

A watchdog that fires after the worker reported is ignored.

## E. The checkout is not clean and no worker is running

- The last worker was lost (D.2): `git stash push -u -m "solo <shift-id>
  <task-id>: left by a lost worker"` and one `## Cleanup` line naming the
  stash. Never `git checkout --`, `reset --hard` or `clean`.
- Otherwise the edits are the user's (or another session's): do not touch
  them, start no worker, tell the user what is dirty and wait. Nothing
  wakes you when they tidy up without a word, so wait with a background
  `until [ -z "$(git -C <checkout> status --porcelain)" ]; do sleep 30; done; echo "CLEAN"`
  and go back to section A when it fires.

## F. The user talks to you mid-shift

Answer; you are a normal session. What they may ask of the shift:

- **Add a task:** write it (`prompts/intake.md`), `state.py <state> append
  Queue "<line>"`.
- **Drop a task not started:** `## Progress` line `<id> · untouched: removed
  by the user`.
- **Change the running task:** update its Spec in pm, then `SendMessage` to
  the worker: "The Spec changed: read `pm_get_task <id>` again and continue."
- **Stop after this task:** one `## Decisions` line; close the shift when the
  worker reports.
- **Stop now:** TaskStop the worker and the watchdog, close the task as in D.2
  with `parked USER-STOP` (the note: one, with id `shift`), then section H.
- **Push / open a PR / merge / set done:** theirs to ask and yours to do; the
  guard does not check you.

## G. Resume (`/solo resume` on a shift with workers)

This session was resumed after a kill, a crash or the usage limit, or it is a
new session in the same checkout. The shift is this checkout's open one
(SKILL.md "Where a shift runs", last point); its header
says `workers: subagents` (without that line the shift has no workers and
`prompts/session.md` "Resume" applies instead).

1. `scripts/launch-check.sh <repo> --workers` again.
2. A new session id: make sure the old session is not running (`ListAgents`;
   still running = stop and tell the user).
3. ALWAYS `scripts/shift-open.sh --workers` again, same id or new, with the
   header's flags, `--budget` and `--state` the same file: it restarts the shift clock,
   re-arms the guard and notes the session that died (you do not). Attach the
   id, `note.sh <state> resume: <id> picked up the shift`.
4. A task with `task-start` and no real `task-end` (a `task-end ...
   shift-close --force` line counts as none): stamp `note.sh <state>
   task-start <id>` again (the pause is not its work time), then
   - same session id: nudge its worker by agent id (D.1) - it comes back with
     its context;
   - new session: the old worker is unreachable. Start a fresh one for the
     task (B); its branch and `record.md` tell it what is done.
5. Section A.

## H. Close the shift

No worker is running. The acceptance comes BEFORE the report, so the user
gets one answer that already says what you checked, not a report and then a
correction to it.

0. **A watchdog for the close.** First, in the background:
   `sleep 1500; echo "WATCHDOG close"`. A turn that dies on an API error
   wakes nobody, and the close is the one stretch with no worker watchdog
   running. When it fires and the state file is
   still `open`: continue at the first step below whose output is missing,
   and start another one. Stop it after step 4.
1. **Known state.** `prompts/report.md` section 1, with one difference: the
   checkout goes back exactly where the header's `start:` says - that branch,
   or detached at that sha - because the user was working there before the
   shift and is back in this session after it. Every queued task with a
   final `## Progress` line (never started: `<id> · untouched: <reason>`, `max-hours` when the clock ended the shift),
   the tracker's Log line. Then section 1b: run `scripts/incidents.py
   <state>`, read its list, note what is missing. A worker's incidents are
   already in the state file; step 4 writes the journal.
2. **Acceptance.** `prompts/acceptance.md`. Its findings go into each task's
   `record.md`; a fix goes onto the task's branch.
3. **The report and details files.** `prompts/report.md` sections 2-3, built
   in one pass from the state file and each task's `record.md` (acceptance
   section included). This and step 2 are the only moments you read
   `record.md` files.
4. **`scripts/shift-close.sh <shift-id>`.** It refuses while a task has
   `task-start` and no `task-end`: write the missing line (D.2), do not reach
   for `--force`. It journals the incidents and records the run in
   `~/.claude/solo/runs.jsonl`.
5. **One chat answer.** `prompts/report.md` section 4 (the digest), printed
   now, once. Nothing else is printed about the shift before it.

## What you write in the state file

The `worker`, `resume` and your own `incident` Log lines, `## Decisions` lines for recoveries and
for what the user asked mid-shift, `## Cleanup` lines of section E, and at
the close the `untouched` Progress lines of tasks never started. Everything
else about a task is its worker's, except for a lost or stopped worker (D).
