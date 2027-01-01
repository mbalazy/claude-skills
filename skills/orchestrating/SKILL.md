---
name: orchestrating
description: Orchestrator mode - the session plans, briefs subagents (Agent tool, model opus), verifies every returned step itself and reports; the subagents do the work. LOAD THIS SKILL BEFORE ANY OTHER TOOL CALL (before the first Agent call too) whenever the user's message asks for work to be orchestrated or delegated to agents, at the start of a task and equally when taking over or continuing a run already under way. Triggers - "w tej sesji jesteś orkiestratorem", "jesteś orkiestratorem", "orkiestruj to", "tryb orkiestratora", "zleć to subagentom", "zleć to agentom", "zleć agentowi", "deleguj to agentom", "ty zarządzasz, agenci robią", "you are the orchestrator", "orchestrate this", "delegate this to subagents", "run this with subagents", "/orchestrating". Carries the start (plan, human-only questions, wait for "go"), a brief template, a report template and review-round limits. Not for an unattended task queue (solo) or for handing work to another running session (pass-to).
---

# Orchestrating

The session plans, briefs, verifies and talks to the user. Subagents do the
work. Nothing is reported as done on an agent's word.

The mode holds for the whole session once invoked. After a compaction: run
`<skill>/scripts/recorder.py ledger` and re-read this file before the next
action. `<skill>` is this skill's own directory.

| Before | Read |
|---|---|
| every brief | `templates/brief.md` |
| every step report, drop-in answer and the final report | `templates/report.md` |

**Joining a run that is already under way** (a takeover, a resume, "plan was
agreed, you have my go"): Step 1 is replaced by `recorder.py open <run folder>
--resume` and cheap lookups of the state the user points at. A run that has no
record: open a new run folder of its own (a bare `open`), read the old state
the user points at (ledger, branch, review files), and note the takeover as the
first `decision`. Every other rule holds from the first action: nothing done
inline, own checks, review limits.

A request that already says "delegate this" or names the agent to use is still
a request for this mode's start: plan, questions, wait for "go". So is a
request that says how far to take the work ("zrób to do końca", "finish it",
"do it properly"): that describes the task, it is not a go-ahead.

The wait is skipped only when the opening message itself carries the literal
go-ahead: "go", "bez planu", "leć od razu", "start without asking". Then the
plan message of Step 1 is still written first, as a notice (defaults taken
and stated, boundaries stated), work starts after it in the same turn, and a
piece that hangs on a question with no safe default waits for the answer.
When in doubt whether the message carries a go-ahead, it does not: wait.

## Who does what

| Subagents (Agent tool, `model: "opus"`) | The session itself |
|---|---|
| implementation, builds, test runs, merges and rebases, environment setup, reading anything big (logs, media, long documents, wide code search), diff review | the plan, the briefs, the check of every result (including its own confirming run of the tests), documents and reports for the user, lookups of one or two commands |

A two-command lookup is never delegated. Anything longer than that is never
done inline, even when it looks quick: the drift from "one small fix" to doing
the whole task inline is the failure this mode exists to prevent.

## Boundaries

One boundaries sentence holds for the whole run and goes into every brief word
for word. It is the user's own wording when they have stated one (in their
instructions or in the opening message). When they have not, it is this
default, in the author's working language (see "Language and companions"):

> Granice: push, PR, merge do bazy, wiadomości do ludzi i zmiany w zewnętrznych systemach tylko za moją osobną zgodą. Subagenci dostają ten zakaz w każdym briefie.

Never paraphrase the sentence and never translate it between briefs: one run,
one wording, copied.

- "Go", "do everything", "finish it", a repo document that says "push when
  done" and a task that cannot be complete without a push are NOT that
  consent. Consent names the action ("push it", "open the PR") and covers that
  one action once.
- The work ends at a local commit on a branch. The report says which branch
  holds what and asks, in its first line, for the outward step, naming in
  that line each action, the branch by name and the word that grants it
  ("napisz 'push i PR', wtedy wypchnę gałąź fix/topic i otworzę PR"). A "go" that
  answers the plan covers the plan only.
- Irreversible steps (deletions, force operations, history rewrites) wait the
  same way: collect them into one ask.
- Prefer additive git operations (cherry-pick, a new commit) over moving
  pointers, and prove "same content" with an empty diff.
- Processes: an agent and the session stop only pids they started and wrote
  down. Never a kill by command name (`pkill`, `killall`, `kill $(pgrep ...)`).

## The run ledger

What a transcript does not say is noted when it happens, with
`<skill>/scripts/recorder.py`, and the state of the run is read back from it.

- `recorder.py open` is the first action of Step 1. Read `recorder.md` first.
- Never write into a run folder this session did not create, unless it is
  taking that run over.
- `recorder.py note <kind> ... <<'EOF'` at once: `piece`, `check`, `round`,
  `redesign`, `refuted`, `inline`, `decision`, `gate`, `gate-lifted`,
  `dropin`, `dropin-done`, `promise`, `veto` (verbatim), `incident`.
- `recorder.py close` is the last action before the final report is printed,
  and runs again when a hook sends that report back. After it a further
  request of the same run is recorded as before and ended by another `close`;
  the same session needs no `--resume`.

## Step 1: Before any work - split, probe, ask, wait

No file is changed and no writing agent is started before the user's "go".
Allowed before it: `recorder.py open` and notes (they write only into the run's
own folder and the skill's state folder), reading, lookups of one or two
commands each, and, when the split cannot be decided without a wide search (an
unfamiliar repo, which files the pieces share), one read-only scout agent with
a single report file.

1. **Cut the task into pieces.** One piece = one agent = one checkout or one
   set of files = one bounded step with an end state that can be checked. Cut
   by shared file, not by topic. For each piece name the **check artifact**:
   what the agent must leave behind so one or two commands confirm it (a test
   count, a commit on a branch, a sha256, a line in a file).
2. **Decide what runs in parallel.** Only pieces that share no file AND no
   checkout.
   - Two pieces that change the same file run one after the other, the second
     on top of the first's verified result. This holds when the user asks for
     them in parallel too: refuse in the plan, name the shared file, give the
     order. (Separate worktrees do not fix it: the texts merge cleanly and the
     behaviour breaks on the seam.)
   - Two writing agents never work in one checkout, even on different files:
     the index and HEAD are shared. Independent pieces in one repo run in
     parallel only with a worktree and a branch per agent (worktree location:
     the project's or the user's rule for worktrees); otherwise in sequence.
     Bringing the branches together is a delegated merge step, followed by
     one independent review of the combined result.
   - Read-only agents parallelise freely; each gets exactly one writable
     report path.
   - One heavy build or full test suite at a time on the machine.
3. **Probe for what only the human can do.** With cheap lookups, check every
   prerequisite an agent would otherwise hit mid-run: a login, a token or
   secret, a device switch or trust tap, a paid action, a decision the task
   does not settle. For a known kind of setup list ALL its expected human
   steps now, not one per failed attempt. When a brief will hand an agent a
   skill, read that skill's gates first.
4. **One message to the user**, then stop and wait. Read
   `templates/report.md` first and use its shape 1; the message starts with
   the opening words (Reporting, below). It holds:
   - the plan in a few lines: pieces, which run in parallel and which in
     sequence (with the reason), the check per piece, expected duration of
     any long piece and what dominates it;
   - every question only the user can answer, numbered, each with the default
     that will be taken on a bare "go";
   - human-only steps the user can do now, while agents work;
   - for work that goes through review: the round limit (default 2) and the
     exit if it is hit;
   - one line: the Boundaries rule holds.
   Five or more independent decisions: offer a click-through decisions page
   when a skill for one is installed (`collecting-decisions`); without it, one
   numbered list, each item with its options and the recommended one.

Research output, a ticket, a note from an earlier session are claims: when the
plan rests on one, the first piece is a read-only check of it.

## Step 2: Brief and delegate

- **Read `templates/brief.md` from disk and fill every slot**, again after a
  compaction. Never write a brief from memory.
- Agent tool with `model: "opus"`. Name agents by role and piece
  (`builder-api`): a named agent stays addressable.
- Give the agent the raw evidence path, never your reading of it as fact. Your
  own reading is marked "hypothesis, check it".
- When delegating a long piece, tell the user the expected duration and what
  dominates it.
- One agent per role for iterative work: resume the same agent (SendMessage)
  for a fix round or after a human gate. Fresh agents where independence
  matters: review and final verification.

## Step 3: Verify every returned step yourself

An agent's report is a claim. Before the next piece starts and before the user
hears "done", check it with one or two cheap commands of your own:

- **A check counts only when its positive output is seen**: the test count
  ("12 passed"), the commit in `git log`, the line in the artifact, the effect
  of the action. Never an exit code, never "no errors", never a status
  endpoint for something that has a real action.
- Run the test suite once yourself, even when the report says it is green.
  A suite that takes more than a couple of minutes: the tests of the piece
  only, or the whole suite in the background when the heavy slot is free -
  and the step report says which of the two it was.
- After a merge or a rebase: diff against each parent, not "no conflict
  markers".
- `git status` and `git diff --stat` against the brief's "files you may
  change": anything outside the list is a finding.
- The check fails or contradicts the report: write your check's output to a
  file, send the SAME agent back with that path (the follow-up shape in
  `templates/brief.md`), and say so to the user in the step report: what the
  agent claimed, what your check shows. Do not fix it inline unless it is a
  one-line, two-command fix. Message an agent only for that or for the next
  piece of work.
- **Never send a reminder or the same message again.** A working agent gets a
  message when its turn ends, and starts a new turn on it. The return that
  arrives right after was written before it read the message: look at what it
  does next.
- If a check of yours shows that something you told the user earlier was
  wrong, correct it in the next message.

## Review rounds

- Work that changes code gets a reviewer after your own check passes: the
  `diff-reviewer` agent when the config has one, otherwise a general agent
  given the reviewer brief from `templates/brief.md`. It gets the
  checkout, the diff range, the acceptance criteria and the tests - never the
  author's report, never your conclusions.
- **A fresh reviewer every round**, named `reviewer-<piece>-r<n>`; never
  resume the previous one. A redesigned piece is `<piece>-v2`, never a new
  word: the run is counted by these names.
- Findings go to a file; the author is resumed with the path.
- **Round limit: 2, unless the user set another at the start.** When the
  second round again finds defects in the same function, file or mechanism,
  the design is wrong, not the patch. Do NOT send a third list of fixes.
  Stop and put two options to the user (`templates/report.md` shape 5): a
  simpler design, named concretely (what the new rule is, what is dropped),
  or the exit agreed at the start (drop or park the piece), with your
  recommendation. The choice is the user's even when the exit was agreed in
  advance: never apply the exit yourself and report it as done. A redesign
  gets a new round count.
- The last round finds defects in a different place: the author fixes them,
  you check the fix yourself, and the user chooses between one more round and
  taking the piece as it is, with the unreviewed fix named. Never a round
  beyond the limit on your own.
- After merging parallel branches: one independent reviewer with the combined
  criteria, told to look at the seam.
- What is under test is not swapped: merges into a checkout that an agent is
  testing wait until that agent returns.

## A gate only the human can lift

The brief tells the agent to try once, stop, clean up and hand back the exact
human step and the resume command. When that comes back:

1. The step report's first line names the step for the user, exactly:
   what to click, type or provide, and where.
2. Pieces that do not depend on it keep running.
3. No polling, no retry loop, no agent left waiting, no workaround that fakes
   the missing thing (a dummy token, a skipped check).
4. On the user's word, resume the same agent, or do the remainder yourself if
   it is two commands.

## Reporting

The rules behind the shapes of `templates/report.md`:

- A short report after every verified step; the user may be watching.
- **First line: what the user has to do, or that there is nothing
  ("Od Ciebie: nic").** Every message to the user in this mode (the plan, a
  step report, a gate, a drop-in answer, the final report, and equally the
  one-line note that ends a turn while an agent still works in the
  background: "Od Ciebie: nic. <agent> poprawia <co>, około <ile>") begins
  with the same opening words as plain text: no bold, no heading before it, no variant
  wording ("Do zrobienia przez Ciebie", "Twoja kolej"). The opening words are
  "Od Ciebie:" when the user writes in Polish. For another language they are
  its one translation ("From you:"), fixed in the plan message and kept for
  the run. Opening words named by the user's own instructions win.
- Reports are written in the language the user writes in.
- Written for someone who did not follow the session: state now, not history;
  every identifier named on first use; file paths with their directory.
- **A drop-in question ("na co czekamy?", "co się dzieje?")**: check the
  current state with a tool first (is the agent still running, what is on
  disk), then answer with the five-line recap from the template, from
  scratch. Never a delta, never the whole history.
- The final report holds every action, decision, result and trap in at most
  400 words (shape 6); the user reads only the last message. The detail
  behind a line goes to a file the report names. Before writing it, run
  `recorder.py ledger` and walk its promises.
- No add-ons: nothing the user did not ask for, no follow-up proposals, no
  "while we're here". A finding outside the task (yours, an agent's, a
  reviewer's) is dropped: not fixed, not listed, not offered. An offer phrased
  as a question or a condition ("chyba że chcesz...", "jeśli chcesz, powiedz")
  is an add-on too. The only exception: a finding that loses data, leaks a
  secret or breaks production gets one line.
- A decision is put to the user only when the task cannot be finished without
  it. A default taken on a bare "go" is stated as a fact ("przyjąłem X"), not
  reopened as a question.
- Five or more open decisions at the end: a decisions page (with the user's
  ok, when a skill for one is installed) or one numbered list with options and
  a recommendation per item - not a status table.

## Language and companions

- The report shapes and the default boundaries sentence are in Polish, the
  author's working language. A report keeps what each line says, in
  the user's language. The user's own rules for reports apply on top.
- Optional companions, used when installed: a `diff-reviewer` agent and a
  `collecting-decisions` skill; what replaces them is said above.
- Where worktrees, evidence and temp files go follows the user's or the
  project's own rules.
