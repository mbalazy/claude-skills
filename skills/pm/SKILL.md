---
name: pm
description: Manages freelance project tasks. Use when user says "/pm", asks about project status, wants to add/update/list tasks, or mentions task tracking. Dispatches to pm MCP tools.
---

# Project Manager (pm)

Dispatch layer for the `pm` MCP server. All data lives in `~/.claude/pm/` as markdown files with YAML frontmatter.

## Command Routing

| Command | MCP Tool | Notes |
|---------|----------|-------|
| `/pm` | `pm_context` | Cross-project overview (all doing tasks, counts) |
| `/pm <project>` | `pm_context` (project=slug) | Project detail with active tasks |
| `/pm add <project> "title"` | `pm_add_task` | Create task enriched with conversation context |
| `/pm update <project> <task-id>` | `pm_update_task` | Append progress notes, merge links |
| `/pm done <project> <task-id>` | `pm_move_task` (new_status = last project status) | Mark complete |
| `/pm archive <project> <task-id>` | `pm_move_task` (new_status = archived) | Hide from board |
| `/pm unarchive <project> <task-id>` | `pm_move_task` (new_status = first project status) | Restore to board |
| `/pm brief <project> <task-id>` | `pm_update_task` (brief=...) | Summarize current session state into task's brief field |
| `/pm info <project>` | `pm_context` for reading | Show project info |
| `/pm info <project> update` | `pm_update_project` | Update project metadata (links merge, tags/statuses replace, scalars overwrite) |

## Task Creation Rules

When creating tasks with `pm_add_task`:
- Enrich from conversation context: include relevant technical details, links, branch names
- Use descriptive link keys: `azure`, `pr`, `slack`, `figma`, `sentry`, `jira` (freeform key=url)
- `spec` carries the substance (what, context, decisions, open questions); `body` stays empty at creation
- `## Acceptance Criteria` - what must be true for the task to be done. Only criteria the user stated or clearly implied. Never invent criteria.
- Status defaults to the first project status (usually `todo`)

## Task Update Rules

When updating tasks with `pm_update_task`:
- **Links merge** — new links are added, existing ones are never removed
- **Body appends** — `body_append` adds one line to the Log; existing content is never replaced
- **Tags replace** — if `tags` is provided, it replaces the entire tags list
- **Brief overwrites** — latest brief replaces previous (current state, not history)
- Always set `updated` to today (handled automatically by the tool)

## Brief, Spec, Log: one fact, one place

- **Brief** - the state now and the next step, up to ~1000 characters. Overwritten each time, kept after done/archive.
- **Spec** - what holds: scope, decisions with the rejected alternative, the user's vetoes verbatim, dead ends, open questions. Rewritten whole.
- **Log** - one dated line per event, with a pointer.
- **A linked file** - outputs, measurements, reports.

### How to write a brief (`/pm brief`)

When user says `/pm brief <project> <task-id>`, write it from the current conversation and save it via `pm_update_task`:

```
Goal: <one line>
Status: <what is done, branch / PR / head, what blocks it>
Next: <the first thing the next session does>
```

A decision or a dead end from this conversation that the Spec does not hold yet goes into `spec` in the same call, with the rejected alternative. Plain text, concrete values (PR numbers, branch names, the error message).

If no task-id is given but there's an obvious "doing" task from conversation context, use that one. If ambiguous, ask.

## Important

- Statuses are per-project (configured in project.yaml) — don't assume todo/doing/done
- `archived` is a system-level status — never include in a project's `statuses` list
- Links are freeform `map[string]string` — any key=url pair is valid
- Task filenames: `<id>-<slugified-title>.md`
