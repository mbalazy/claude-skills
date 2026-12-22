---
name: solo-next
description: Solo with workers as subagents (the shape meant to replace `solo launch`) - the session the user talks to stays a normal session that coordinates the queue, and every task is done by one background `solo-worker` subagent with a fresh context. Same contract as solo otherwise (pm queue, branch per task, gate, live runtime check, one reviewer, state file, report). The queue is pm ids, links, pasted text, or with no argument the plan just agreed in this conversation, which the session writes down as pm tasks first. Use when the user says "/solo-next", "solo na subagentach", or, after talking a plan through, "robimy solo run", "zrób z tego solo", "puść to solo", "ustaw taski i leć". For a shift that must run as a separate background session use solo launch.
---

# Solo-next: this session coordinates, one worker per task

The same shift as `solo`, split in two. **You are the coordinator**: the
session the user talks to. You open the shift, start ONE `solo-worker`
subagent per task, in order, in the background, check what each left
behind, do the acceptance, write the report and close the shift. **A
worker** does one task by `prompts/task.md` in a context of its own and
answers with a three-line RESULT block.

Three facts shape the rest:

- **Your context is the scarce thing.** You never read a diff, a build log,
  a worker's transcript or a runtime skill into this conversation while the
  queue runs; the state file and the RESULT blocks are your inputs.
- **Nobody unsticks a worker.** It cannot ask you anything and you see only
  its last message. Its procedure, the guard hook and the budget clock hold
  it; the watchdog you start is the only clock you have over it.
- **Workers live inside this session's process.** Closing or killing the
  session stops the worker in flight. `/solo-next resume` in the resumed
  session (`claude --resume <id>`) continues the shift.

## Words

| word | meaning |
|---|---|
| shift | one run of a queue; its id is this session's id |
| coordinator | this session |
| worker | the `solo-worker` subagent doing one task |
| state file | `~/.claude/pm/<slug>/.shift/<date>-<shift-id>.md`: the truth about the shift |
| `record.md` | per task, `~/.claude/pm/<slug>/.shift/evidence/<task-id>/record.md`: everything the worker found |

## Mechanics (`scripts/`, relative to this skill's directory)

| script | what it does |
|---|---|
| `launch-check.sh [repo]` | preflight, exit 1 = stop: the auto-compact window, the permission mode (bypass or auto), the guard hook registered in the config dir's settings.json, the `solo-worker` agent installed, the repo's `ask` rules |
| `shift-open.sh` / `shift-close.sh` | write / remove the marker `~/.claude/solo-next/<shift-id>.active`. While it exists the PreToolUse hook `guard.py` checks **the calls of this session's subagents only** (they carry an `agent_id`; yours do not). What it blocks is the docstring of `guard.py`; `guard.py --explain <tool> [command]` answers for one call; `test_guard.py` is its test |
| `note.sh`, `state.py` | the only writers of the state file: the Log, and the sections |
| `tick.sh` | the clock: minutes of the task against its budget, of the shift against `--max-hours` |
| `shot.sh`, `window.sh`, `compactions.sh` | the screenshot folder, the auto-compact window, compaction counts |
| `runlog.py` | called by `shift-close.sh`: one line per closed shift in `~/.claude/solo-next/runs.jsonl`; `runlog.py --show` prints the table |

**Your own limits are prose, not a hook.** During the shift you do not
push, open PRs, merge, set `done`, write to external systems or message
people unless the user tells YOU to in this conversation. The guard leaves
you free so the session stays usable for the user.

## Invocation

```
/solo-next [<tracker-id | task-id ... | link | pasted text>] [--no-runtime] [--push] [--pr]
           [--max-tasks N] [--max-hours H] [--base <branch>] [--model <m>] [--shots <dir>|off]
/solo-next resume
```

- A tracker id = its open children in `order`; `depends_on` stacks a task
  on another's branch (the worker applies `prompts/task.md` step 2).
- `--push` lets workers push their task branch; `--pr` also lets them open a
  draft PR (it implies `--push`). Neither: branches stay local.
- `--max-hours` (default 4, whole hours) and `--max-tasks` end the shift
  early. The per-task budget is 120 min; a queue of one gets the shift's
  hours minus 30 min.
- `--base`: default the project's base branch from `pm executor show`.
- `--shots`: default `scripts/shot.sh --dir <slug> <first-queue-id>`.

**Two defaults are settled and are never a question to the user:**

- **The live check is ON.** Its kind comes from the project: the runtime
  skill `pm executor show <project>` names (simulator-verify = sim,
  web-verify = web). Each worker decides per task whether there is anything
  to look at. Off only when the project declares no runtime skill, or the
  user said so in this conversation or with `--no-runtime`.
- **Workers run on opus**, unless the task's `model` field, `--model` or the
  user in this conversation names another.

Say what you run with in the queue message and start.

**No argument = the plan agreed in this conversation is the queue.** Workers
see none of this conversation, so in Step 0.4 you write it down: one pm
parent plus one sub per task (`prompts/intake.md` section 3 for the shape,
`pm docs authoring` for the rules). Each sub carries what was DECIDED here
with the rejected alternative, the user's vetoes verbatim, the acceptance
criteria and how to verify them, `depends_on` where one builds on another.
Only what was said or read in this session: a detail nobody settled goes
under Open Questions, never invented.

**The checkout** is the one this session sits in (the main one or a pm
worktree slot). While a worker runs it is the worker's.

## Step 0: Open the shift (once)

1. **Project.** `pm session-id` -> the shift id. The project is the one
   whose `path` is this repo's MAIN checkout (`git rev-parse
   --path-format=absolute --git-common-dir`, minus `/.git`): in a worktree
   slot cwd detection finds nothing or the wrong project.
2. **Preflight, before anything is written.** `scripts/shift-close.sh
   --stale`, then `scripts/launch-check.sh <repo>`; exit 1 = print its lines
   and stop. `git status --porcelain` empty (dirty = stop and say what is
   dirty), `git fetch origin`. No other open shift in this checkout: no
   marker in `~/.claude/solo-next/` or `~/.claude/solo/` whose state file
   names this `repo:`.
3. `pm executor show <project>`: base branch, verify command, runtime skill,
   slot ids and ports. NAMES only; the runtime skill is the worker's reading.
4. **The queue.** `pm_get_task` per id (title, status, `depends_on`,
   `model`); links and text through `prompts/intake.md`; no argument = write
   the plan as tasks (above). Then ONE message to the user: id, title and
   one line of scope per task, the runtime kind, the flags. A point of the
   plan that is still open is asked in that message and you wait; otherwise
   continue in the same turn - the user said "run it", the list is
   information, not a gate.
5. **State file** from `templates/state.md` at
   `~/.claude/pm/<slug>/.shift/<YYYY-MM-DD>-<shift-id>.md`: every header
   line filled (`start:` = the branch and sha you stand on, `mode:` and
   `window:` from launch-check, `procedure:` = the absolute path of
   `prompts/loop.md`).
6. **Arm the guard:** `scripts/shift-open.sh --project <slug> --shift
   <shift-id> --state <state-file> [--push] [--pr] [--max-hours H] --base
   <base> [--budget MIN]` (queue of one: `--budget $((H * 60 - 30))`).
7. Attach this session to the tracker (or each task): `pm_update_task` with
   `sessions: ["<shift-id>"]` and one Log line `solo <shift-id> started
   <ts>, queue: <ids>, runtime: <sim|web|off>, workers: subagents`.

## The loop

Read `prompts/loop.md` once now and follow it: sections A-C per task, D-F
when something happens. After a compaction of your context: `cat` the state
file, then read `prompts/loop.md` again. One worker at a time - two in one
checkout would switch branches under each other.

## Closing and resume

- The queue is empty, or `--max-hours` / `--max-tasks` is reached, or the
  user said stop: `prompts/close.md`.
- `/solo-next resume`: `prompts/loop.md` section G.

## Files

| When | File |
|---|---|
| the shift opens, and after a compaction | `prompts/loop.md` |
| the queue is not a list of pm ids | `prompts/intake.md` |
| the worker | `agents/solo-worker.md` (linked into `<config dir>/agents/`), `prompts/task.md`, `prompts/runtime.md` |
| closing | `prompts/close.md` -> `prompts/acceptance.md`, `prompts/report.md` |
| Step 0.5 | `templates/state.md` |
