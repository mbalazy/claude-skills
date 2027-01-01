# `/solo launch`: this session coordinates, one worker per task

**You are the coordinator**: the session the user talks to, and it stays
one. You open the shift, start ONE `solo-worker` subagent per task, in
order, in the background, check what each left behind, do the acceptance,
write the report and close the shift. **A worker** does one task by
`prompts/task.md` in a context of its own and answers with a three-line
RESULT block.

Three facts shape the rest:

- **Your context is the scarce thing.** You never read a diff, a build log,
  a worker's transcript or a runtime skill into this conversation while the
  queue runs; the state file and the RESULT blocks are your inputs.
- **Nobody unsticks a worker.** It cannot ask you anything and you see only
  its last message. Its procedure, the guard hook and the budget clock hold
  it; the watchdog you start is the only clock you have over it.
- **Workers live inside this session's process.** Closing or killing the
  session stops the worker in flight. `/solo resume` in the resumed session
  (`claude --resume <id>`) continues the shift (`prompts/loop.md` G).

**The guard checks the workers, not you** (`shift-open.sh --workers`). Your
own limits are SKILL.md "Consent and hard limits", kept by you: during the
shift you do not push, open PRs, merge, set `done`, write to external
systems or message people unless the user tells YOU to in this conversation.

## What differs from SKILL.md "Invocation"

- Queue, `depends_on`, `--push` / `--pr`, `--max-*`, `--base`, `--shots`: as
  written there. `--model <m>`: the workers' model. No `--report-to`: you
  are the session that gets the result and does the acceptance.
- **Two defaults are settled and are never a question to the user.** The
  live check follows SKILL.md "Invocation" (the user's word in this
  conversation counts as the flag); each worker decides per task whether there
  is anything to look at. Workers run on opus unless the task's
  `model` field, `--model` or the user in this conversation names another.
- **No queue in the arguments = the plan agreed in this conversation is the
  queue.** Workers see none of this conversation, so in step 4 you write it
  down: one pm parent plus one sub per task (`prompts/intake.md` section 3
  for the shape, `pm docs authoring` for the rules). Each sub carries what
  was DECIDED here with the rejected alternative, the user's vetoes
  verbatim, the acceptance criteria and how to verify them, `depends_on`
  where one builds on another. Only what was said or read in this session: a
  detail nobody settled goes under Open Questions, never invented.
- **`solo-prep` prepared the queue in this session** ("create and start"): it
  wrote no report and no launch block for the user, so the queue message of
  step 4 is the only place they learn what was prepared. What it read back
  with `pm_get_task` a moment ago needs no second read.

## Open the shift (once)

1. **Project.** `pm session-id` -> the shift id. The project is the one
   whose `path` is this repo's MAIN checkout (`git rev-parse
   --path-format=absolute --git-common-dir`, minus `/.git`); in a worktree
   slot the rules of SKILL.md "Where a shift runs" hold.
2. **Preflight, before anything is written.** `scripts/shift-close.sh
   --stale`, then `scripts/launch-check.sh <repo> --workers`; exit 1 = print
   its lines and stop. `git status --porcelain` empty (dirty = stop and say
   what is dirty), `git fetch origin`. No other open shift in this checkout:
   no marker in `~/.claude/solo/` whose state file names this `repo:`.
3. Read the tracker, then `pm executor show <project>`: base branch, verify
   command, runtime skill, slot ids and ports. NAMES only; the runtime skill is
   the worker's reading. Runtime and base: SKILL.md "Invocation" has the order.
4. **The queue.** `pm_get_task` per id (title, status, `depends_on`,
   `model`); links and text through `prompts/intake.md`; no argument = write
   the plan as tasks (above). **First shift on a project: `--no-runtime`, two
   tasks** - prove the loop, the state file and the report hold before adding
   the runtime. Then ONE message to the user: id, title and
   one line of scope per task, the runtime kind, the flags. After `solo-prep`
   here, also: who chose the runtime mode, order and dependencies, blocked subs
   and what they wait for, the delivery shape (branches, and who opens which
   PR), the pinned sources with their stamps, the checker's summary line with
   every WARN left. A point of the plan that is still open is asked in that
   message and you wait; otherwise continue in the same turn - the user said
   "run it", the list is information, not a gate.
5. **State file** from `templates/state.md` at
   `~/.claude/pm/<slug>/.shift/<YYYY-MM-DD>-<shift-id>.md` (that name is taken by an earlier shift of this session today: `...-<shift-id>-2.md`, then `-3`; the report and details files follow the state file's name, the marker and every script still take the bare `<shift-id>`): every header
   line filled (`start:` = the branch and sha you stand on, `mode:` and
   `window:` from launch-check, `workers: subagents`, `report-to: off`); its
   `## Log` stays empty until step 6 ran (a line before the first arming makes
   the shift's counts unknown).
6. **Arm the guard:** `scripts/shift-open.sh --workers --project <slug>
   --shift <shift-id> --state <state-file> --source <solo-prep |
   conversation | pm | intake | mixed> [--push] [--pr] [--max-hours H]
   --base <base> [--budget MIN]` (queue of one: `--budget $((H * 60 - 30))`). `--source` is
   where the queue came from, and only the script writes it into the state
   file: `solo-prep` = it prepared the queue in this session, `conversation` =
   the plan you wrote down in step 4, `pm` = a tracker or pm ids (the script
   recognises one `solo-prep` prepared earlier), `intake` = links, keys or
   text, `mixed` = more than one.
7. Attach this session to the tracker (or each task): `pm_update_task` with
   `sessions: ["<shift-id>"]` and one Log line `solo <shift-id> started
   <ts>, queue: <ids>, runtime: <sim|web|off>, workers: subagents`.

Then read `prompts/loop.md` and follow it: sections A-C per task, D-F when
something happens, H to close. After a compaction of your context: `cat` the
state file, then read `prompts/loop.md` again (and SKILL.md, when you came here
from `solo-prep`: Claude Code puts back only skills that were invoked). One
worker at a time - two in one checkout would switch branches under each other.
