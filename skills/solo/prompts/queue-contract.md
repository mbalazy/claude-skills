# What a queue must satisfy for solo to run it

For whoever writes a queue: what the runner reads, decides by itself and refuses. A
shift runs with nobody to ask, and a worker sees ONE sub and nothing of the
conversation it came from.

## What the runner reads

pm finds a section by its exact `## ` heading, level two, any letter case: a
renamed, merged or demoted heading reads as missing.

| In a sub | Who uses it, for what |
|---|---|
| `## Description`, `## Context` | the worker's cold start |
| `## Bug as the user sees it` | the task's heading in the report and the `Bug:` line of its brief: one plain sentence |
| `## Reporter's scenario` | the positive control of the runtime pass; `Sprawdzone:` says whether it was this scenario or a stand-in |
| `## Decided approach` | read with the whole Spec; an approval the repo demands belongs here |
| `## Acceptance Criteria` | the scope, the decision whether a runtime pass is needed, the reviewer's yardstick |
| `## Verification recipe` | the gate proof (the PACKAGES the gate must touch, by name) and both controls of each screen claim |
| `## Open Questions` | read with the whole Spec; what it leaves open is "Decided without you" below |
| `## Next Steps` | read with the whole Spec |

- **Fields:** `status` (`todo` and `doing` run, `waiting` once its `waiting_for` is
  empty; a sub in any other is skipped and named in the report), `order`, `depends_on`, `branch`, `links`, `model` (a
  worker of `/solo launch` runs on it, else on `--model`, else on opus; `/solo
  <queue>` runs on the session's own).
  The title starts with the ticket key: the report names the task by it.
- **Links:** the worker reads a live ticket (Linear, Jira) with its comments,
  and it beats every local copy. Any other live page is read only where the sub
  says so, hence the pinned copies.
- **The gate** is `executor.verify` of `pm executor show <project>`, else the
  repo's own full check. A sub that needs more names the command.
- **In the tracker's Spec**, at the start of a line: `shots: <dir> | off` and
  `report-to: <id> <name> | off` (`/solo <queue>` only). In its `## Context`:
  `DECIDED: runtime <--web|--sim|--no-runtime>, <who>, <date>` and
  `DECIDED: base <branch>, <who>, <date>`, each alone on its line. They hold
  when the command gives no such flag, and win over pm's profile.
- The brief is overwritten with the runner's four lines and each run adds its
  `record.md`. What must survive belongs in the Spec.

## Order and branches

- Subs run one at a time by `order`, each after every id its `depends_on` names. `depends_on`, not `order`, decides the branch: the sub forks from the
  head of its dependency's branch, a sub without it from `origin/<base>`.
  Several dependencies: from the first one in queue order, the others merged in.
- A dependency that ends parked, red or untouched leaves its dependents
  untouched, so a false one costs real work. Outside the queue it counts when its
  branch is in the base, whatever its status, or when its branch exists with a
  green outcome in its brief or Log;
  `depends_on override: <id> counts as satisfied (user, <date>)` at the start
  of a line in the sub's Spec counts regardless. A cycle or an unknown id
  leaves the sub untouched.
- A `branch` that already has commits is continued, never forked again.
- Delivery: no flag = local branches; `--push` = each branch pushed; `--pr` =
  one draft PR PER TASK, a stacked one against its dependency's branch. One
  PR for the whole queue is the user's own step after the shift.

## Budget

- **Per task:** `budget: <minutes>` at the start of a line in the sub's Spec (for
  less), else the shift's `--budget <minutes>`, else 120 (a queue of
  one: the shift minus 30). A script keeps the clock. At zero the worker
  notes what ate them, commits what is green and PARKS the task, next step in its
  brief; found over only after the review, a green task finishes.
- **Per shift:** 4 hours unless `--max-hours`; tasks it did not reach stay
  untouched.

Nothing extends either from inside, so one task = one result that fits. A list of remarks = one task per remark.

## Runtime

- On when the project declares a runtime skill, off with `--no-runtime`, and in
  `/solo <queue>` also when `pm executor doctor` fails on the handoff block. A
  project's first shift for which nobody chose it runs with it off and stops
  after two tasks. The worker needs a pass only for a claim about what a screen shows or how a
  control reacts.
- A claim is CONFIRMED only with a positive AND a negative control read through
  a named channel (measured value, element tree, text; a screenshot only for
  presence). Anything else is UNVERIFIED with the reason: runtime off,
  no negative control, screen not reached. That does not park the task; the
  user checks it by hand.
- **A dead rig parks.** With the runtime on and the rig down, a task with a
  criterion about a screen ends PARKED, and its dependents stay untouched. One
  cold start per shift is tried; after it the rig stays down for every later task.
- A screen is reached only by a path the runtime config documents
  (`.web-verify/config.md`, `.simulator-verify/config.md`), at most ten
  minutes. No path there = UNVERIFIED.

## Decided without you

A product question the sub leaves open never stops the run: the simplest
reversible reading is taken and listed in `Przed PR-em:`. A missing outside thing
(credentials, a device, somebody's API) parks, so such a sub is `waiting`
before the start, with `waiting_for`. What else parks: the budget, a red gate, a
dead rig, a wide merge conflict with the base, a review that failed twice, a lost worker.

## Never in a sub

A demand to push, open a PR, merge, rebase, set `done`, create tasks, write to
Jira / Linear / Slack or message a person. The guard hook blocks what the
run's flags do not allow, whatever the sub says, and the worker burns its
budget on it or parks. Delivery is a flag of the run, never a line of a task.
