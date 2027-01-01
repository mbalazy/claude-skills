# solo <shift-id>

## Status: open <started-ts>
project: <slug> · repo: <path> · base: <branch>@<sha at start>
start: <branch | detached>@<sha>   (where the checkout stood; the close returns there)
workers: <subagents | none>   (subagents = /solo launch: this session coordinates and re-reads <skill>/prompts/loop.md after a compaction)
source: <solo-prep | conversation | pm | intake | mixed>   (where the queue came from; scripts/shift-open.sh --source writes it)
mode: <bypass | auto>   (the mode: line of scripts/launch-check.sh)
runtime: <sim|web|off> · reason: <declared by pm executor show | --flag | doctor failed>
flags: <--push --pr --max-tasks N --max-hours H>
window: <output of scripts/window.sh, e.g. 400k (flag --autocompact) | 400k (settings <config-dir>/settings.json)>
budget: <120 | N (queue of one: max-hours*60-30)>
report-to: <session-id> <name> | off   (--report-to, else the tracker's Spec line, else off; always off with workers)
env: SIM_UDID=<...> WDA_PORT=<...> WEB_PORT=<...>   (from the runtime skill's config)
shots: <absolute dir> | off   (--shots, else the tracker's Spec line, else scripts/shot.sh --dir <slug> <first-queue-id>; off with runtime off)
rig: <not checked | OK <ts> | DEAD <ts>: <verdict> | cold start attempted <ts>: <result>>

## Queue
<task-id> · <title> · <todo|doing> · runtime <yes|no> · after <base | dep-id ...>
...

## Progress
<task-id> · <done | parked: why | untouched: waits for <dep-id> (<why>)> · <branch>@<sha> · from <base|dep-branch> · <minutes> min · runtime <CONFIRMED n / REFUTED n / UNVERIFIED n | off | not needed>
...

## Checkpoints (current task)
- [ ] <what · files · verified by>

## Decisions
- <ts> <task-id>: chose X over Y because Z

## Cleanup
- <what> · <deleted | left in place, delete if not needed>

## Compactions noticed
- <ts> resumed at <task-id> step <n>

## Log
(append-only, written by scripts/note.sh, incidents too - keep this section LAST)
