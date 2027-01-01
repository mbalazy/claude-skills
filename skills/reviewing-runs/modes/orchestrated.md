# An orchestrated run

`<orchestrating>` is the directory `orchestrating` next to this skill:
`<skill>/../orchestrating`. Its `SKILL.md` is the procedure the run is measured
against: read it before the questions.

## Before the questions

- "open since its last event" in the output: the session did not close the run
  after it. That is the first finding; the numbers reach to that event. Never
  close it yourself, not as a fix and not as a proposal: a close is an event of
  the run and moves its end to now. The output carries the command for a user
  who asks for it.
- "a close is running": its numbers are on their way. Run the script again when
  it is done, before you draw a conclusion.
- "after the last close: <n> event(s)": the numbers are those of that close and
  hold none of the events listed there.
- "of which <n> in the journal": read from the journal itself. "not known" means
  that it could not be read, not that the incidents are missing there.
- "joined at": more than one session held the run. A later one is counted from
  the moment the line names.
- "includes idle time": the run has gaps over 6 hours, or was closed more than
  once. Say it next to every time and token number you quote.
- "run.json does not say when the run was opened": the record is damaged. With
  a row of an earlier close, quote its numbers and say when it was written;
  without one report the notes, and no number.
- "at least <n>": only some rounds or reviewers are known, the names of agents
  were not read or never given. Draw no conclusion from one that is missing.
- "agents_without_a_name" above 0: each may have been a review round that
  cannot be placed. Say so next to roles, reviewers and rounds; "unknown" there
  is not "none".
- "not recorded": the run is from before the recorder, or the session skipped
  it. The questions below are then answered from transcript numbers alone, and
  each says which half is missing.
- Rows of earlier runs, to compare with:
  `python3 <orchestrating>/scripts/recorder.py show 10`

## Four questions, in this order

1. **Did the review rounds pay?** From "Review rounds": findings per round for
   each piece, the pieces whose last allowed round still had findings, the
   `redesign` notes. For a redesign: what the piece cost before and after
   (agents table, names with `-v<n>`). A second round that finds as much as the
   first says the piece was too big or the brief too thin, not that a third
   round is missing.
2. **Did messages cross, and were reminders sent?** From `messages_to_busy`,
   the waits and "Late reminders". A message to a working agent waits for its
   turn to end; that is the tool, not a fault. A late reminder is the fault:
   the agent had read the message and was on it. The list is mechanical and
   about a third of it is new work sent at such a moment, so `close` journals
   none of it. Read each listed message and say which were real reminders.
3. **Was every return checked** before the next piece started and before the
   user heard "done"? Compare the `check` notes with `returns`, per piece.
   `returns_then_own_command` only says that some command ran next. A piece
   with a round or a return and no check is named. `refuted` notes show what
   the checks were worth.
4. **What reached the user late or wrong?** Drop-ins and the minutes until
   done, the ones with no done noted; every promise looked up in
   `--last-message`; reports the Stop hook sent back and why; `incident` notes
   about something told to the user and withdrawn.

## Recommendations, each mapped to its lever

- **`<orchestrating>/SKILL.md`**: a rule that was followed and did not help,
  or a step the run skipped. The file has a size limit: a rule goes in when
  another goes out.
- **`<orchestrating>/templates/brief.md` and `<orchestrating>/templates/report.md`**: agents that
  returned something the orchestrator could not check, reports sent back.
- **`<orchestrating>/scripts/recorder.py`**: a question above that stayed
  unanswered because nothing records it.
- **The user's own rules** (their global instructions, hooks): a rule that
  fought with the skill. Quote both.

Prefer a change that makes the mistake impossible or loud over a sentence that
asks for care.

## Closing, after the user's ack

1. Apply what was picked, and check each change by running it.
2. The open entries of the journal, with ids:
   `python3 <skill>/scripts/open_entries.py <journal> --list`
   The journal and its project are in `config.json` of the recorder's folder
   (`$ORCHESTRATING_DIR`, else `~/.claude/orchestrating`). None set: say so and
   stop here, the review stays in the chat.
3. Real late reminders, if the user wants them kept, one entry for all of them:

   ```
   pm journal add <journal> -p <project> --symptom "<run topic, date>: <n> late reminder(s)" --tag late-reminder --cause "<which messages>"
   ```

4. The review as ONE entry of that journal. `--resolves` = the entries whose
   fix landed AND was verified just now, repeated per id; everything else stays
   open. No fix landed: leave `--fix` and `--resolves` out.

   ```
   pm journal add <journal> -p <project> --symptom "<run topic, date>: review" --tag review --cause "<what was found>" --fix "<what landed and where>" --resolves <id>
   ```

Many open entries of several runs are a job for the skill `journal-review`: it
clusters them by cause. Do not cluster here.
