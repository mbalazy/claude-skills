# Runtime pass

You own the runtime alone for your task - one simulator (or one dev server
and browser), no other worker runs meanwhile, no lock protocol. The workers
before you used the same rig: the state file's `rig:` line is what they left. What follows are the
rules under which a reading counts as evidence. They come from
`batch-finish` / `batch-finish-auto` (the acceptance skills) and are what
separates a verified task from a confident false PASS.

## Which tools

`pm executor show <project>` names the runtime skill (`simulator-verify` or
`web-verify`), its scripts, the rig skill (`starting-local-rig`) and the
playbook. The skill's SKILL.md holds the measurement and instrumentation
techniques and its per-repo config (`.simulator-verify/config.md`,
`.web-verify/config.md`) holds the screen map, deep links, ports, test data.
**Read the runtime skill's SKILL.md and the playbook in full before your
first runtime pass, and again after a compaction** - a re-injected copy is
truncated and its scripts are unusable without the numbered sections.

Slot ids and ports: in the MAIN checkout use the main checkout's runtime
(the config's default device / Metro port / dev server port), not a
worktree slot's. In a pm worktree slot (`pm executor show` lists your checkout as a slot)
use that slot's env from `pm executor show`, never the main checkout's. Export what the skill says a hand
session must export (`SIM_UDID`, `WDA_PORT`, `WEB_PORT`) from the config,
once, and write the values into the state file. On Android that is
`ANDROID_SERIAL` (and `U2_PORT`), and the rig check is `android-rig-check.sh`
wherever this file says `rig-check.sh`.

**A long written scenario may go to the `device-check` agent** (several screens,
or the same scenario on more than one device; the runtime skill's SKILL.md,
"Long checks go to the `device-check` agent", has the hand-off). It keeps the
element trees and screenshots out of this session, which matters over a whole
shift. Every rule in this file still binds you, not the agent: you pass the rig
gate before launching it, you run both controls, and you open the screenshot
behind each verdict before it enters `record.md`. One screen, a few taps: do it
yourself, it is faster. End the agent's prompt with "write your report to
`<the folder of record.md>/device-check.md` before answering" and read that
file: in auto permission mode its answer does not come back to you.

## Rig gate - no green rig check, no reading

**A native app** (the runtime config's `app type` line says `native`: Swift /
Kotlin, no Metro): the same rig checks hand over to `native-rig-check.sh` and
print the same `RIG OK` / `RIG DEAD`. A code change reaches the app only
through `native-build.sh` (build + install + record), never a reload: run it
after every change that the next observation round depends on, then the rig
check. `RIG DEAD` naming a changed tree or another installed build is fixed by
`native-build.sh` (or its `--install-only`, which it names) - that is the
normal loop, not a dead rig, and does not use up the shift's one cold start.

Before EVERY round of observation - not only the first one of the shift, and
not only after something that could swap what the app runs (branch switch,
rebuild, Metro/dev-server restart, package install): the runtime skill's
`rig-check.sh` must print `RIG OK` for THIS tree. Never report an observation
from a session whose rig check did not pass; a `RIG DEAD` verdict, a silent
instrumentation or a `js-error` is a fact about the rig, never about the code.

**On the web, check the API too.** A dev server that has taken a series of hot
reloads can serve the page from cache with a dead API proxy behind it, and a
rig check that only GETs `/` calls that green: vega-247 (2026-09-21) spent ten
minutes and recorded one false CHANGED that way. Pass `--api-path <route>` for
the routes the screen reads (or put them in the project config's `api_probe:`
and rig-check takes them from there). **Two `RIG DEAD` verdicts in a row on
the API = cold restart of the dev server**, then the one-cold-start rule below
applies as usual.

**Rig down: one cold start per shift, then stop paying.** Read the state
file's `rig:` line first: `DEAD` after a cold start = runtime off for you
too, `cold start attempted` = the shift has none left. Write every change of
it with `scripts/state.py <state> set-header rig "<...>"`. On `RIG DEAD`, read
the rig skill whole and run its procedure ONCE (status first, restart only
what reports down, install the newer build `rig-check` points at before any
rebuild). If the rig is still dead after that: runtime OFF for the rest of
the shift, every visual claim of every remaining task recorded UNVERIFIED
with the verdict text as the reason, the fact in the state file and the
report. **A dead rig parks** every task that has a criterion about a screen
(`prompts/task.md` step 9), so nothing is built on a screen nobody checked; a
runtime that is off by choice (`Runtime: off`) parks nothing. The sim-rig journal says an incident averages 24 minutes with a human
present; unattended, a second attempt is how a night disappears.

## Timeouts

Every runtime command runs under `timeout` (`/opt/homebrew/bin/timeout`):
`timeout 120` for a driver call, `timeout 600` for a build / install / dev
server start - **600 is the ceiling for anything, a driver script of your
own included**: a script that needs more is a loop that should be several
commands with a look at the result between them. One exception: a native
app's `native-build.sh` gets `timeout 1200`, because a cold Xcode build alone
can pass 10 minutes. A command that times out
is reported as such - once. Do not retry a hung command more than once;
treat the second hang as rig down.

## Reaching a screen - one attempt, the config's path, ten minutes

The runtime config (`.simulator-verify/config.md` / `.web-verify/config.md`)
holds the screen map and the paths that were verified by hand. To reach a
screen, follow that path exactly, taps and coordinates included, checking
the screen after every step with the element tree, not with a wait. A path
the config does not document is not attempted: the screen is UNVERIFIED
("no entry point in the config for <screen>"). A documented path that does not land: at most ONE more try
from a fresh app state (kill + relaunch, the path again), then UNVERIFIED
("config path to <screen> failed at step <n>: <what the tree showed>") -
never a third path of your own invention. Ten minutes of wall clock per screen, total, is the cap; the
sim-rig journal's average for one unattended detour is 30.
Use `timeout` directly, never a wrapper script of your own: the permission
matcher strips `timeout`/`env`/`nice` and still sees the real command, but
a script hides it from the deny rules and the guard.

## A reading is evidence only with both controls

For every visual claim (from the AC's `## Verification recipe` when batch-prep
wrote one, else derived from the AC):

1. **Name the channel before looking**: measured delta in points/px, a
   number from the layout log, an element-tree probe, `measure`/`text` output,
   or a screenshot only when the claim is binary presence. "Looks right" is
   not a channel.
2. **Positive control**: reach the screen in the reporter's scenario (their
   kind of data, their steps) or the closest stand-in the config offers, and
   read the channel. Record the actual value.
3. **Negative control**: the same channel on a state where the claim must be
   false - another route/screen, the base-branch build, the element count
   that must differ. A claim without a negative control stays UNVERIFIED
   ("no negative control available: <why>"), never CONFIRMED.
4. **One round of looking that does not settle it escalates to
   instrumentation, never to a second round of looking**: a log line, an
   onLayout print, a probe - inside the budget, stripped before the commit.
5. Record: `OBSERVED: <screen> · <channel> · positive <value> · negative
   <value> · <evidence path>` in the task's `record.md`, under
   `~/.claude/pm/<slug>/.shift/evidence/<task-id>/`, where the screenshots and
   tree dumps go too; the state file gets the verdict in a few words.

Verdicts: CONFIRMED (both controls agree with the claim), REFUTED (the
positive control contradicts it - reopen the build step for that point),
UNVERIFIED (could not reach, rig down, no negative control - with the reason).

## Screenshots for the user

The user was away and wants to SEE the run in the morning. Copy a screenshot
to their folder at every runtime step that shows something: before and after
a change, the state behind every verdict (REFUTED too), an error, an odd
screen:

`scripts/shot.sh <state-file> <ticket-key> <what-it-shows> <image>`

- `<what-it-shows>` is a few plain words (`home-landscape-after-fix`), and the
  key is the ticket's, the pm id only when there is no ticket.
- It is a copy for a person. The evidence stays under `.shift/evidence/`, and a
  screenshot alone still proves no claim (the controls above do).
- Never a screen with a visible password, token or code.
- The folder lives in the project's pm directory, outside every repo, and is
  never committed. The task links to it (`prompts/task.md` step 8). A task without a screen
  needs none; `shots: off` makes the script do nothing.

## When the rig lied

A reading that later proves false (the negative control matches the
positive, a screenshot of the wrong tree, a stale bundle): `pm_journal_add`
on the project's runtime journal - `pm_journal_list` shows the declared
names: `sim-rig` for the iOS simulator or an iPhone, `android-rig` for an
Android emulator or phone (a project that declares none yet takes it in
`sim-rig`, with the tag `android`), `web-rig` for the browser - with `symptom`, `false_conclusion`, `cause`,
`cost_min`, tag `false-reading`, `fix` empty. This is the only feedback the
next shift gets.

## Side effects

Records created on the dev account, fixtures on the simulator, contacts or
appointments added: list each in the state file under `## Cleanup` as
"deleted" or "left in place, delete if not needed". At the end of the shift
leave the runtime as the report says: which sim booted, which Metro / dev
server running on which port, which checkout it serves.
