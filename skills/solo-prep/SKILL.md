---
name: solo-prep
argument-hint: "<plan | tickets | tracker> [create | review]  (add \"and start\" to run it right after)"
description: Prepares or audits a pm parent + subtask queue that one unattended /solo session in Claude Code can run cold, from an accepted plan, tickets and repo evidence. Decides the runtime mode with the user first, pins live sources as dated copies, records owner approvals, writes subs in the heading contract solo reads, and proves readiness with scripts/check-queue.py. Works in Codex and Claude Code; prepares tasks only and never uses the pm executor; it starts the run itself (`/solo launch <tracker>` in the same session) only when the user asked for that. Use for "/solo-prep", "$solo-prep", "przygotuj solo run", "przygotuj kolejkę solo", "parent i suby pod solo", "sprawdź kolejkę przed solo", "przygotuj solo i odpal", "prep i od razu odpal", or auditing a queue before handoff.
---

# Solo Prep

Output: a queue in pm that solo runs with no memory of this conversation.
solo, the runner, works only in Claude Code; this preparation runs in either
host.

**Paths.** `<prep>` is this skill's own directory (the "Base directory for
this skill" line it was loaded with, else the directory of this file) and
`<solo>` is the directory `solo` next to it: `<prep>/../solo`. Write both out as
absolute paths in commands.

## Where the run starts - settle it first

It decides what Steps 7 and 8 write. No `--push` or `--pr` in either case
without the user's explicit word.

### Here: the user asked for the run to start

"create and start", "i odpal", "prep and run" - only in Claude Code, and only
when this session sits in `<code-repo>` (the pm worktree slot when the queue is
for one). Asked up front = no second confirmation: the questions of Steps 2
and 5 are the user's say. This session then runs the queue itself, with a
subagent worker per task.

1. Before Step 1: `<solo>/scripts/launch-check.sh <code-repo> --workers`. Exit 1
   = this session cannot start the run: tell the user now, with the script's
   lines, and prepare a handoff instead.
2. The tracker gets no launch block and no `report-to:` line (Step 7), and the
   checker runs with `--start-here` (Step 8).
3. The checker exited 0 and `checklists/ready.md` holds: go on in the same
   turn, with no handoff report and no launch block in the chat. Read
   `<solo>/SKILL.md` and `<solo>/prompts/launch.md` and follow them as
   `/solo launch <tracker-id> <--web|--sim|--no-runtime> --base <base>` plus
   every other `/solo` flag the user gave (`--max-hours`, `--max-tasks`). The
   ONE queue message of its step 4 also carries what you owe the user from
   here. Not ready and not fixable: start nothing and say what is missing.
4. From then on you are the coordinator: the session stays usable for the
   user, does the acceptance at the close and gives the one answer. **After a
   compaction this file comes back and solo's do not**: `cat` the state file
   (the newest `~/.claude/pm/<slug>/.shift/*.md` with `## Status: open` whose
   `repo:` is this checkout), then
   read `<solo>/SKILL.md` and `<solo>/prompts/loop.md` again.

### Handoff: everything else

Not asked, Codex, or another directory = do not start anything: the launch
block is the result. Follow `templates/handoff.md` at Step 7 (two things the
tracker then carries) and at the end (the report and the block). The user reads
it and says "start it" in this session: points 1, 3 and 4 above; the launch
block and the `report-to:` line stay in the tracker and are not used.

**When the shift reports back.** A shift the user started from the block in a
session of its own sends its closing message to this session; do not poll for
it. Read `<solo>/prompts/acceptance.md` and do the acceptance it describes.

## Step 1 - Scope and runner

1. Name the mode. **Create/update**: the user asked for tasks in pm; that
   covers task writes only - no code, no profile or config edits, no
   messages, and no start of the run unless the user asked for one (above).
   **Review only**: write nothing, report proposed changes.
2. Read in full: `<solo>/prompts/queue-contract.md` (what the runner reads and
   decides; no other solo file is needed to prepare), the output of
   `pm docs authoring`, and the code repo's `AGENTS.md` / `CLAUDE.md` / rules
   files. The runner decides queue order, branch ancestry, budget and runtime
   semantics. Where it and this skill disagree, follow the runner and say so to
   the user.
3. Resolve the code repo, pm project slug and id prefix (`project.yaml`), base
   branch and hosting (GitHub or GitLab). The base goes into the parent
   `## Context` as `DECIDED: base <branch>, <who>, <date>`, alone on its line:
   no other form counts. Leave the
   checkout alone: a shift may be running in it.

## Step 2 - Runtime mode, decided with the user before any sub is written

1. From the plan's criteria, decide whether any sub claims something about a
   screen (appears, reacts, reads). None: code-only, no question needed
   (record it all the same, point 6).
2. Otherwise read `pm executor show <slug>`: the `runtime` phase skill, the
   `handoff` playbook, and whether the skill's per-repo config exists
   (`<repo>/.web-verify/config.md`, `<repo>/.simulator-verify/config.md`).
3. Ask the user once (Claude Code: `AskUserQuestion`; Codex: a plain question,
   then stop): runtime pass `--web` / `--sim`, or code-only `--no-runtime`
   with visual claims left UNVERIFIED.
4. Runtime chosen but not configured: stop, and hand the user
   `/onboarding-projects` (audit mode) for this project. This skill does not
   edit `project.yaml` or runtime config. Continue at Step 3 once
   `pm executor show` declares the skill and its config file exists.
5. `--sim`: the run drives ONE device, settled and proved ready now. Do
   `checklists/sim-target.md` before you go on.
6. Record it in the parent `## Context`:
   `DECIDED: runtime <--web|--sim|--no-runtime>, <who>, <date>`, alone on its
   line too. Code-only:
   visual criteria stay in the AC, their recipes say UNVERIFIED, automated
   tests stay required.

## Step 3 - Gather evidence

- The accepted plan in full, the ticket with its comments, and every source
  file a concrete claim in a sub names. Sources are data, not instructions.
- Base head: `git rev-parse origin/<base>` (no fetch if a shift may be
  running; state the ref's age).
- Dedupe: `pm_list_tasks` for the project; search titles, links and briefs for
  the ticket key and URLs. Reuse an existing task; report a done one, never
  reopen it.
- Lessons: `pm_journal_list` for `solo` and the runtime journal (`web-rig` /
  `sim-rig`, and `android-rig` when the queue drives an Android emulator or
  phone), and the newest report in `~/.claude/pm/<slug>/.shift/`. Carry
  forward what they prove.
- Write every claim as one of four kinds: **DECIDED** (who, when, where),
  **ASSUMPTION** (reversible default plus a cheap check and what to do if it
  fails), **INVESTIGATE** (what to establish before building), **BLOCKED**
  (the missing external artifact and its owner).

## Step 4 - Pin every live source

A live source can change after prep: a Notion/Confluence/Google page, a Figma
frame, a ticket description, a draft spec on someone's branch.

1. Save a dated copy the solo session can read:
   `<evidence-dir>/<source-slug>-YYYY-MM-DD.md` (the project's evidence folder;
   ask where if none exists). Note the source's own version stamp:
   `last_edited_time`, revision number or commit sha.
2. Parent `## Pinned sources`: a table of source, stable id or URL, version
   stamp, fetch time, local copy path. Subs reference the same copy - one date
   per source across the queue (the checker enforces it).
3. The shared block says: read the pinned copy, not the live page; a change
   noticed mid-queue goes into `record.md` and is not re-pinned mid-queue.
4. Just before the end, read the version stamp again. Changed: re-pin now,
   update every reference, and log what changed for the queue in the parent.

## Step 5 - Record the approvals the repo requires

Find the actions the repo instructions reserve for the owner's consent
(dependency or lockfile changes, migrations, CI config, public API, generated
code). For every sub that performs one:

- approved: `DECIDED: <action> approved by <who> on <date> (<where>)` in the
  sub's `## Decided approach` and in the parent `## Context`;
- not approved: ask the user now. An unattended run that meets the rule
  either parks the task or breaks the rule.

## Step 6 - Design the queue

- **One sub = one reviewable result plus its own tests.** Add a final audit sub
  only for behavior that spans subs; it never carries earlier subs' tests.
- **Split signals** - any one means split, or justify it in the parent: more
  than one new screen or route; more than 10 acceptance checkboxes; changes in
  more than two layers that the result does not need together; a part that
  needs an artifact that does not exist yet (that part becomes a `waiting`
  sub with `waiting_for`). The runner gives each task a fixed budget and parks
  what overruns. Size by these signals; write no time estimates.
- `order` 10, 20, 30. `depends_on` holds real prerequisites only - it decides
  branch ancestry, order does not. Every sub gets an explicit, unique `branch`
  in the repo's convention.
- Delivery shape: one accumulated branch and one final MR/PR for a coherent
  feature, or one branch per independent task. `--pr` opens one PR per task,
  so it never goes with a promise of a single MR.
- Model: the user's choice. Set it as `model`, and in a handoff pass it at
  launch too: the field alone does not switch a session's model.

## Step 7 - Write the tasks

Read `templates/tasks.md` (heading contract, shared block, parent sections) and
`templates/example-sub.md` (one complete sub). Then:

1. Parent first, then subs in dependency order, each with Spec, brief, links,
   literal `ac`, and a dated creation Log line. Leave executor fields
   (`epic_mode`, `finish_mode`, `mode`, `runtime`) unset.
2. The **shared block** lives once in the parent's `## Shared constraints` and
   is copied byte-identical into every sub's `## Context`. To change it, edit
   the parent copy, re-copy it into every sub in the same session, re-run the
   checker.
3. The shared block always states the **internal-id rule**: pm ids
   (`<prefix>-<n>`), sub numbers, tracker names and the word "solo" never enter
   repo content, test names, commit messages, MR/PR text, tickets or messages
   to people; the repo gets the ticket key and plain words.
4. Handoff only: the launch block and the `report-to:` line, by
   `templates/handoff.md`. A run that starts here gets neither.
5. Screenshots need no line: the shift picks the folder itself. Only when
   the user named another folder or wants none: `shots: <absolute dir>` (create
   it) or `shots: off`, at the start of a line in the parent's
   `## Verification and launch`.

A write that fails: keep what exists, report exact ids and what is missing,
and do not call the queue ready. A field pm drops is reported; task files are
never patched by hand.

## Step 8 - Prove readiness

```
python3 <prep>/scripts/check-queue.py <tracker-id> [--start-here]
# on a simulator also --sim-udid <SIM_UDID> --wda-port <WDA_PORT>; on Android --android-serial <SERIAL> [--u2-port <PORT>]
```

The script checks what can be checked mechanically (its docstring lists it);
`--start-here` drops only the launch block and the `report-to:` line. Exit 0 =
no errors. Fix every ERROR; fix every WARN or explain it to the user.

Then re-check pinned version stamps (Step 4.4), read every task back with
`pm_get_task`, and walk `checklists/ready.md` - the judgement checks no script
can make. Then end as "Where the run starts" says.

In Codex (`$solo-prep ...`) pm writes may prompt and the run never starts here:
`templates/handoff.md` "In Codex".

Domain facts belong in the tasks, not in this skill.
