# Closing the shift

## 1. Leave things in a known state

- Checkout: `git status` clean, on the base branch (in a pm worktree slot:
  detached at `origin/<base>`, never on a branch), `git worktree list` shows
  nothing you added. Every task branch exists locally (and on origin when
  `--push`).
- Runtime: stop nothing that was running when the shift began; stop what you
  started only if the config says it is throwaway. Either way the report
  names the state left behind.
- State file: every queued task has a final `## Progress` line (for a task
  never started: `<id> · untouched: <reason>`; the clock ended the shift:
  `untouched: max-hours`). `## Status` is left alone: `shift-close.sh` writes it.
- The shift ends before its queue does (`--max-hours`, `--max-tasks`, a stop by
  the user): note one incident for it unless it is noted already, kind `stall`,
  id `shift` (form: 1b).
- Tracker Log (or each task's, for an id list): `solo <shift-id>
  closed <ts>: <n> done, <m> parked, <k> untouched; report <path>;
  screenshots <n> in <folder>`. With at least one screenshot the tracker also
  gets the link `screenshots: <folder>`.
- **Every task gets its `task-end` line BEFORE the close.** `scripts/note.sh
  <state> task-end <id> <done|parked> <one line>` for each id that has a
  `task-start` - including the one the budget or the queue cut short.
  `shift-close.sh` refuses to close while any id is still open (it prints
  `open task: <id>` and keeps the marker); `--force` closes anyway and writes
  the missing lines itself as `parked shift-close --force`, which is the
  worse record of the two.
- The guard marker stays until the very end: `scripts/shift-close.sh <shift-id>` is the
  LAST command of the shift, after the report is written and printed (only the
  message of section 5 follows it; a launch shift follows the order of
  `prompts/loop.md` section H instead). It
  writes the shift's incidents to the `solo` journal (section 1b) and appends
  the compactions and guard blocks counted in the transcripts to
  `## Compactions noticed` on its way out, so that section is never empty - the
  retro reads it against the ones the shift itself noticed.

## 1b. Journal the shift's incidents

Incidents were noted when they happened. `scripts/shift-close.sh` turns the notes
into entries of the project's `solo` journal and adds the guard's blocks. A
session that died was noted by the scripts at the resume. Nothing else is
found for you. So here, before the report:

1. Run `scripts/incidents.py <state-file>` and read its output: it prints what
   the close will write, and writes nothing. A `malformed` line names its file
   and line: note the incident again in the right format; the bad line stays
   and keeps being reported.
2. An incident you know of that is not in the list (a lost worker, a budget
   overrun, a hang): note it now, typed exactly as below (no interpreter in
   front, nothing indented: only in that form does the guard take the text as
   data), with `shift` as the task
   id when it belongs to none (kinds: `prompts/task.md` step 1). Events
   only: cost and time per task belong in report section 4. Rig incidents go
   to the rig journal (`prompts/runtime.md`), never here.

```
scripts/note.sh <state> incident <id> <kind> <minutes lost> <<'EOF'
symptom: <what it looked like before the cause was known>
assumed: <what was wrongly concluded; else no such line>
cause: <only when verified; else no such line>
EOF
```

Write no entry by hand. "declares no `solo` journal" = one line in the report.
`fix` stays empty: it is a later change to this skill, recorded by a later
entry that `resolves` this one.

## 2. The report file

Write two files in `~/.claude/pm/<slug>/.shift/`:
`<YYYY-MM-DD>-<shift-id>-report.md` (sections 1-3 and the TL;DR) and
`<YYYY-MM-DD>-<shift-id>-details.md` (section 4). With `--digest` (always on
for now, section 4) the chat gets neither: it gets the end-of-work answer
of section 4 below. Without it, print the report in the chat, never the
details. In Polish (the user's language). Fixed order; the
reader launched this hours ago and does not remember what the tasks were
about - they will read section 1 and the TL;DR, maybe section 2, and must be
able to act on those alone. A queue of six tasks produced a 2700-word report
nobody could read; **the report file stays under 600 words**, the details
file has no limit.

**The Polish literals below are a parsing contract, not prose.** pm-cli's
cockpit (`internal/storage/solo_report.go`) splits the report on them: the
four section headings (it matches "Co z taskami", "Decyzje", "Sprzątanie",
"Szczegóły"), the `Bug:` / `Stan:` / `Sprawdzone:` / `Przed PR-em:` labels,
the verdict words after `Stan:` (naprawione / zrobione = fixed / done,
częściowo = partial, nie naprawione / nie zrobione = not fixed / not done)
and "nie ruszone" (untouched). Write them verbatim; a translated heading or
label drops that part from the cockpit.

### 1. Co z taskami

Per task, in queue order, FOUR things and nothing else:

- **the heading** - the external ticket key (or the pm id when there is none)
  and the problem as the user experiences it, in plain words: which screen,
  what they do, what they see. From the Spec's `## Bug as the user sees it`
  when it exists; for a feature, what the user could not do before.
- `Stan:` **naprawione** / **częściowo** / **nie naprawione** (feature:
  **zrobione** / **częściowo** / **nie zrobione**), then one sentence of what
  now happens on that screen. "Częściowo" names what still misbehaves.
- `Sprawdzone:` ONE sentence: where and how, and whether it was the
  REPORTER'S OWN scenario (their device, data, steps) or a stand-in - and
  when a stand-in, what the human can do to close the gap. Runtime off or rig
  down: say so here in plain words ("not checked on the simulator, because ...").
  No numbers, no paths, no quoted gate block - those are section 4's.
- `Przed PR-em:` what still stands between this branch and a PR, each with
  its reason, or "nic" (nothing). Decisions for the human go here as the choice - and
  for a task that came in as a link, the criteria the shift derived itself
  ("criteria derived from the ticket, not given by the reporter: ...")
  so the user can strike one before the PR.

A task's paragraph stays under about 80 words. **Everything section 4 carries
is NOT repeated here**: shas, commits, gate numbers, the gate block, runtime
verdicts with their channel and evidence path, the reviewer's findings and
their fate, minutes. 24% of a shift's cost went on step 0 and the close - a
report that re-tells the details file is a second pass over the same material
for no reader.

A task the state file marks `REVIEW-MISSING` is never **naprawione** /
**zrobione** - **częściowo** at best, with the missing review named in
`Przed PR-em:`.

Banned in this section: sub, claim, channel, CONFIRMED, REFUTED,
UNVERIFIED, worker, agent, reviewer, gate, shift, session, compaction; enum
values or literals from the code; file paths and line numbers; test counts;
commit hashes. All of that lives in section 4. A line that needs the Spec to
be understood is a defect - rewrite it.

Untouched tasks (budget tripped, queue cut, a dependency that did not land)
get one line each: "nie ruszone, bo ..." (untouched, because ...). For a stacked task `Przed PR-em:`
names the branch (or PR) it sits on and that it merges AFTER it - in plain
words ("merge after X, the PR targets branch X, not development").

### 2. Decyzje podjęte za Ciebie

A table, one row per fork, one short sentence per cell, readable without the
session:

| Chosen | Rejected | Why |
|---|---|---|

Parks (why a task was left at "częściowo") are rows too. Product and UX calls
the tasks left open belong here: the run takes them and the user reviews them
afterwards - they are not a reason to stop. "Brak" when none.

### 3. Sprzątanie i stan runtime

Every side effect on shared data or devices ("deleted" / "left in place,
delete if not needed"), then the runtime and checkout state left behind (which
sim/dev server, which port, which branch is checked out). Omit only when there
was nothing. With `shots:` on, one line with the folder and the number of
screenshots (`scripts/shot.sh --count <state-file>`).

### 4. Szczegóły techniczne - osobny plik

In the details file, not the report; the report carries one line naming its
path. **This section is the ONLY place these fields appear** - section 1
names none of them. Per task: branch and head sha, commits (hash + one line),
gate numbers AND the verbatim gate block `record.md` holds (step 5 of
`prompts/task.md` put it there), runtime verdicts with the channel and
evidence path, the reviewer's findings and their fate, minutes spent, and for
a stacked task its parent branch.
Then the shift totals: tasks done / parked / untouched, wall clock,
compactions and guard blocks - what `scripts/shift_counts.py <state-file>`
prints from the transcripts, beside the compactions the state file noticed (a
shift noted 1 of 7) -,
the rig state per pass - and, when any task was
stacked, the merge order (parent first, one line: `A -> B -> C`), and the
`window:` and `budget:` lines of the state header as they were (the retro
reads the cost against them). This is the section the old acceptance report
consisted of; still wanted, in its own file.

**The details are a COPY, not new writing.** Every field above is already in
the state file (`## Progress` and the Log lines of that task) or in the task's
`record.md` - assemble them in ONE pass over the two. Do not re-read the transcript, do not re-run anything, do
not reconstruct what happened from memory. The report stays under 600 words;
the details have no limit, because nothing in them is written twice.

### TL;DR

LAST, always, 2-4 full sentences that stand alone: what got done, what did
not and why, the single next action expected from the user (usually: open or
review these PRs, pick the ticket numbers).

## 3. Before sending

Read section 1 once as the returning user. Any line that needs the Spec, the
Log or the code to be understood goes back to be rewritten in the user's
words - not footnoted.

## 4. The chat answer

`--digest` only, and that is hardcoded ON for now: every shift behaves as if
it was given (the user's decision, 2026-11-21; the flag exists so it can become
selective later). After the report and details files
exist, read `../../session-digest/SKILL.md` and follow it in this session,
for this session (inline - never through the Skill tool, which runs it in the
background). It writes `digest.md` and
`phone-plan.md` next to the evidence (or extends the feature's existing plan,
as the format says) and returns the chat answer in the
shared format (`../../session-digest/reference/format.md`). Print that answer,
then run `scripts/shift-close.sh` (section 1) and section 5. A launch shift
does NOT print it here: `prompts/loop.md` section H says when its one chat
answer goes out, and it has no section 5. The report file above stays as it
is: it is the cockpit's parsing contract, not the user's reading.

## 5. Report back to the session that does the acceptance

The last action of the shift, once `shift-close.sh` printed that the run is
closed:

1. `scripts/report_to.py resolve <state-file>`. `skip: ...` = no message;
   `scripts/note.sh <state-file> report-back skipped: <reason>`, and when a
   session was named but is not running, one line in the chat says so. Never
   pick another session instead.
2. `send: <name>`: load the tools with ToolSearch `select:SendMessage` and
   check with `ListAgents` that the name is listed. Two rows with that name:
   take the one whose Tern tab / cwd the script printed and add its ` [ref]`. Not
   listed: treat it as a skip.
3. ONE `SendMessage`, in the user's language, first line a complete sentence
   (its human sees only that line as a preview). Contents:
   - tracker id, project, and that the shift is closed;
   - per task one line: ticket key, done / parked + reason / untouched, branch
     and head sha, gate result, what stayed UNVERIFIED;
   - absolute paths: the report file, the details file, the evidence folders,
     the screenshot folder with its count;
   - the state left behind: checkout, simulator / emulator / dev server, ports;
   - what is left for the user;
   - `Acceptance procedure: <absolute path of this skill>/prompts/acceptance.md`.
   No secret values, and no request to do something that was blocked here.
4. `scripts/note.sh <state-file> report-back sent to <name>`, then end. Do not
   wait for an answer. A failed send is noted the same way and said in the chat.
