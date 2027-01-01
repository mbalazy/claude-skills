---
name: reviewing-runs
argument-hint: "[latest | <session id or name> | <run folder>] [--project <slug>]"
description: Reviews how a finished run went, from its record and its transcripts - an orchestrated run (the session planned, subagents worked) or a plain session. Computes time, agents, tokens, compactions, review rounds, messages that crossed, and what was noted while it ran, answers a fixed set of questions from those numbers, and proposes changes to the skill, its templates or the user's rules; changes nothing without the user's ack. Use when the user says "/reviewing-runs", "sprawdź run", "jak poszła orkiestracja", "retro orkiestratora", "retro sesji", "review the run", "how did the run go", or asks what to improve after an orchestrated run. Not for what a session produced (session-digest), for a solo shift (solo-retro) or for executor runs (executor-retro).
---

# Reviewing Runs

How a run went, not what it delivered. Numbers first, judgement second,
changes only with the user's ack.

`<skill>` is this skill's own directory (the "Base directory for this skill"
line).

## Step 1: The numbers

```
python3 <skill>/scripts/review_numbers.py [latest | <session id or name> | <run folder>] [--project <slug>]
```

No argument from the user = `latest`. The script finds the run, decides what
kind it is and says so in its first line. Say which run you review (topic,
date, session) before anything else: `latest` may not be the one the user
means. Exit 2 = nothing found: say it, and do not rebuild the numbers by
reading transcripts.

`--json` holds everything, `--last-message` prints the final report of the run.

Three words in the output are not zero and are never reported as zero:
"unknown" (the source is gone), "not recorded" (only a note could tell, and
nobody made one), "no done noted".

## Step 2: The file for the kind of run

| First line says | Read and follow |
|---|---|
| orchestrated run, recorded / not recorded | `modes/orchestrated.md` |
| plain session | `modes/session.md` |

<!-- More kinds of run go here, one row and one file in modes/ each: a solo
shift, an executor run. Until then: -->

A solo shift goes to the skill `solo-retro`, executor runs to `executor-retro`.

## Rules for every kind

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

## Out of scope

The code or documents the run produced, re-running anything, closing tasks.
