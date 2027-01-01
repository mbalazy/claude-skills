---
name: solo
argument-hint: "launch [tracker | task ids | link | text] [--push] [--pr] [--no-runtime] [--max-hours H]  |  resume  |  <queue> (this session does the tasks)"
description: Works a queue of tasks unattended (pm tasks, ticket keys, links, pasted text, or the plan just agreed in the conversation). Two shapes. `/solo launch` - the session the user talks to coordinates and one background `solo-worker` subagent does each task; use it when the user says "/solo launch", "/solo" with no queue, "robimy solo run", "zrób z tego solo", "puść to solo", "ustaw taski i leć", "leć solo", "odpal solo", "leć z listą", "dowieź to jak mnie nie będzie". `/solo <queue>` - this session is the shift and does the tasks itself; only when the user types "/solo <queue>" or "/solo resume". Per task - branch, implement, gate, live runtime check (simulator-verify / web-verify), one reviewer, brief. A guard hook enforces no-push/no-PR/no-done; the shift ends with one report. Flags - --no-runtime, --push, --pr, --max-tasks, --max-hours, --base, --model, --shots, --report-to. With the user working along use developing-features.
---

# Solo

A queue of tasks, in order, nobody watching: a session with its hands on the
runtime. **Two shapes, one contract.** Find yours and read its file NOW; this
file holds what both share.

| You were given | You are | Read now | After a compaction |
|---|---|---|---|
| `/solo launch [queue]`, or `/solo` with no queue | **the coordinator**: one background `solo-worker` subagent does each task, the session stays the user's, the acceptance and the report come back here | `prompts/launch.md` | `cat` the state file, then `prompts/loop.md` |
| `/solo <queue>` | **the shift**: you do the tasks yourself | `prompts/session.md` | `cat` the state file, then `prompts/task.md` (between tasks and at the close `prompts/session.md`) |
| `/solo resume` | what the header of the state file says | `workers: subagents` = `prompts/loop.md` section G; else `prompts/session.md` "Resume" | as above |

Two facts shape everything. **Auto-compaction WILL happen** during a shift,
and after it Claude Code re-injects skills capped at ~5k tokens each - so this
file stays small, the per-task procedure is re-read from disk at the start of
EVERY task, and the state of the shift lives in a file
(`~/.claude/pm/<slug>/.shift/<date>-<shift-id>.md`) plus pm, never in the
conversation. **Nobody will unstick you** - a runtime that lies, a hung
command or a scope question must cost minutes, not the night.

The rules that matter are not left to memory: the scripts hold them
(`scripts/README.md` says which enforces what), above all the guard hook that
checks every call while the shift is open. A blocked call is a fact to record
(brief, state file), never something to work around with another command.

## Consent and hard limits

Invoking this skill is the `taking-over` contract: act without asking, decide
within the task's scope and AC, keep everything local. Explicitly:

- No `git push`, no PR, no merge, no status `done` - unless `--push` / `--pr`
  say otherwise (below). `main`/`development` are never touched.
- No messages to people, no external systems written (Linear/Jira comments
  included). Reading them is fine. The one message a shift sends goes to the
  user's OWN Claude Code session named by `report-to:` (`prompts/report.md` section 5).
- No `pm_add_task` for a finding, and no proposed-ticket list either: a
  finding outside the task's scope is DROPPED - not fixed, not filed, not
  suggested. The user has never acted on such a list, so producing one only
  costs them reading. The single exception is a finding that would lose data
  or take the shipped product down; that one gets ONE line in the report,
  named as such. The queue itself is different: intake creates the tasks the
  user handed over as links, before the guard is on.
- Nothing destructive: no branch deletes, no resets discarding work, no edits
  to pm data beyond the tasks being worked (brief, body, links, status, branch).
- No scope creep: nothing beyond the task's AC. A product decision the AC
  does not settle is taken, not parked: the simplest reversible reading,
  recorded as an ASSUMPTION with the excluded alternative and listed in
  `Przed PR-em:` for the user to overturn. Only a hard external blocker
  (credentials, a device, someone else's API) parks a task.
- Decisions: reversible over irreversible, simpler over cleverer. Record each
  decision the moment it is made (state file), never reconstruct at the end.
- Commit messages, branch names and any pushed text read as ordinary human
  work in the repo's language: no shift/session/agent/night wording, no pm ids
  unless the repo's convention carries ticket keys.

## Invocation

```
/solo <tracker-id | task-id | ticket-key | url ...> [--sim|--web|--no-runtime]
             [--push] [--pr] [--max-tasks N] [--max-hours H] [--base <branch>]
             [--report-to <session-name>|<session-id>|off] [--shots <dir>|off]
/solo resume            # continue the newest unfinished shift of this project in THIS checkout
/solo launch [<queue>] [--model <m>] [flags]
                        # no queue = the plan agreed in this conversation
```

- **Queue**: a tracker id = its subs in `order`; explicit ids = that order; one
  id is a queue of one. What runs: status `todo` or `doing`, and `waiting` with
  an empty `waiting_for`. Every other status is skipped and named in the report.
  **`depends_on` makes a stack**: a sub is placed after every id it names
  (ties by `order`) and forks from the head of its dependency's branch; no
  `depends_on` = independent, from the base. What satisfies a dependency and
  what happens to the dependents of a parked one: `prompts/task.md` step 2.
  **An argument may also be a ticket key, a Linear / Jira / Slack / GitHub
  link, or pasted text** - `prompts/intake.md` turns each into a pm task
  first, before the guard is armed.
- **Runtime and base**, in this order: the command's flag, else the tracker's
  line, else pm. So read the tracker (an id list: the first id's parent)
  before you use either. The line stands alone in the tracker's `## Context`:
  `DECIDED: runtime <--web|--sim|--no-runtime>, <who>, <date>` or
  `DECIDED: base <branch>, <who>, <date>`; no other form counts, of two the
  last holds. It is the only thing of this kind taken from a task's text. pm =
  `pm executor show <project>`: the runtime is ON, of the kind its runtime skill
  is, when it declares one; the base is its `base_branch`, else the repo's
  default branch.
- `--no-runtime` skips the pass and every visual claim is reported UNVERIFIED
  with the reason.
- `--push`: push each task's branch after its review. `--pr` implies `--push`
  and opens a draft PR per task with the repo's PR template - for a stacked
  task the PR's base is the dependency's branch, so the PRs form a stack
  merged parent first (the report names the order). Without them the work
  stays local and the report says which branch holds what.
- `--max-tasks` (default: the whole queue), `--max-hours` (default 4): when
  either trips, finish the current task's step, write state, report. The
  real ceiling is the account's usage window, not the clock: a shift that
  exhausts it stalls silently until the window resets, and only a human can
  `resume` it.
- `--base`: the branch every task forks from.
- `--report-to` (only `/solo <queue>`): the running Claude Code session that
  gets ONE message when the shift ends and does the acceptance of the whole
  run. Default: the `report-to:` line in the tracker's Spec, which names the
  session that prepared the queue. No line and no flag = `off`.
- `--shots`: the folder for the user's copies of the screenshots. Default: a
  `shots:` line in the tracker's Spec, else what `scripts/shot.sh --dir`
  prints, inside the project's pm folder. Never a code repo, and never the
  user's personal folders unless they named one. `--no-runtime` = `off`.
- `--digest`: the chat answer at the close is the `session-digest` answer.
  **Hardcoded ON for now**, with or without the flag - never read its absence
  as off (`prompts/report.md` section 4).

## Where a shift runs: the main checkout or a pm worktree slot

A shift works in the checkout it was launched in: the main checkout, or a
**pm worktree slot** - a path listed in the project's `executor.worktrees`
(`pm executor show <project>`, section "Worktree slots"). A slot is how two
shifts run on one project at the same time. You are in a slot when
`git rev-parse --git-dir` differs from `git rev-parse --git-common-dir`. Then:

- **Project: never from cwd.** pm resolves a slot's path to whichever
  project's path encloses it (often the wrong one). The project is the one
  whose `path` is the main checkout,
  `dirname "$(git rev-parse --path-format=absolute --git-common-dir)"`, and
  `pm executor show <project>` must list this directory as a slot. Not
  listed = STOP and report: a worktree-task lane or a scratch worktree is
  not a slot.
- **Ports and device ids: the slot's**, from that `show` block (a slot's
  `.envrc` exports the same values; `printenv WEB_PORT` must match `show`).
  Never the main checkout's. The slot's runtime config
  (`.web-verify/config.md`, `.simulator-verify/config.md`) already names the
  slot's path and ports.
- **Branches**: git refuses to check out a branch another checkout holds
  (`git worktree list`). Never check out the base branch in a slot. Between
  tasks and at the close the slot stays DETACHED
  (`git switch --detach origin/<base>`), so the other shift can take any
  branch it needs.
- **One shift per checkout**, and its state file is the newest
  `~/.claude/pm/<slug>/.shift/*.md` with `## Status: open` whose `repo:` is
  this checkout (`git rev-parse --show-toplevel`): the other checkout's shift
  can be newer, and its queue must not run twice.

## Files

| When | File |
|---|---|
| opening, running, resuming a shift | the table at the top; `templates/state.md` |
| an argument that is not a pm id, or a plan to write down | `prompts/intake.md` |
| what a queue must satisfy for the runner (`solo-prep` reads it) | `prompts/queue-contract.md` |
| start of EVERY task (a worker, or you in `/solo <queue>`) | `prompts/task.md` |
| the runtime pass of a task | `prompts/runtime.md` |
| the acceptance: the coordinator before its report, or the session that gets the closing message | `prompts/acceptance.md` |
| closing the shift: report, details, chat answer | `prompts/report.md` |
| what each script enforces | `scripts/README.md` |
| the worker's definition; install, launcher, the run log | `agents/solo-worker.md`; `README.md` |

## Out of scope

Launching batches, merging, closing tasks (`done` is the user's, on a merged
PR), creating tickets, touching the executor's run-state files, anything on
the VPS runner.
