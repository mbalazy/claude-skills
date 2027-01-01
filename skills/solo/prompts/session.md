# `/solo <queue>`: this session is the shift

You open the shift, do every task yourself by `prompts/task.md`, and close it.
The limits, the flags and the worktree-slot rules are in SKILL.md and hold
here; `scripts/...` and `prompts/...` are relative to this skill's directory.
For a shift with workers (`/solo launch`) this is the wrong file: read
`prompts/launch.md`.

## Step 0: Open the shift (once)

0. `scripts/shift-close.sh --stale`: removes markers of dead runs under
   `~/.claude/solo/` (older than their `MAX_HOURS + 2h`). Markers are per
   session, so another session's live run is never touched and never
   touches this one.
1. `pm session-id` -> the shift id. `pm_context` with cwd -> the project
   (in a pm worktree slot: SKILL.md "Where a shift runs", never cwd).
   `scripts/launch-check.sh <repo>` -> its `window:` line goes into the
   state header. A window above the intended one (400k via the launcher) is a fact
   for the report, not a reason to stop. **Exit 1 IS a reason to stop**:
   print the script's relaunch line and end the turn - no shift is opened.
   **Any stop before the guard is armed, in a session given `--report-to`**
   (another session started it, nobody reads this chat): first send that
   session one message with the reason (`report_to.py resolve --value
   "$(report_to.py line <flag value> | cut -d' ' -f2-)"`, then
   `prompts/report.md` section 5 steps 2-3 with the reason as the content).
   A repo whose shared settings carry `ask` rules would prompt at the first
   `pnpm test` and stall until morning; ten seconds now beat that.
2. Read the tracker, if there is one (`pm_get_task`), then `pm executor show <project>`: base
   branch, runtime skill + scripts, rig skill, playbook, slot ids/ports.
   Runtime and base: SKILL.md "Invocation" has the order. These identifiers come
   from pm, never from the conversation or a task's free text; the one written
   exception is the tracker's `DECIDED:` line. `pm executor doctor` failing on the handoff block = runtime OFF for
   the shift, said in the report.
3. Preconditions in THIS checkout (the main one, or a pm worktree slot): `git
   status --porcelain` empty (a dirty tree is not yours to stash: STOP and
   report), `git fetch origin`, base branch up to date. Note the HEAD sha.
4. Resolve the queue: pm ids via `pm_get_task` (a missing id is reported,
   never waited on); anything else via `prompts/intake.md`, which creates
   the tasks NOW - this is the one moment `pm_add_task` is legal.
   **First shift on a project** (no state file in its `.shift/` says
   `## Status: closed`) when neither the command nor a `DECIDED:` line names the
   runtime: `--no-runtime`, and stop after two tasks unless `--max-tasks` says
   otherwise. Say so in the report. Write the
   state file from `templates/state.md` to
   `~/.claude/pm/<slug>/.shift/<YYYY-MM-DD>-<shift-id>.md` (that name is taken by an earlier shift of this session today: `...-<shift-id>-2.md`, then `-3`; the report and details files follow the state file's name, the marker and every script still take the bare `<shift-id>`) (`workers: none`); its `report-to:`
   and `shots:` lines are the flag, else the line in the tracker's Spec (an id
   list: the first id's parent), else the default of SKILL.md "Invocation"
   (`scripts/report_to.py line <session-name or id>` turns the flag's value
   into the `<id> <name>` value the state file keeps). Its `## Log` stays empty
   until the guard is armed: a shift with Log lines before its first arming
   counts as one that began unrecorded. Then the **queue message**:
   `scripts/state.py <state-file> message <<'EOF'` with id, title and one line of
   scope per task, the runtime kind and the flags, a call of its own; then write
   what it printed in the chat, word for word: nobody sees a tool's output (the
   guard is not armed without the section). Only then arm
   the guard: `scripts/shift-open.sh --project <slug> --shift <shift-id>
   --state <state-file> --source <pm | intake | mixed> [--push] [--pr]
   [--max-hours H] --base <base> [--budget MIN]` (the guard uses `--base` to
   tell the base branch from a task branch; `--source`: `pm` = a tracker or pm
   ids, `intake` = only what step 4 turned into tasks, `mixed` = both).
   **Queue of one: `--budget $((H * 60 - 30))`** (210 with the
   default 4 hours) - the whole shift minus the close is that task's budget,
   decided HERE, once, and written into the state header as `budget:`. For
   any longer queue the default 120 stands.
5. Read the project's runtime skill IN FULL once now (its SKILL.md, plus the
   playbook `pm executor show` names) - this is the read that compaction
   later truncates, so `prompts/runtime.md` tells you when to re-read it.
6. `pm_journal_list <project>`: note whether a `solo` journal is
   declared (and the rig journal's name). Undeclared = the closing step
   cannot record incidents; say so in the report instead of inventing a name.
7. **Attach this session** to the tracker (or to each task, for an id
   list): `pm_update_task` with `sessions: ["<shift-id>"]` (append-only;
   it is what `pm board`'s resume and the cockpit read - a run nobody can
   find from the task is a run that did not happen) and, in the same call,
   `body_append` one Log line:
   `solo <shift-id> started <ts>, queue: <ids>, runtime: <sim|web|off>`.

## The loop

For each task in the queue:

1. **Read `prompts/task.md` again, in full.** Not from memory, not from the
   previous task - from disk. This is the cold-start rule that makes
   compaction harmless, and it costs one Read.
2. Follow it: cold start from pm -> branch -> plan -> build -> gate -> runtime
   (`prompts/runtime.md`) -> one reviewer -> record -> status -> push/PR when
   flagged -> state file.
3. **Per-task budget: 120 minutes** (or the marker's `BUDGET`, set at
   Step 0, or less by the sub's own `budget:` line) from `note.sh <state> task-start <id>`;
   `tick.sh <state>` at the top of every step says where you are. Over
   budget: note it (kind `budget`, form: `prompts/task.md` step 1), commit what
   is green, write the brief honestly (`Stan: częściowo` / `nie naprawione`,
   why, next step), park the task, move on (first seen after the review:
   `prompts/task.md` step 8).
   A parked task is a result, a task that ate the night is not. **The
   budget is never extended from inside the loop** - not for a queue of
   one, not for "almost there": a run that reasons its way past a tick is
   the failure the tick exists to catch. The one place a budget is decided
   is `shift-open.sh --budget` at Step 0.
4. Update the state file (`## Progress` line for the task, `## Decisions`,
   `## Cleanup`), then continue with the next id.

**After a compaction** (you notice a summary instead of the conversation):
the first two actions are `cat` the state file and Read `prompts/task.md`;
at the close, or between tasks, this file again.
Resume at the step the state file names. Never re-do a step it marks done;
verify it from artifacts instead (`git log`, the task's Log) if in doubt.

**Waiting is not work.** No Monitor, no sleeping watchers, no polling: every
task is fully in your hands, and a command that can hang (runtime, dev
server, package install) runs under `timeout` (`prompts/runtime.md`). A
continuous session also keeps the prompt cache warm, which is most of what
makes this mode cheaper than a batch.

## Step Z: Close the shift

Read `prompts/report.md` and follow it: leave the runtime and the checkout in
a known state, check the list of the shift's incidents (`solo` journal:
what went wrong without a human, with its cost), write the report file next
to the state file, append the closing lines to the tracker's Log, produce
the end-of-work answer with the `session-digest` procedure (`--digest`, always
on for now: read `../../session-digest/SKILL.md` and follow it in THIS session -
never through the Skill tool, which would run it in the background and close
the shift before the answer exists) and print THAT in the chat, and LAST run `scripts/shift-close.sh <shift-id>` (the guard
stays armed until then, so a forgotten close blocks the user's own next
push - the answer must say the shift is closed). The
report file is written for someone who launched this hours ago and remembers
nothing - section 1 in plain words, TL;DR last; the chat answer follows
`../../session-digest/reference/format.md`, the one format solo, taking-over and
session-digest share.

Then, as the very last action, **report back** (`prompts/report.md` section 5):
one message to the session `scripts/report_to.py resolve <state>` names. It
applies to every way a shift ends: queue done, `--max-hours`, an early stop.

## Resume

`/solo resume`: the shift is this checkout's open one (SKILL.md "Where a
shift runs", last point). **Its header says `workers: subagents`: follow
`prompts/loop.md` section G instead of this paragraph.** Otherwise continue
its loop from `## Progress`. The account window
wall (a session that stalls until the limit resets) is the expected reason to
resume; treat the state file as authoritative and the conversation as gone.
A resume runs under a NEW session id: run `scripts/launch-check.sh` again,
open a marker for THIS id (`shift-open.sh` with the same flags and
`--state` the existing file - `tick.sh` finds the marker by that path; it
also notes the session that died, so you do not),
attach this id too (`pm_update_task sessions` on the tracker and the
current task), and `note.sh <state> resume: <new id> picked up the shift`.
The old session's marker is closed by `shift-close.sh <old-id>` at once if
that session is dead, else left for `--stale`.
