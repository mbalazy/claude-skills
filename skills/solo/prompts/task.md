# One task, start to finish

Read this file at the start of every task and again after any compaction of
your context. Everything about the task comes from pm and the repo, not from
what you remember. `scripts/...` below means `<this skill>/scripts/...`.

**Who is reading.** In a shift with workers (`/solo launch`) you are a
`solo-worker` doing ONE task: your prompt gave you the task id, the state
file, the shift id, the skill directory, the checkout, the base branch, the
flags, the runtime kind and the screenshot folder (the state file's header
repeats them and wins when the two disagree); you never start another task,
close the shift or write its report, and after step 11 you stop. In a shift
without workers you are the shift: the same values are in the state file's
header, step 11 does not apply, and after step 10 you take the next id.

## 1. Cold start

1. `pm_get_task <id>`: brief, Spec (`## Description`, `## Context`,
   `## Acceptance Criteria`, and when batch-prep wrote them `## Bug as the
   user sees it`, `## Reporter's scenario`, `## Verification recipe`), Log,
   links. The live ticket (Linear/Jira link) beats every local copy - read it
   and its comments when a link exists. Criteria marked "derived by
   solo" are yours to deliver as written; the report says they were
   derived, the user strikes what they disagree with in the morning.
2. Decide the runtime need NOW, from the AC: a claim about what appears on
   screen or how a control reacts = runtime pass required; everything else =
   gate only. Write it in the state file line for this task. With `Runtime:
   off` in your prompt there is no pass: step 6 is skipped, every such claim
   is reported UNVERIFIED (runtime off) and the brief's `Sprawdzone:` says so;
   the task still finishes. **A dead rig parks**: when the state file's `rig:`
   line says `DEAD`, the claims are UNVERIFIED too, with its verdict, but a task
   with a criterion about a screen ends parked (step 9).
3. **The dependency rule of step 2 comes first.** A dependency that is not
   satisfied = write the `untouched` Progress line it describes and go
   straight to step 11 (without workers: to the next id): no `doing`, no `sessions`, no `task-start`, no branch.
   Otherwise: `pm_move_task` -> `doing` (if not already), then `pm_update_task` with
   `sessions: ["<shift-id>"]` on THIS task too (the tracker got it at Step
   0; a sub the user opens from the board must lead to this session as
   well). Stamp the clock:
   `scripts/note.sh <state-file> task-start <id>` - the budget counts from
   here: the shift's (120 min unless its opening set another) or
   `budget: <minutes>` at the start of a line in this task's Spec, the smaller of
   the two; give the Spec's to every `tick.sh` as its second argument.
   `scripts/tick.sh <state-file>` at the top of steps 4, 5, 6 and 7 tells
   you where you stand (exit 1 = over budget: note it, kind `budget`, form below,
   then step 8 as parked and 9-11; no exceptions, the budget was decided before you started).
4. Scope check. Something outside the repo that the task does not provide
   (credentials, a device, another team's API) parks it now (step 9, `Stan:
   nie naprawione`, the missing thing named). A PRODUCT decision the AC does
   not settle does NOT park: take the simplest reversible reading (the one
   the existing code makes cheapest to change), record it as `ASSUMPTION:
   default = X, EXCLUDED: Y because ...` in `record.md` (step 8) and in
   `Przed PR-em:`,
   and continue: a night lost to a question nobody can answer is worse than
   either reading.

**Three rules about the tools, for the whole task:**

- **The state file is written ONLY by `scripts/state.py` (the sections) and
  `scripts/note.sh` (the Log).** No `sed -i`, no `python3 -c`, no Edit, no
  heredoc over it. A regex aimed at one line once overwrote the whole Queue
  section (journal 20260910-f33c); `state.py <file> sections` after an append
  shows where the line actually landed, and `state.py` exits 1 - writing
  nothing - when the section or the task id is not there.
- **This session's Bash tool is zsh, not your fish shell.** `set X`, `and`,
  `or`, `string ...` fail here. Write POSIX: `VAR=value`, `&&`, `||`, `$(...)`.
- **An incident is noted the moment it happens, or it is lost**, typed exactly
  as below, no interpreter in front and nothing indented: only in that form does
  the guard take the text as data. Kinds: `hang` (a command hung or hit its
  timeout), `false-pass` (a reading you took as evidence and later refuted),
  `bad-call` (a decision you reversed), `compaction` (a step redone or skipped
  after one), `budget` (`tick.sh` says over: what ate the time), `denied` (the
  permission mode refused a call), `stall`. The close finds the guard's blocks
  itself. A rig that lied goes to the rig journal (`prompts/runtime.md`).
```
scripts/note.sh <state> incident <id> <kind> <minutes lost> <<'EOF'
symptom: the app didn't start, `npm run dev` printed nothing
assumed: the port was taken (leave out if you concluded nothing wrong)
cause: a stale lock file (leave out unless verified)
EOF
```

## 2. Branch

**The parent branch is decided by `depends_on`** (from `pm_get_task`), never
by what you worked on last:

- **Empty `depends_on`**: from the base, fresh - `git fetch origin`, then
  `git switch -c <branch> --no-track origin/<base>` (`--no-track`: without it
  the fork's upstream is the BASE and a bare `git push` would aim at it).
  Never `git switch <base> && git pull` - the guard blocks pull/merge/rebase ON the base branch (the local
  base is the user's; origin/<base> is the truth you fork from). Independent
  tasks never share a branch: a shared branch makes the morning PRs
  impossible to review separately.
- **`depends_on` names tasks**: every one of them must be satisfied, else
  this task is not started (below). Satisfied = ANY of:
  - its `## Progress` line in the state file says `done` with a green gate
    in THIS shift;
  - its branch is in the base. The veto comes first: a dependency whose last
    outcome, in this or an earlier shift, was parked or red is never satisfied
    by its branch being in the base, only by the override line. Any other one
    is in the base when the tip of its branch is an ancestor of `origin/<base>`
    AND either its pm status is done, merged or pushed, or the tip is not the
    commit its branch was created at. Each line prints what holds
    (`<dep-branch>` = the local one, else `origin/<dep-branch>`):
```
git merge-base --is-ancestor <dep-branch> origin/<base> && echo "in origin/<base>"
C=$(git reflog show --format=%H <dep-branch> | tail -1); [ -n "$C" ] && [ "$C" != "$(git rev-parse <dep-branch>)" ] && echo "had commits of its own"
```
  - a dependency from an EARLIER shift: its branch (the task's `branch`
    field) exists - locally or on origin, either is a foundation - with
    commits beyond `origin/<base>`, and its last recorded outcome was
    green: the brief's `Stan:` reads `naprawione` / `zrobione`, or its
    Log's last `solo <shift-id>` entry records a green gate. A push is NOT
    required: a shift without `--push` never pushes and never reaches
    `pushed`, so demanding it blocked every stack split across two shifts;
  - THIS task's Spec carries an override line, which wins over all of the
    above: `depends_on override: <dep-id> counts as satisfied (user,
    YYYY-MM-DD)`, optionally ` - <reason>`. The user's decision is the
    proof; fork from the dependency's branch wherever it lives.
  Parked or red = the brief's `Stan:` reads `częściowo` / `nie naprawione` /
  `nie zrobione`, or the last task-end in its Log is `parked`: NOT satisfied
  without the override line, in the base or not.
  The parent is the dependency's branch (`pm_get_task` -> `branch`):
  `git switch <dep-branch>` (or `origin/<dep-branch>` when only there),
  then `git switch -c <branch>`; with several dependencies, fork from the
  first one in queue order and `git merge` the others' branches in. A
  dependency already in the base is satisfied and contributes nothing - the
  base carries it. Record `parent: <dep-branch>` in `record.md` (step 8) and
  in the state file's `## Progress` line.
- **A branch another checkout holds** (`git worktree list`: the main
  checkout, a pm worktree slot, another shift): git refuses to switch to
  it. Fork from `origin/<that-branch>`, or from its sha (`git switch -c
  <branch> <sha>`); never `--ignore-other-worktrees`, never remove or
  touch the other worktree.
- **This task already has a branch from an earlier shift** (its `branch`
  field names a branch that exists with commits beyond its parent): continue
  on it - `git switch <branch>`, never fork again, never rebuild what its
  brief says is done; the dependency rule above still decides whether it
  starts at all. Record `parent: <dep-branch> (continued from <sha>)`.
- **A dependency that is not satisfied** (parked, red, untouched, or
  unresolvable: a cycle, an id that is neither in the queue nor in the base nor
  on any branch, local or origin): do not move the task to `doing`, do not branch, do not stamp `task-start`. State file `## Progress`: `<id> ·
  untouched: waits for <dep-id> (<parked|red|untouched|unknown>)`, and the
  report says "nie ruszone, bo czeka na X" (untouched, waiting for X). Never work around it by forking
  from the base - the code would be built against a foundation that is not
  there.

Name: the task's `branch` field when set, else the repo's convention
(`fix/<slug>`, `feat/<ticket-key>-<slug>`). Record the branch on the task
(`pm_update_task branch`).

**Before the gate and the runtime pass, bring the base in**: `git fetch
origin && git merge origin/<base>` on the task branch (the guard allows
merge/pull/rebase on a task branch; it blocks them only ON the base branch).
Verifying code that does not carry the current base is verifying something
that will never ship. A conflict you can settle inside the task's files is
settled; anything wider parks the task with the conflict named. On a stacked
branch the base usually arrived through the parent (it merged the base
before its own gate); merge it again only when `git merge-base --is-ancestor
origin/<base> HEAD` says it is missing, and then say so in the Log - the
reviewer's diff (step 7) will carry those base commits too.

## 3. Plan, briefly

Read the code the task touches before writing any. Reuse before creating.
Write 2-6 checkpoint lines into the state file (what, which files, how it is
verified). A checkpoint is one commit. No spec document, no design doc - the
Spec in pm is the spec.

## 4. Build

Per checkpoint: implement against the repo's real patterns (its CLAUDE.md /
AGENTS.md / architecture doc, and the nearest existing example), add the test
the repo's convention requires, run the project's validation command, fix at
the source (never disable a rule, never `@ts-ignore`, never `--no-verify`),
then commit with an explicit pathspec after `git diff --cached --stat` shows
exactly this checkpoint's files.

Throwaway instrumentation (a log line, a hardcoded prop, an overlay) comes out
before the commit; `git status` clean is part of "done".

A red the validation reports in files you did not touch: confirm on the base
branch that it is pre-existing, say so in one line in the task Log, do not fix
it here and do not propose a ticket for it.

## 5. Gate

The project's full verification command (`executor.verify` from `pm executor
show`, else the repo's `make check` / `npm run validate` equivalent), on the
whole branch, once more after the last commit. The numbers go to the Log:
`scripts/note.sh <state> gate <id> exit <n> <tests, files, time>`. The gate
command with the last lines of its output goes VERBATIM into `record.md` -
the report quotes that block, never a sentence about it. Red gate = not
done; fix or park.

**Gate proof - once per package per shift, before the first gate.** `grep
gate-proof <state>` first: a line that covers the package you touch means an
earlier worker of this shift proved it, skip the proof. A green gate proves
nothing until it has been seen red. Break one file the change
covers on purpose: `expect(1).toBe(2)` in an existing test of a package this
task touches, or a type error in a file you edited. Run the FULL gate command.
Expect red. If it comes back GREEN the gate does not reach that package - a
turbo filter matching zero packages, a warm turbo cache, an empty `dist`, a
lint ratchet, or a build still running in the background and read as finished.
Fix the command or the filter, or write `GATE BLIND: <package>` in the Log,
BEFORE you call anything verified. Then undo the mutation (`git checkout --
<file>`) and confirm `git status` is clean. One Log line:
`scripts/note.sh <state> gate-proof <exit code under the mutation> <package> <command>`. Which packages the
gate must touch is the Spec's `## Verification recipe`; that list is what the
proof is run against.

**The fast gate never replaces the full one.** A single-package filter in
step 4 belongs to the build loop; step 5 runs the project's full command on
the whole branch before the reviewer.

## 6. Runtime pass (when step 1 said so)

Read `prompts/runtime.md` and do exactly that. Outcome per visual claim:
CONFIRMED / REFUTED / UNVERIFIED with the evidence path or the reason. A
REFUTED claim reopens step 4 for that point, within the budget. Each step that
shows something also goes to the user's folder (`scripts/shot.sh`).

## 7. One reviewer, no rounds

Spawn ONE subagent (`subagent_type: diff-reviewer`) with: the checkout path,
the range `<parent>...HEAD` (`<parent>` = the base, or the dependency's
branch for a stacked task - the dependency's own changes are its own
review's business), the task's AC and the list of tests added. Nothing about
how the change was written. The agent (`~/.claude/agents/diff-reviewer.md`)
carries the contract - correctness defects and AC gaps only, each with
file:line and a failure scenario, no style, an empty list is a valid answer -
and a hook keeps it read-only. Without that agent type on the machine:
`general-purpose` with the full diff and that same contract as the
instruction. Do not name the agent and do not ask for a background run: from
inside a worker the Agent tool then returns the review itself.

**`review.md` is the review.** Before spawning (and before a retry): `mkdir
-p <the folder of record.md>` and move an existing `review.md` there to
`review-<HHMM>.md` - the folder outlives shifts and an old report must never
pass for this diff's. End the reviewer's prompt with: "Before answering, write
your full report to `<that folder>/review.md` with one Bash heredoc; its first
line is the head sha you reviewed. That folder is outside the repo: it is the
delivery channel, not an edit." Then read the file, whatever the Agent call
returned: in auto permission mode the call returns no report at all, and a
reply to a message would reach the session that runs the queue, never you.
If the call returned before the file exists, wait for it in the foreground
(`until [ -s <folder>/review.md ]; do sleep 10; done`, Bash timeout 600000, at
most twice). Do not message the reviewer.

Then triage yourself: fix only findings that are real defects INSIDE the
task's scope (commit separately: one commit per finding, message names the
defect, not the review). Findings outside the task's scope are DROPPED - one
line in `record.md` at most, never a proposed ticket and never a fix.
Findings you disagree with are recorded in `record.md` with one line of why.
**No second review round** - the morning PR review is the second pair of
eyes, and a reviewer almost never returns an empty list, so a confirming
round buys nothing.

**The reviewer is a condition of done, exactly as the gate is.**

- **A missing or empty `review.md`, or one whose first line names another
  sha, is a failed review**, whatever text the Agent call returned.
- **One retry, same prompt.** A report cut off (`[result truncated`) or an
  API failure (529 Overloaded, a timeout) buys ONE more attempt with the
  same prompt. Not two, not a reworded one.
- **After the second failure the task is NOT done.** Its outcome is `parked
  REVIEW-MISSING <reason>`; steps 8-10 record it (ONE `task-end` line, in
  step 10). The brief's
  `Przed PR-em:` carries "the review did not take place (<reason>)", and section 1
  of the report says it in plain words. A task nobody reviewed ships no more
  than a task whose gate was red.

## 8. Record

First `scripts/tick.sh <state-file>` once more, only for a task not already
parked for its budget (that one has its note and stays parked). Over budget HERE
parks nothing that is done and green, whatever its line says: write the `budget`
incident note (step 1), record the task and keep the outcome it came with.

- **Brief** (overwrite): these four lines first, as the report will carry them,
  then at most two sentences of technical end state (branch, head sha, gate
  numbers). Plain words, no numbers, paths or names from the code in the four.
  Labels and verdicts verbatim: pm's cockpit parses them, in Polish on purpose.
  - `Bug:` what the user runs into (a feature: could not do before), one sentence
  - `Stan:` **naprawione** / **częściowo** / **nie naprawione** (a feature:
    **zrobione** / **częściowo** / **nie zrobione**), then one sentence: what now
    happens on that screen. "Częściowo" names what still misbehaves, and is the
    most a task with a missing review gets
  - `Sprawdzone:` one sentence: where and how, and whether it was the reporter's
    own scenario or a stand-in (then: what the human can do to close the gap);
    runtime off or rig down: that, and why
  - `Przed PR-em:` what still stands between the branch and a PR, each with its
    reason, the criteria solo derived among them, or "nic"
- **`record.md`** in `~/.claude/pm/<slug>/.shift/evidence/<task-id>/`, filled
  as you go: the checkpoints and their commits, the gate numbers, the
  `OBSERVED:` lines and runtime verdicts with evidence paths, the reviewer's
  findings and what was done with each, the `ASSUMPTION:` lines with the
  excluded alternative. A later shift on the same task appends a section
  headed `solo <shift-id>`, never overwrites.
- **Log** (`body_append`): ONE line, `<date> solo <shift-id>: done | parked,
  gate green | red, <branch>@<sha>, <path of record.md>`. The gate word is
  read by a later shift that stacks on this task (step 2), so it is always
  there. The Spec stays as prepared: an assumption becomes a decision only
  when the user accepts it.
- **Links**: `branch` already set; `pr` when `--pr` opened one; when this task
  has screenshots in the user's folder, `screenshots: <the shots: folder>`, and
  `record.md` lists their file names.
- **State file**: `scripts/state.py <file> append <Section> <text>`, and
  `scripts/note.sh` with `task-start` / `task-end` as arguments of their own.

## 9. Status and delivery

- Done and green: `--push` -> `git push -u origin <branch>`; `--pr` (it always
  comes with `--push`: push first) -> a
  draft PR with the repo's template, title in the repo's convention, body
  from the brief's four lines rewritten in the repo's language, no shift
  wording. A stacked task's PR targets its parent branch (`gh pr create
  --base <dep-branch>`; the dependency's PR exists because it was pushed
  and opened in its own step 9) and its body's first line names the PR it
  is stacked on - a PR against the base would show the dependency's diff
  as this task's. Then `pm_move_task` -> `pushed` when the project's statuses have
  it and the branch is on origin; otherwise the task stays `doing`. Without
  the flags the guard hook blocks push and PR - that is the contract, not an
  obstacle: record "branch ready locally" and move on.
- Parked (budget, scope, red gate, rig down with a visual AC): commit what is
  green, brief says `Stan: częściowo`/`nie naprawione` with the reason and
  the exact next step; status stays `doing`; nothing pushed unless `--push`
  and the branch is at least green, and never one a dead rig parked.
- Never `done`, never `waiting` (the user decides who is waited on).

## 10. Leave the checkout ready for the next task

`git status` clean, no stray worktrees, no leftover test data you created
outside the repo unless the state file lists it under `## Cleanup`. Update the
state file: the task's `## Progress` line (`<id> · <done | parked: why> · <branch>@<sha>
· from <base|dep-branch> · <minutes> min · runtime <verdict>`, for the reader only:
the run log takes the minutes from the Log's stamps), decisions,
cleanup, and
`scripts/note.sh <state-file> task-end <id> <done|parked> <one line>`.
Without workers: then the next id. In a pm worktree slot finish with `git switch --detach`: a slot left on the
task's branch makes git refuse that branch to every other checkout.

## 11. The RESULT block (a worker only)

Your last message, exactly this and nothing around it:

```
RESULT <task-id>: done | parked: <reason> | untouched: <reason>
branch: <branch>@<sha> | none
record: <absolute path of record.md> | none
```

Everything else (gate numbers, runtime verdicts, review findings,
assumptions, blocked calls) is in `record.md`, which the report is built
from. A call the guard blocked or the permission mode denied ("denied by the
Claude Code auto mode classifier") is one line in `record.md`; do not reach
the same effect another way, and park only when the task cannot be finished
without it.
