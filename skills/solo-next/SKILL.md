---
name: solo-next
description: Solo with workers as subagents (the shape that replaces `solo launch`) - the session the user talks to stays a normal session (the mother) that runs the queue, and every task is done by one background `solo-worker` subagent with a fresh context. Same contract as solo otherwise (pm queue, branch per task, gate, live runtime check, one reviewer, state file, report). The queue is pm ids, links, pasted text, or the plan just agreed in this conversation - then the mother writes the pm tasks herself first. Use when the user says "/solo-next", "solo na subagentach", or, after talking a plan through, "robimy solo run", "zrób z tego solo", "puść to solo", "ustaw taski i leć". For a shift that must run as a separate background session use solo launch.
---

# Solo-next (prototype): the mother runs the queue, one worker per task

The same shift as `solo`, split in two. **You are the mother**: the session
the user talks to. You open the shift, start ONE `solo-worker` subagent per
task, in order, in the background, check what each left behind, close the
shift, write the report and do the acceptance. **A worker** does one task by
`prompts/task.md` with a context of its own and returns a short RESULT block.

Three facts shape the rest:

- **Your context is the scarce thing.** A shift of ten tasks must leave you
  where it found you. You never read a diff, a log, a worker's transcript or
  a runtime skill into this conversation; the state file and the RESULT
  blocks are your inputs. `prompts/mother.md` is re-read before every task,
  because after a compaction this file comes back truncated.
- **Nobody unsticks a worker.** It cannot ask you anything and you only see
  its last message. The procedure it follows, the guard hook and the budget
  clock (`scripts/tick.sh`) are what hold it; a watchdog you start is the
  only clock you have over it.
- **You die, the shift pauses.** Workers live inside this session's process.
  Closing or killing this session stops the worker in flight; `/solo-next
  resume` in the resumed session (`claude --resume <id>`) wakes it with its
  context by the agent id the state file holds.

## Mechanics (`scripts/`, relative to this skill's directory)

| script | what it enforces |
|---|---|
| `shift-open.sh` / `shift-close.sh` | writes / removes `~/.claude/solo-next/<shift-id>.active` with `WORKERS=1`. While it exists the PreToolUse hook `guard.py` blocks, **in calls made by a subagent of this session only** (they carry an `agent_id`; yours do not): `git push` without `--push`, force/delete pushes, `gh pr create` without `--pr`, `gh pr/issue` writes, merge/pull/rebase ON the base branch, `branch -D`, `reset --hard`, `clean`, `stash drop`, restores over more than 3 changed lines, pm status `done`/`archived`, `pm_add_task`/`pm_delete_task`, and every external MCP tool whose name starts with a write verb. The hook is registered in the user's settings.json; on a machine without that entry `guard.py --hook-json` prints the `--settings` value to start the session with |
| `note.sh`, `state.py`, `tick.sh`, `shot.sh` | as in solo: the state file's Log, its sections, the clock, the screenshot folder. The worker calls them; you call `state.py` for `## Workers` / `## Decisions` and `tick.sh` for the shift's clock |
| `launch-check.sh [repo]` | preflight of THIS session, exit 1 = relaunch: the auto-compact window, the permission mode (bypass, or auto when chosen at launch), and the repo's `ask` rules (they prompt in every mode: such a repo needs `--setting-sources user,local` and the deny mirror) |
| `runlog.py` | called by `shift-close.sh`: one line per closed shift in `~/.claude/solo-next/runs.jsonl` (outcomes, lost / resumed workers, missing reviews, guard blocks, tokens of the mother and the workers), derived from the state file and the transcripts. `runlog.py --show` prints the table - the record this shape is judged by |
| `compactions.sh <shift-id>` | compactions of the mother and of every worker transcript |

**Your own limits are prose, not a hook**: during the shift you do not push,
open PRs, merge, set `done`, write to external systems or message people
unless the user tells YOU to in this conversation. The guard deliberately
leaves you free so the session stays usable for the user.

## Invocation

```
/solo-next <tracker-id | task-id ...> [--sim|--web|--no-runtime] [--push] [--pr]
           [--max-tasks N] [--max-hours H] [--base <branch>] [--model <m>] [--shots <dir>|off]
/solo-next resume
```

Queue, `depends_on` stacks, runtime default, `--push` / `--pr`, `--base`,
`--shots`, `--max-*`: exactly as `../solo/SKILL.md` "Invocation" says. Read
that section once at Step 0. Not here: `launch`, `--report-to` (you are the
session that gets the result), intake of links (`../solo/prompts/intake.md`
works unchanged when an argument is not a pm id).

**Two defaults are settled and are never a question to the user** (said
2026-12-22: the answer was "yes" nine times in ten, so asking only costs a
round):

- **The live check is ON.** The kind comes from the project: the runtime
  skill `pm executor show <project>` names (simulator-verify = sim,
  web-verify = web). Each worker decides per task whether there is anything
  to look at (`prompts/task.md` step 3); a task with no visible criterion
  skips the pass by itself. Off only when the project declares no runtime
  skill, or the user said so in this conversation or with `--no-runtime`.
- **Workers run on opus.** Pass `model: opus` on every worker unless the
  task's own `model` field, `--model`, or the user in this conversation
  names another.

Never ask "simulator or not?", "which model?" - say what you run with in the
queue message and start.

**The queue from this conversation** (the usual case: the user talked a plan
through and then says "robimy solo run"). No id in the arguments means the
plan agreed above is the queue:

1. Write it down before anything else, because workers see none of this
   conversation: one pm parent (the tracker) plus one sub per task,
   `pm_add_task`, in the shape `../solo/prompts/intake.md` section 3
   describes (`pm docs authoring` holds the rules). Each sub carries what was
   DECIDED here with the rejected alternative, the user's vetoes verbatim,
   the acceptance criteria and how to verify them, `depends_on` where one
   task builds on another. Only what was said or read in this session - a
   detail nobody settled goes under Open Questions, never invented.
2. Show the user the queue in one message: id, title, one line of scope per
   task, the runtime mode and the flags you will run with. A point of the
   plan that is still open is asked NOW, in that same message - it is the
   last moment anybody answers.
3. No open point: start Step 0 in the same turn, without waiting for an
   "ok". The user said "run it"; the list is information, not a gate.

Intake happens before `shift-open.sh`, so the guard is not armed yet - and it
never blocks the mother anyway.

**How this session must have been started**: with the user's unattended
launcher (bypass + the smaller auto-compact window; `--setting-sources
user,local` in a repo with `ask` rules), or in auto permission mode where
bypass is not available. Workers inherit the mode. A session in default mode
would stop every worker at its first prompt: `launch-check.sh` says so and
Step 0 stops.

**The checkout**: the workers work in the checkout this session sits in (the
main one or a pm worktree slot - `../solo/SKILL.md`, "Where a shift runs",
holds here too). While a worker runs, that checkout is the worker's.

## Step 0: Open the shift (once)

0. `scripts/shift-close.sh --stale`.
1. `pm session-id` -> the shift id. `pm_context` with cwd -> the project.
   `scripts/launch-check.sh <repo>`; exit 1 = print its relaunch line and
   stop. Its `window:` and `mode:` lines go into the state header.
2. `pm executor show <project>`: base branch, verify command, runtime skill,
   slot ids/ports. You read the NAMES only; the runtime skill itself is the
   worker's reading, never yours.
3. Preconditions in this checkout: `git status --porcelain` empty (dirty =
   STOP and say so), `git fetch origin`. Note the HEAD sha and the branch you
   stand on - Step Z returns there.
4. Resolve the queue (`pm_get_task` per id for title, status, `depends_on`,
   `model`; links and text through `../solo/prompts/intake.md`). Write the
   state file from `templates/state.md` to
   `~/.claude/pm/<slug>/.shift/<YYYY-MM-DD>-<shift-id>.md`, `report-to: off`.
   Then arm the guard: `scripts/shift-open.sh --project <slug> --shift
   <shift-id> --state <state-file> [--push] [--pr] [--max-hours H] --base
   <base> [--budget MIN]` (queue of one: `--budget $((H * 60 - 30))`).
5. Check the hook is live: `python3 <skill>/scripts/guard.py --self-test
   <shift-id>` must print `guard: armed for workers`. Anything else = the
   hook is not registered for this session: close the shift and stop.
6. `pm_journal_list <project>`: is a `solo` journal declared.
7. Attach this session to the tracker (or each task): `pm_update_task` with
   `sessions: ["<shift-id>"]` and one Log line `solo <shift-id> started <ts>,
   queue: <ids>, runtime: <sim|web|off>, workers: subagents`.

## The loop

Per task: **read `prompts/mother.md` in full, then do its sections A-C** (D
when a worker did not finish). One worker at a time: two workers in one
checkout would switch branches under each other.

## Step Z: Close the shift

Read `prompts/report.md` and follow it with these differences:

- Section 1 (known state): return the checkout to where Step 0 found it.
- Sections 2-3: the report and details files are assembled from the state
  file and each task's `record.md`, in one pass. That is the one moment you
  read the `record.md` files.
- Section 4 (digest): as written.
- Section 5 (report back): skipped - you are the session that gets it.
  Instead, AFTER `scripts/shift-close.sh <shift-id>`, do the acceptance of
  `prompts/acceptance.md` yourself (you launched the shift; its "check the
  report-to line" paragraph does not apply), and give the user its one answer.

## Resume

`/solo-next resume` (this session was resumed after a kill, a crash or the
usage limit, or it is a new session in the same checkout): the newest
`.shift/*.md` of the project with `## Status: open` and this checkout's
`repo:`. `scripts/launch-check.sh` again; when the session id changed, open a
marker for the new id with the same flags and `--state` the same file, attach
the id, `note.sh <state> resume: <id> picked up the shift`. Then:

- a task with `task-start` and no `task-end`: its `## Workers` line holds the
  agent id. In the SAME session (`claude --resume`): `SendMessage` to that id
  with the nudge of `prompts/mother.md` section D - the worker comes back with
  its context. In another session the id is not reachable: start a fresh
  worker for the task (its branch and `record.md` tell it what is done;
  `prompts/task.md` step 2 continues on an existing branch).
- then the loop.

## Files

| When | File |
|---|---|
| before EVERY task, and after a compaction | `prompts/mother.md` |
| the worker, at the start of its task | `prompts/task.md`, `prompts/runtime.md` |
| closing the shift | `prompts/report.md`, then `prompts/acceptance.md` |
| Step 0 | `templates/state.md`, `../solo/SKILL.md` ("Invocation", "Where a shift runs") |
| the worker's definition | `agents/solo-worker.md` (linked into `<config dir>/agents/`) |
