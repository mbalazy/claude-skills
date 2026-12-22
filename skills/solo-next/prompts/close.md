# Closing the shift (the coordinator)

No worker is running. The order matters: the acceptance comes BEFORE the
report, so the user gets one answer that already says what you checked, not
a report and then a correction to it.

1. **Known state.** `prompts/report.md` section 1: the checkout back at the
   header's `start:` (a worktree slot: detached), every queued task with a
   final `## Progress` line (never started: `<id> · untouched: <reason>`),
   the tracker's Log line. Section 1b when the project declares a `solo`
   journal.
2. **Acceptance.** `prompts/acceptance.md`. Its findings go into each task's
   `record.md`; a fix goes onto the task's branch.
3. **The report and details files.** `prompts/report.md` sections 2-3, built
   in one pass from the state file and each task's `record.md` (acceptance
   section included). This and step 2 are the only moments you read
   `record.md` files.
4. **`scripts/shift-close.sh <shift-id>`.** It refuses while a task has
   `task-start` and no `task-end`: write the missing line (`loop.md` D.2),
   do not reach for `--force`. It records the run in
   `~/.claude/solo-next/runs.jsonl`.
5. **One chat answer.** `prompts/report.md` section 4 (the digest), printed
   now, once. Nothing else is printed about the shift before it.
