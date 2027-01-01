---
name: reviewing-runs
argument-hint: "[latest | <session id or name> | <run folder> | <solo state file> | <executor task>] [--project <slug>]"
description: Reviews how a finished run of any kind went, from its record and its transcripts - finds the run and tells its kind - an orchestrated run (the session planned, subagents worked), a solo shift, an executor run or a plain session. Hands a solo shift and an executor run over to the texts of solo-retro and executor-retro; for the others computes time, agents, tokens, compactions, review rounds, messages that crossed, and what was noted while it ran, answers a fixed set of questions from those numbers, and proposes changes to the skill, its templates or the user's rules; changes nothing without the user's ack. Use when the user says "/reviewing-runs", "sprawdź run", "jak poszedł run", "retro", "jak poszła orkiestracja", "retro orkiestratora", "retro sesji", "review the run", "how did the run go", or asks what to improve after an orchestrated run. Not for what a session produced (session-digest).
---

# Reviewing Runs

How a run went, not what it delivered. Numbers first, judgement second,
changes only with the user's ack.

`<skill>` is this skill's own directory (the "Base directory for this skill"
line).

## Step 1: Which run

```
python3 <skill>/scripts/find_run.py [--project <slug>] [<what the user named>]
```

One line per run: start, kind, topic, the file to follow, the argument to pass
on. The kind is decided there, from what is on disk. Never decide it yourself.

- One run: read the file its line names and follow it, with that argument.
- Several kinds in one session (a solo shift started inside an orchestrated
  one): name both, ask which, and recommend the one the output recommends.
- The user named no run: the newest of each kind is listed. Show the lines, ask
  which one, and stop. `latest` is for a user who says "the last one".
- Exit 2: nothing found. Say it with the lines that are there, and stop.

Say which run you review (topic, date, session) before anything else.

| Kind | File |
|---|---|
| solo shift | `modes/solo.md` |
| executor run | `modes/executor.md` |
| orchestrated run, recorded / not recorded | `modes/orchestrated.md` |
| plain session | `modes/session.md` |

A solo shift and an executor run leave this skill here: the steps, the rules and
the answer are those of the text the file names. `/solo-retro` and
`/executor-retro` still work and lead to the same texts.

## Step 2: The numbers of an orchestrated run or a plain session

```
python3 <skill>/scripts/review_numbers.py [latest | <session id or name> | <run folder>] [--project <slug>]
```

Give it the argument from Step 1, then answer the questions of the mode's file.
Never rebuild the numbers by reading transcripts.

`--json` holds everything, `--last-message` prints the final report of the run.

Three words in the output are not zero and are never reported as zero:
"unknown" (the source is gone), "not recorded" (only a note could tell, and
nobody made one), "no done noted".

## Rules for these two kinds

- Every answer names the number or the note it rests on. No number and no
  note: the answer is "not known", never a guess from memory, and never from
  the conversation you happen to be in.
- Open a transcript only around one moment the numbers point at, with a script
  that prints the few records you need. Never read one whole.
- One run gives observations, not statistics. Say so, and do not propose a new
  rule from one occurrence unless it cost the user something they can name.
- What the numbers cannot tell (they are approximate where the script's own
  text says so) is said in the answer, not smoothed over.
- Recommendations are proposals. Nothing is edited, journaled or resolved
  before the user's ack.

## Answer

In the user's language, following their own rules for reports:

1. What the user has to decide, or that there is nothing.
2. Which run, and its numbers in three lines at most.
3. The answers to the mode's questions, one or two lines each, with evidence.
4. The proposals: the change, the file it goes to, the evidence, what it costs.

## What is still open across the methods

```
python3 <skill>/scripts/open_overview.py solo <journal of the recorder>
```

One line per journal: open entries and the oldest date. The recorder's journal
is named in `config.json` of its folder (`$ORCHESTRATING_DIR`, else
`~/.claude/orchestrating`). The executor keeps a run history and no journal of
problems: nothing of it can be open there. The entries themselves:
`python3 <skill>/scripts/open_entries.py <journal> --list`.

## Out of scope

The code or documents the run produced, re-running anything, closing tasks.
