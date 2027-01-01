#!/usr/bin/env python3
"""state.py - the ONLY way a shift edits the sections of its state file.

usage: state.py <state-file> append     <Section> <text...>
       state.py <state-file> set-queue  <task-id> <new line...>
       state.py <state-file> set-header <key> <value...>
       state.py <state-file> set-source <solo-prep|conversation|pm|intake|mixed>
       state.py <state-file> message    (the text on stdin)
       state.py <state-file> sections
       state.py <state-file> log

  append      adds "- <text>" as the LAST line of "## <Section>" (before the
              next "## " heading). Refused for "## Log" - that one is note.sh's.
  set-queue   replaces, inside "## Queue", the ONE line that starts with
              "<task-id> ·". Exit 1 on 0 or on more than 1 match; the search
              never leaves that section and is never a regex over the file.
  set-header  replaces the "<key>: ..." line of the header. The header is
              everything before the first section, and templates/state.md puts
              those keys (project/runtime/flags/window/budget/env/rig) under
              the "## Status:" heading - so that block counts as header too.
              Exit 1 on 0 or more than 1 match.
  set-source  writes the header's "source:" line, where the queue came from:
              solo-prep (a tracker that skill prepared), conversation (the plan
              agreed in the chat), pm (ready pm ids), intake (links, keys,
              text), mixed (more than one of these). Called by shift-open.sh.
              Writes it every time, over whatever stands there: shift-open.sh
              decides when (the first open only) and is the only caller. "pm"
              becomes "solo-prep" when every queued task carries the marker
              solo-prep's checker demands in each sub.
  message     writes what the user is told about the queue as "## Message", after
              the queue, over an earlier one, and prints it for the session to
              say: no user reads a tool's output. shift-open.sh starts no shift without it.
  sections    prints every section with its line count - run it after an
              append to see that the line landed where you meant.
  log         prints the Log as every script reads it, one line per stamped
              line: <stamp> TAB <first word> TAB <rest>. Writes nothing and
              takes no lock. In python: log_entries(text).

Every text is stored as one line: a control character in it becomes a space.

A section name matches exactly, or as an unambiguous case-insensitive prefix
("Status" finds "## Status: closed ..."). Every command prints
"<op> -> <section> (<n> lines)"; a missing section or key exits 1 with a
message naming what was looked for.

Why this exists (solo journal 20260910-f33c): a sed/re.sub over the whole
state file overwrote the Queue section while aiming at one line. Section
edits go through here, the Log goes through note.sh, and nothing else writes
to the file.
"""
import glob
import os
import re
import sys
import tempfile
from collections import namedtuple

USAGE = __doc__.split("\n\n")[1].strip()
SOURCES = ("solo-prep", "conversation", "pm", "intake", "mixed")
PREPARED_MARK = "<!-- solo-prep:shared:start -->"

# A line note.sh wrote: where it stands in the file (from 1), its stamp to the minute, the word
# right after it, which says what the line is, and everything after the space that follows.
Entry = namedtuple("Entry", "n stamp word rest")
LOG_LINE = re.compile(r"- (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) (\S+)(?: (.*))?$", re.S)


def die(msg):
    print(f"state.py: {msg}", file=sys.stderr)
    sys.exit(1)


def usage(msg):
    print(f"state.py: {msg}\n\n{USAGE}", file=sys.stderr)
    sys.exit(2)


def lock(path):
    """The lock note.sh takes too: every command here reads, edits and replaces
    the whole file, so a concurrent append would otherwise vanish."""
    import atexit, time
    d = path + ".lock"
    for _ in range(100):
        try:
            os.mkdir(d)
            break
        except FileExistsError:
            time.sleep(0.05)
        except OSError:
            return
    else:                                   # a holder that died 5 s ago: take it over
        pass
    atexit.register(lambda: os.path.isdir(d) and os.rmdir(d))


def read_lines(path):
    if not os.path.isfile(path):
        die(f"no state file: {path}")
    lock(path)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    # not splitlines(): it also breaks at characters a note may hold, and the file is written back
    return (text[:-1] if text.endswith("\n") else text).split("\n") if text else []


def write_lines(path, lines):
    """Replace the file atomically - a half-written state file is worse than none."""
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".state-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def is_heading(line):
    return line.startswith("## ")


def heading_name(line):
    return line[3:].strip()


def sections_of(lines):
    """[(name, heading_index, start, end)] - start..end is the body, end exclusive."""
    out = []
    for i, line in enumerate(lines):
        if not is_heading(line):
            continue
        end = len(lines)
        for j in range(i + 1, len(lines)):
            if is_heading(lines[j]):
                end = j
                break
        out.append((heading_name(line), i, i + 1, end))
    return out


def log_entries(text):
    """[Entry] of the stamped lines of "## Log", the only reader of them. Compare a
    word whole: a note may begin with a longer one and quote any of them further on.
    A line of another section is not the Log's, whatever it looks like."""
    lines = text.split("\n")
    _, _, start, end = next((s for s in sections_of(lines) if re.match(r"Log\b", s[0])), (None, 0, 0, 0))
    found = ((n, LOG_LINE.match(lines[n])) for n in range(start, end))
    return [Entry(n + 1, m.group(1), m.group(2), m.group(3) or "") for n, m in found if m]


def body_count(lines, start, end):
    return sum(1 for line in lines[start:end] if line.strip())


def find_section(lines, name):
    secs = sections_of(lines)
    if not secs:
        die(f"no sections in the file (no line starts with '## ')")
    exact = [s for s in secs if s[0] == name]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        die(f"section '{name}' appears {len(exact)} times - fix the file first")
    pref = [s for s in secs if s[0].lower().startswith(name.lower())]
    if len(pref) == 1:
        return pref[0]
    if len(pref) > 1:
        die(f"section '{name}' is ambiguous: {', '.join(s[0] for s in pref)}")
    die(f"no section '{name}' - the file has: {', '.join(s[0] for s in secs)}")


def line_body(line):
    """The line without its list marker, for matching."""
    s = line.strip()
    return s[2:].strip() if s.startswith("- ") else s


def cmd_append(path, argv):
    if len(argv) < 2:
        usage("append needs <Section> <text...>")
    name, text = argv[0], " ".join(argv[1:]).strip()
    if not text:
        usage("append needs a non-empty text")
    lines = read_lines(path)
    sec_name, _, start, end = find_section(lines, name)
    if sec_name.lower() == "log" or sec_name.lower().startswith("log"):
        die("the Log is append-only through scripts/note.sh - it stamps the time "
            "(and the epoch for task-start); state.py never writes to it")
    at = end
    while at > start and not lines[at - 1].strip():
        at -= 1
    lines.insert(at, "- " + re.sub(r"^(-\s+)+", "", text))
    write_lines(path, lines)
    print(f"append -> {sec_name} ({body_count(lines, start, end + 1)} lines)")


def cmd_set_queue(path, argv):
    if len(argv) < 2:
        usage("set-queue needs <task-id> <new line...>")
    task_id, new = argv[0], " ".join(argv[1:]).strip()
    if not new:
        usage("set-queue needs a non-empty line")
    lines = read_lines(path)
    sec_name, _, start, end = find_section(lines, "Queue")
    hits = [i for i in range(start, end) if line_body(lines[i]).startswith(f"{task_id} ·")]
    if not hits:
        die(f"no line starting with '{task_id} ·' in ## {sec_name} - nothing written")
    if len(hits) > 1:
        die(f"{len(hits)} lines start with '{task_id} ·' in ## {sec_name} "
            f"(lines {', '.join(str(i + 1) for i in hits)}) - nothing written")
    i = hits[0]
    prefix = "- " if lines[i].strip().startswith("- ") else ""
    indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
    lines[i] = f"{indent}{prefix}{new}"
    write_lines(path, lines)
    print(f"set-queue -> {sec_name} ({body_count(lines, start, end)} lines)")


def header_end(lines):
    """Where the header stops.

    Everything before the first section heading - except that
    templates/state.md carries the key lines under "## Status: <state>", so
    that heading belongs to the header and the first real section is the one
    after it.
    """
    for i, line in enumerate(lines):
        if is_heading(line) and not heading_name(line).lower().startswith("status"):
            return i
    return len(lines)


def cmd_set_header(path, argv):
    if len(argv) < 2:
        usage("set-header needs <key> <value...>")
    key, value = argv[0].rstrip(":"), " ".join(argv[1:]).strip()
    if not value:
        usage("set-header needs a non-empty value")
    lines = read_lines(path)
    end = header_end(lines)
    hits = [i for i in range(end) if lines[i].startswith(f"{key}:")]
    if not hits:
        keys = [line.split(":", 1)[0] for line in lines[:end] if ":" in line and not line.startswith("#")]
        die(f"no header line '{key}:' - the header has: {', '.join(keys) or '(nothing)'}")
    if len(hits) > 1:
        die(f"{len(hits)} header lines start with '{key}:' (lines "
            f"{', '.join(str(i + 1) for i in hits)}) - nothing written")
    lines[hits[0]] = f"{key}: {value}"
    write_lines(path, lines)
    print(f"set-header -> header ({body_count(lines, 0, end)} lines)")


def source_of(lines):
    """The queue's origin as the header states it, "unknown" when it does not."""
    for line in lines[:header_end(lines)]:
        m = re.match(r"source:\s*(\S+)", line)
        if m and m.group(1) in SOURCES:
            return m.group(1)
    return "unknown"


def prepared_by_solo_prep(lines):
    """True when every task of ## Queue has solo-prep's marker in its pm file."""
    _, _, start, end = find_section(lines, "Queue")
    ids = [line_body(line).split(" ·")[0] for line in lines[start:end] if " ·" in line]
    root = os.environ.get("PM_DATA_DIR") or os.path.expanduser("~/.claude/pm")
    for task_id in ids:
        # a-3 is also the start of a-3-1's file name: the id field decides
        own = re.compile(rf"^id:\s*['\"]?{re.escape(task_id)}['\"]?\s*$", re.M)
        for f in glob.glob(os.path.join(root, "*", glob.escape(task_id) + "*.md")):
            with open(f, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            if own.search(text) and PREPARED_MARK in text:
                break
        else:
            return False
    return bool(ids)


def cmd_set_source(path, argv):
    if len(argv) != 1 or argv[0] not in SOURCES + ("unknown",):
        usage(f"set-source needs one of: {', '.join(SOURCES)}")
    lines = read_lines(path)
    value = argv[0]
    if value == "pm" and prepared_by_solo_prep(lines):
        value = "solo-prep"
    end = header_end(lines)
    had = [i for i in range(end) if lines[i].startswith("source:")]
    at = had[0] if had else end
    while not had and at > 0 and not lines[at - 1].strip():
        at -= 1
    head = [line for i, line in enumerate(lines[:end]) if i not in had]
    write_lines(path, head[:at] + [f"source: {value}"] + head[at:] + lines[end:])
    print(f"source: {value}")


def cmd_message(path, argv):
    if argv:
        usage("message takes its text on stdin, not as arguments")
    # a heading inside the text would end the section
    told = [re.sub(r"^#+\s+", "", re.sub(r"[\x00-\x1f\x7f]", " ", line)).rstrip() for line in sys.stdin.read().split("\n")]
    told = "\n".join(told).strip("\n").split("\n")
    if not any(told):
        usage("message needs the text on stdin")
    lines = read_lines(path)
    at, end = next(((i, end) for name, i, _, end in sections_of(lines) if name == "Message"), (None, None))
    if at is None:
        at = end = find_section(lines, "Queue")[3]
    before = lines[:at] + ([""] if at and lines[at - 1].strip() else [])
    write_lines(path, before + ["## Message", *told, ""] + lines[end:])
    print("\n".join(told), flush=True)
    # A session that reads its own text back takes it for told.
    print("\nNOT SENT YET: the user sees no tool output. This text, word for word, is the message that ends the turn in which "
          "the first worker starts; without workers write it in the chat now.", file=sys.stderr)


def cmd_sections(path, argv):
    if argv:
        usage("sections takes no arguments")
    lines = read_lines(path)
    secs = sections_of(lines)
    if not secs:
        die("no sections in the file (no line starts with '## ')")
    head = header_end(lines)
    print(f"header ({body_count(lines, 0, head)} lines)")
    for name, at, start, end in secs:
        if at < head:
            continue  # the Status block is part of the header, not a section
        print(f"## {name} ({body_count(lines, start, end)} lines)")


def cmd_log(path, argv):
    if argv:
        usage("log takes no arguments")
    if not os.path.isfile(path):
        die(f"no state file: {path}")
    with open(path, encoding="utf-8", errors="replace") as f:
        for e in log_entries(f.read()):
            print(e.stamp, e.word, e.rest, sep="\t")


def main(argv):
    if len(argv) < 2:
        usage("need <state-file> <command>")
    path, command, rest = argv[0], argv[1], [re.sub(r"[\x00-\x1f\x7f]", " ", a) for a in argv[2:]]
    handlers = {"append": cmd_append, "set-queue": cmd_set_queue,
                "set-header": cmd_set_header, "set-source": cmd_set_source,
                "message": cmd_message, "sections": cmd_sections, "log": cmd_log}
    if command not in handlers:
        usage(f"unknown command: {command}")
    handlers[command](path, rest)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
