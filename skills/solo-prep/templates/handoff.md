# Handing a queue over instead of starting it

The run will be started later, by the user, in a session of its own.
`<solo>` is the directory `solo` next to this skill's own.

## What the tracker carries

The parent's `## Verification and launch` holds the launch block below, so the
run can be started from the tracker alone.

The section also carries **who does the acceptance**, one line at the start
of a line, outside any code fence. Default, without asking: THIS session -
the output of `python3 <solo>/scripts/report_to.py line`.
The user named another session: `report_to.py line <its name>` (it must be
running). The user wants none, or the host is Codex and the user named no
Claude Code session: `report-to: off`. The shift messages that session when
it ends. The line holds the id and the name, so neither a later /rename nor
a resume breaks it.

## The handoff message

Report: task ids with one line each, order and dependencies, blocked subs and
what they wait for, delivery branch and MR/PR shape, runtime mode and who chose
it, pinned sources with stamps, the checker's summary line, where the
screenshots will land, and which session does the acceptance. When that is this
one, say what it takes: this session stays open, in the same permission mode as
the run (bypass) - Claude Code holds a message from a session in another mode
until the user approves it.

Then the launch block for Claude Code. The launcher is the user's command for unattended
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

A shift already open for this checkout continues with `/solo resume`.

## In Codex

pm MCP writes prompt for approval unless `~/.codex/config.toml` sets
`approval_mode = "approve"` for them (set on this machine 2026-09-14 for
`pm_list_tasks`, `pm_list_projects`, `pm_journal_list`, `pm_add_task`,
`pm_update_task`).
The runner and its guard hook do not exist there - the launch block goes to the
user.
