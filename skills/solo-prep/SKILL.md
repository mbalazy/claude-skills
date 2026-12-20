---
name: solo-prep
description: Prepares or audits a pm parent + subtask queue that one unattended /solo session in Claude Code can run cold, from an accepted plan, tickets and repo evidence. Decides the runtime mode with the user first, pins live sources as dated copies, records owner approvals, writes subs in the heading contract solo reads, and proves readiness with scripts/check-queue.py. Works in Codex and Claude Code; prepares tasks only and never uses the pm executor; it starts the run itself (as a background session, through solo's launch.py) only when the user asked for that. Use for "/solo-prep", "$solo-prep", "przygotuj solo run", "przygotuj kolejkę solo", "parent i suby pod solo", "sprawdź kolejkę przed solo", "przygotuj solo i odpal", "prep i od razu odpal", or auditing a queue before handoff.
---

# Solo Prep

Output: a queue in pm that a `/solo` session picks up with no memory of this
conversation, plus a launch block for the user. The runner
(`~/.claude/skills/solo`) runs only in Claude Code; this preparation runs in
either host.

Why each step exists - a real queue prepared on 2026-09-14 needed five hand
fixes after handoff: subs written around a browser check the user wanted but
the project lacked, a live contract page edited the same day while every sub
pointed at the older copy, a dependency change the repo reserves for the
owner's approval with no approval recorded, no rule keeping internal pm ids out
of the repo, and one shared paragraph patched by hand in seven subs.

## Step 1 - Scope and runner

1. Name the mode. **Create/update**: the user asked for tasks in pm; that
   covers task writes only - no code, no profile or config edits, no
   messages, and no launch unless the user asked for one ("i odpal", "prep
   and run" - Step 9). **Review only**: write nothing, report proposed changes.
2. Read in full: `~/.claude/skills/solo/SKILL.md` and its `prompts/task.md`,
   `prompts/runtime.md`, `prompts/report.md`; the output of `pm docs authoring`;
   the code repo's `AGENTS.md` / `CLAUDE.md` / rules files. The runner decides
   queue order, branch ancestry, budget and runtime semantics. Where it and
   this skill disagree, follow the runner and say so in the handoff.
3. Resolve the code repo, pm project slug and id prefix (`project.yaml`), base
   branch and hosting (GitHub or GitLab). Leave the checkout alone: a shift
   may be running in it.

## Step 2 - Runtime mode, decided with the user before any sub is written

1. From the plan's criteria, decide whether any sub claims something about a
   screen (appears, reacts, reads). None: code-only, no question needed.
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
5. `--sim`: settle the ONE simulator the run drives (`SIM_UDID`) and a WDA port
   no other simulator holds (`WDA_PORT`), then run
   `<simulator-verify>/scripts/wda-sim.sh ensure <SIM_UDID> --port <WDA_PORT>`
   and require `WDA READY` - for a simulator created for this run above all,
   which has no WebDriverAgent runner at all. `RIG OK` from `rig-check.sh`
   proves the app, not WDA; both are needed. `WDA NOT READY` stops here with
   its printed recovery step (install source, `wda-sim.sh build`, a free
   port). Never uninstall or restart WDA on another session's simulator to
   make this pass. `scripts/check-queue.py` re-proves it with
   `--sim-udid/--wda-port` (or `SIM_UDID`/`WDA_PORT` in the environment) and
   reports NOT READY without it. **Android** (an RN queue on an emulator or
   phone, or a native app whose config's `artifact` is an `.apk`): settle
   `ANDROID_SERIAL` instead, run `ANDROID_SERIAL=<serial>
   <simulator-verify>/scripts/uia2-server.sh ensure` and require `READY`;
   `check-queue.py` re-proves it with `--android-serial/--u2-port`.
6. Record it in the parent `## Context`:
   `DECIDED: runtime <--web|--sim|--no-runtime>, <who>, <date>`. Code-only:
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
4. Just before handoff, read the version stamp again. Changed: re-pin now,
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
  sub with `waiting_for`). The runner gives each task a fixed budget
  (`solo/SKILL.md`, per-task budget) and parks what overruns. Size by these
  signals; write no time estimates.
- `order` 10, 20, 30. `depends_on` holds real prerequisites only - it decides
  branch ancestry, order does not. Every sub gets an explicit, unique `branch`
  in the repo's convention.
- Delivery shape: one accumulated branch and one final MR/PR for a coherent
  feature, or one branch per independent task. `--pr` opens one PR per task,
  so it never goes with a promise of a single MR.
- Model: the user's choice. Set it as `model` and pass it at launch; the field
  alone does not switch a session's model.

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
4. The parent's `## Verification and launch` carries the launch block from
   Step 9.
5. The same section carries **who does the acceptance**, one line at the start
   of a line, outside any code fence. Default, without asking: THIS session -
   the output of `python3 ~/.claude/skills/solo/scripts/report_to.py line`.
   The user named another session: `report_to.py line <its name>` (it must be
   running). The user wants none, or the host is Codex and the user named no
   Claude Code session: `report-to: off`. The shift messages that session when
   it ends. The line holds the id and the name, so neither a later /rename nor
   a resume breaks it.
6. Screenshots need no line: the shift picks the folder itself
   (`solo/SKILL.md`, `--shots`). Only when the user named another folder or
   wants none: `shots: <absolute dir>` (create it) or `shots: off`, next to
   the `report-to:` line.

A write that fails: keep what exists, report exact ids and what is missing,
and do not call the queue ready. A field pm drops is reported; task files are
never patched by hand.

## Step 8 - Prove readiness

```
python3 ~/.claude/skills/solo-prep/scripts/check-queue.py <tracker-id>
# --sim run: python3 ... check-queue.py <tracker-id> --sim-udid <SIM_UDID> --wda-port <WDA_PORT>
# --sim run on Android: python3 ... check-queue.py <tracker-id> --android-serial <SERIAL> [--u2-port <PORT>]
```

The script checks what can be checked mechanically: the heading contract, the
shared block identical everywhere, branches, order, dependencies and cycles,
statuses and blockers, local paths, one dated copy per pinned source, a launch
line with the launcher and `/solo <tracker>`, the `report-to:` line and whether
its session is running, the runtime flag against the profile and
its config, the deny-list mirror in repos with `ask` rules, and - once queue
branches exist - pm ids in commit messages and added lines. Exit 0 = no errors.
Fix every ERROR; fix or explain every WARN in the handoff.

Then re-check pinned version stamps (Step 4.4), read every task back with
`pm_get_task`, and walk `checklists/ready.md` - the judgement checks no script
can make.

## Step 9 - Handoff

Report: task ids with one line each, order and dependencies, blocked subs and
what they wait for, delivery branch and MR/PR shape, runtime mode and who chose
it, pinned sources with stamps, the checker's summary line, where the
screenshots will land, and which session does the acceptance. When that is this
one, say what it takes: this session stays open, in the same permission mode as
the run (bypass) - Claude Code holds a message from a session in another mode
until the user approves it. Then the launch
block for Claude Code. The launcher is the user's command for unattended
runs (`claude --dangerously-skip-permissions --autocompact 400k`, usually
behind a shell abbreviation named in their CLAUDE.md): bypass permissions, a
400k compaction window, and `--setting-sources user,local` in repos whose
shared settings carry `ask` rules. No `--push` or `--pr` without the user's
explicit word.

===== PROMPT START =====
```
cd <code-repo>
<launcher> --model <model>
/solo <tracker-id> <--web|--sim|--no-runtime> --base <base>
```
===== PROMPT END =====

A shift already open for the project continues with `/solo resume`.

**Launching it yourself** - only when the user asked for the run to start
(in the request, or after reading the handoff), only in Claude Code, and
only when the checker exited 0 and `checklists/ready.md` holds. Asked up
front = no second confirmation: the questions of Steps 2 and 5 were the
user's say. Run the same line as the block, through the runner's launcher:

```
python3 ~/.claude/skills/solo/scripts/launch.py --repo <code-repo> --model <model> \
    <tracker-id> <--web|--sim|--no-runtime> --base <base>
```

Add every other `/solo` flag the user gave (`--max-hours`, `--max-tasks`),
to this line and to the block alike. `<code-repo>` is the directory of the block's `cd` line - the checkout the
shift works in, a pm worktree slot when the queue was prepared for one
(never the main checkout then). It starts the shift as a background session
there and names THIS
session for the report; exit 1 with `REFUSED:` lines or `Workspace not
trusted` means nothing started - give the user the line and the block, fix
nothing in their checkout. After a start follow solo's SKILL.md section
"`/solo launch`" (tell the user the session id and `claude attach` / `logs` /
`stop`, one `launch.py status <id>` after about three minutes). The handoff
report still goes out, with "started: <id>" in place of the block. Not asked
= do not launch anything yourself.

## Step 10 - When the shift reports back

Its closing message arrives in this session on its own; do not poll for it.
Read `~/.claude/skills/solo/prompts/acceptance.md` and do the acceptance it
describes.

## Hosts

- Claude Code: `/solo-prep <plan / tickets / queue> <create | review>`.
- Codex: `$solo-prep ...`. pm MCP writes prompt for approval unless
  `~/.codex/config.toml` sets `approval_mode = "approve"` for them (set on
  this machine 2026-09-14 for `pm_list_tasks`, `pm_list_projects`,
  `pm_journal_list`, `pm_add_task`, `pm_update_task`). The runner and its guard
  hook do not exist in Codex - the launch block goes to the user.

Domain facts belong in the tasks, not in this skill.
