# The recorder: opening a run

Read before the first `recorder.py open` of a run.

- `recorder.py open <run folder> --topic <words> [--project <slug>] [--task <id>]`
  is the first action of Step 1. It prints every kind of note with its form;
  `recorder.py note --help` prints them again.
- A new run takes a new folder with a unique name, where the user's or the
  project's rule puts evidence: `mktemp -d "<place>/<topic>-XXXXXX"`. No such
  rule: in the session scratchpad, which a reboot clears. The agents' report
  files go there too.
- A resume or a takeover: the run's own folder with `--resume`. It is for a
  session that did not open the run itself; the one that did goes on noting.
  Without it `open` refuses a folder that holds a run, because two runs in one
  record cannot be told apart later.
- `recorder.py note <kind> ... <<'EOF'` at once: `piece` (planned, started,
  under test), `decision` (the start answers too), `veto` (verbatim) and the
  other kinds.
- Never type a time into a record: the script stamps it.
- The run counts from the first `open` to its last event, whatever kind that
  is. Everything its session did in between is in its numbers, other work too;
  a session that took over is counted from its `--resume`.
  New work that has nothing to do with this run gets a run of its own.
- `note`, `ledger` and `close` act on the run this session opened last. For an
  older one add `--run <run folder>`.
