#!/usr/bin/env python3
"""run_numbers.py - what the transcripts of an orchestrated run say about it. A module, no command line.

recorder.py takes the row of a run from here at its close, reviewing-runs'
review_numbers.py the longer view. Both pass the run's sessions and its one
window, the last event included. Transcripts are found, cut to the window and
counted by solo's shift_counts.py, weighted by its runlog.py; only what solo
has no use for is parsed here: turns of an agent, messages and their delivery,
review rounds, the user's messages.

How the approximate numbers are made:
  a turn of an agent   from the record that starts it to the assistant record
                       that ends it (stop_reason end_turn). Cut off before that:
                       to its last record, never to the message that resumes
                       it. A tool call without a result when the window ends is
                       work going on: to the end of the window
  a busy agent         a turn was running when the message was sent: it is
                       delivered when that turn ends. One whose delivery is in
                       no transcript (the agent never returned) has no wait
  a late reminder      the next message to an agent after one that found it
                       busy, sent within REACTION_S of the moment the agent
                       read that one and before it returned again. The return
                       that arrives at that moment was written before the agent
                       read it, so it answers nothing, and the sender takes it
                       for an agent that missed the message. Two messages that
                       waited for the same turn to end are no reminder. New
                       work sent at such a moment looks the same and is counted
  an agent without a name  a version of the Agent tool takes none. Its type
                       gives the role, unless that is one that does any work;
                       then it may be a reviewer, and nobody knows: the number
                       of reviewers is a lower bound. Its returns
                       count as those of an agent that is none
  findings             the last line `FINDINGS: <n>` of the reviewer's final message
"""
import json
import os
import re
import statistics
import sys
from collections import Counter

# realpath: the skill is installed as a link, its sibling is found in the repo.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "solo", "scripts"))
import runlog
import shift_counts

SKILL = "orchestrating"
# A later message is no reaction to the return that crossed the first one.
REACTION_S = 300
# The same text typed again this soon is a message sent twice or edited in place.
RESENT_S = 120
# Types that do any work: without a name nothing says what the agent was for.
ANY_WORK = ("general-purpose", "claude", "fork", "workflow-subagent", "unknown")
# The agent types that review, by how they end: diff-reviewer, code-reviewer and their kind.
REVIEWER_TYPES = ("-reviewer",)
REVIEWER = re.compile(r"reviewer-(?:(.+)-)?r(\d+)$")


def text_of(record):
    """The plain text of a user or assistant record, without tool calls and results."""
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text") or "" for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def tool_calls(record):
    content = (record.get("message") or {}).get("content") if record.get("type") == "assistant" else None
    return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"] if isinstance(content, list) else []


def squeezed(text):
    return re.sub(r"\s+", " ", text).strip()


def sources(members, last):
    """shift_counts' places for the run, None when a transcript is missing."""
    # Events have whole seconds, and the end of a place is outside it.
    found = [shift_counts.Stretch(session, start, last + 1, None, False) for session, start in members]
    return shift_counts.sources(shift_counts.Window(found, "events", 0))


def loads_skill(record, skill=SKILL):
    """Whether this record is the moment the session took the skill."""
    if any(c.get("name") == "Skill" and str((c.get("input") or {}).get("skill", "")).split(":")[-1] == skill for c in tool_calls(record)):
        return True
    text = text_of(record) if record.get("type") == "user" else ""
    return bool(re.search(rf"<command-name>/?{skill}</command-name>", text)
                or re.match(rf"\s*Base directory for this skill: \S*/{skill}\s", text))


def is_reviewer(name, kind):
    """The one rule for it; None when a missing name leaves it open."""
    if (name or "").startswith("reviewer-") or kind.endswith(REVIEWER_TYPES):
        return True
    return None if not name and kind in ANY_WORK else False


def resumes(record):
    """Whether a user record with text is a message to the agent, and not what a tool, a hook or a compaction put into its turn."""
    content = (record.get("message") or {}).get("content")
    result = isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
    return not result and not record.get("isMeta") and not record.get("isCompactSummary")


def findings(said):
    """The number in the last line `FINDINGS: <n>` of a reviewer's final message, else None.
    Never counted from a list: a reviewer numbers what it read, too."""
    final = next((text for text in reversed(said) if text.strip()), "")
    lines = re.findall(r"^[ \t*`]*FINDINGS: *(\d+)[ \t*`\r]*$", final, re.M)
    return int(lines[-1]) if lines else None


def read_agents(places):
    """[agent] - every subagent with a record inside the window."""
    paths = {}
    for path, by, start, end in places:
        if by == "agents":
            paths.setdefault(path, []).append((path, by, start, end))
    out = []
    for path, own in paths.items():
        records = [(r, ts) for r, ts, _, _ in shift_counts.records(own, lambda l: '"type":"user"' in l.replace(" ", "") or '"type":"assistant"' in l.replace(" ", ""))
                   if r.get("type") in ("user", "assistant")]
        if not records:
            continue
        meta = shift_counts.agent_meta(path)
        kind = str(meta.get("customAgentType") or meta.get("agentType") or "unknown")
        name = meta.get("name")
        reviewer = is_reviewer(name, kind)
        turns, start, last, said, received, ended, waiting = [], None, None, [], [], None, set()
        for r, ts in records:
            # One message is a record per content block, each with the stop reason.
            if r["type"] == "assistant" and ended and (r.get("message") or {}).get("id") == ended:
                turns[-1] = (turns[-1][0], ts, True)
                said.append(text_of(r))
                continue
            text = squeezed(text_of(r)) if r["type"] == "user" else ""
            if start is not None and text and resumes(r):
                turns.append((start, last, False))
                start, waiting = None, set()
            start, last = ts if start is None else start, ts
            if r["type"] == "user":
                content = (r.get("message") or {}).get("content")
                waiting -= {b.get("tool_use_id") for b in content if isinstance(b, dict)} if isinstance(content, list) else set()
                if text:
                    received.append((ts, text, set()))
                continue
            waiting |= {c.get("id") for c in tool_calls(r)}
            said += [text_of(r)] + [str((c.get("input") or {}).get("message", "")) for c in tool_calls(r) if c.get("name") == "SendMessage"]
            if (r.get("message") or {}).get("stop_reason") == "end_turn":
                turns.append((start, ts, True))
                start, ended, waiting = None, (r.get("message") or {}).get("id"), set()
        if start is not None:
            turns.append((start, max(last, own[0][3] - 1) if waiting else last, False))
        out.append({"name": name or f"({kind})", "id": os.path.basename(path)[len("agent-"):-len(".jsonl")], "path": path,
                    "role": re.split(r"[-\d]", name)[0] or name if name else None if reviewer is None else kind,
                    "reviewer": reviewer, "nameless": not name and reviewer is not False,
                    "turns": turns, "received": received, "said": said})
    return out


def read_main(places):
    """What the run's sessions themselves did, as one line of time."""
    out, said = {"sends": [], "acts": [], "users": [], "sent_back": []}, []
    mains = [p for p in places if p[1] == "coordinator"]
    for r, ts, _, _ in shift_counts.records(mains):
        for c in tool_calls(r):
            given = c.get("input") or {}
            if c.get("name") == "SendMessage":
                out["sends"].append({"key": c.get("id"), "ts": ts, "to": given.get("to"), "text": squeezed(str(given.get("message", "")))})
            if c.get("name") in ("SendMessage", "Agent", "Task"):
                out["acts"].append((ts, "delegate"))
            elif c.get("name") in ("Bash", "Read"):
                out["acts"].append((ts, "check"))
        if r.get("type") == "assistant":
            said.append((ts, text_of(r).strip()))
        elif r.get("type") == "user":
            if (r.get("hookFeedback") or {}).get("event") == "Stop":
                out["sent_back"].append({"key": r.get("uuid"), "ts": ts, "text": squeezed(text_of(r))})
            elif (r.get("origin") or {}).get("kind") == "human" and not r.get("isMeta"):
                out["users"].append((ts, text_of(r)))
        elif r.get("type") == "attachment":
            # A message typed while the session works is stored only like this.
            a = r.get("attachment") or {}
            if a.get("type") == "queued_command" and (a.get("origin") or {}).get("kind") == "human":
                out["users"].append((ts, str(a.get("prompt"))))
    # The records come session by session, and what follows asks what came next.
    for k in ("sends", "sent_back"):
        out[k].sort(key=lambda x: x["ts"])
    for found in (out["acts"], out["users"], said):
        found.sort(key=lambda x: x[0])
    out["last_text"] = next((text for _, text in reversed(said) if text), None)
    out["users"] = [(ts, text) for i, (ts, text) in enumerate(out["users"])
                    if not any(text == old and ts - RESENT_S <= then for then, old in out["users"][:i])]
    return out


def deliver(sends, agents):
    """Adds to every message: agent, delivered (epoch or None), wait_s, busy."""
    for s in sends:
        s.update(agent=None, agent_id=None, delivered=None, wait_s=None, busy=False)
        for a in agents:
            if s["to"] not in (a["name"], a["id"]):
                continue
            s["agent"], s["agent_id"] = a["name"], a["id"]
            head = s["text"][:90]
            # One record can hold several messages that waited together, but the
            # same text sent twice was delivered twice.
            hit = next((m for m in a["received"] if m[0] >= s["ts"] - 2 and head and head in m[1] and head not in m[2]), None)
            if hit:
                hit[2].add(head)
                s.update(delivered=hit[0], wait_s=max(0, round(hit[0] - s["ts"])))
            # not the turn that the message itself started
            at_work = any(start <= s["ts"] <= end and (not hit or start < hit[0]) for start, end, _ in a["turns"])
            s["busy"] = at_work if hit else s["busy"] or at_work
            if hit:
                break


def late_reminders(sends, agents):
    """[{key, ts, to, first_ts, delivered}] - see the top; the key is the second message's id."""
    out = {}
    for first in sends:
        if not first["busy"] or first["delivered"] is None:
            continue
        read = first["delivered"]
        second = next((s for s in sends if s["agent_id"] == first["agent_id"] and s is not first and s["ts"] >= read), None)
        answered = any(done and read < end <= second["ts"] for a in agents if a["id"] == first["agent_id"] for _, end, done in a["turns"]) if second else True
        if not answered and second["ts"] - read <= REACTION_S:
            out[second["key"]] = {"key": second["key"], "ts": second["ts"], "to": first["agent"], "first_ts": first["ts"], "delivered": read}
    return list(out.values())


def review_rounds(agents):
    """{piece: [{name, returned, findings}]} by round from names `reviewer-<piece>-r<n>`,
    None when none says it and an agent without a name may have been one; and the names that do not say it."""
    pieces, unnamed = {}, []
    for a in agents:
        if a["reviewer"]:
            m = REVIEWER.match(a["name"])
            if m:
                pieces.setdefault(m.group(1) or "(run)", {})[int(m.group(2))] = {
                    "name": a["name"], "returned": next((end for _, end, done in reversed(a["turns"]) if done), None), "findings": a["findings"]}
            else:
                unnamed.append(a["name"])
    return {p: [r for _, r in sorted(rounds.items())] for p, rounds in pieces.items()} or (
        None if any(a["nameless"] for a in agents) else {}), unnamed


def union_s(spans):
    total = end = 0
    for a, b in sorted(spans):
        total += max(0, b - max(a, end))
        end = max(end, b)
    return total


def collect(members, start, last):
    """`members` is [(session, counted from)]. All of it, or None when a transcript of the run is not on disk: an unknown
    number must never read as zero. Times are epochs, tokens thousands."""
    places = sources(members, last)
    if places is None:
        return None
    agents, main = read_agents(places), read_main(places)
    calls, events = shift_counts.api_calls(places), shift_counts.events(places)
    compactions = Counter(e["path"] for e in events if e["kind"] == "compaction")
    for a in agents:
        used = runlog.usage([c for c in calls if c["path"] == a["path"]])
        a.update(weighted_k=used["weighted_k"], peak_ctx_k=used["peak_ctx_k"], calls=used["calls"], compactions=compactions[a["path"]],
                 running_min=round(sum(end - start for start, end, _ in a["turns"]) / 60),
                 findings=findings(a["said"]) if a["reviewer"] is not False else None)
    deliver(main["sends"], agents)
    spans = [(start, end) for a in agents for start, end, _ in a["turns"]]
    waits = [s["wait_s"] for s in main["sends"] if s["busy"] and s["delivered"] is not None]
    not_seen = [{"ts": s["ts"], "to": s["agent"], "busy": s["busy"]} for s in main["sends"] if s["agent"] and s["delivered"] is None]
    returns = sorted(end for a in agents if not a["reviewer"] for _, end, done in a["turns"] if done)
    own = runlog.usage([c for c in calls if c["by"] == "coordinator"])
    rounds, unnamed = review_rounds(agents)
    # An unknown number must never read as zero.
    reviewers = sum(bool(a["reviewer"]) for a in agents) or (None if any(a["reviewer"] is None for a in agents) else 0)
    roles = dict(Counter(a["role"] or "(no name)" for a in agents).most_common())
    return {
        "wall_min": round((last - start) / 60),
        "agent_running_min": round(union_s(spans) / 60),
        "agents": len(agents), "agents_without_a_name": sum(a["nameless"] for a in agents),
        "roles": roles if set(roles) != {"(no name)"} else None, "reviewers": reviewers,
        "main_weighted_k": own["weighted_k"], "agents_weighted_k": sum(a["weighted_k"] for a in agents),
        "main_peak_ctx_k": own["peak_ctx_k"],
        "compactions_main": sum(e["kind"] == "compaction" and e["by"] == "coordinator" for e in events),
        "compactions_agents": sum(a["compactions"] for a in agents),
        "messages": len(main["sends"]), "messages_to_busy": sum(s["busy"] for s in main["sends"]),
        "busy_wait_median_min": round(statistics.median(waits) / 60, 1) if waits else None,
        "busy_wait_max_min": round(max(waits) / 60, 1) if waits else None,
        "deliveries_not_seen": len(not_seen), "not_seen": not_seen,
        "user_messages": len(main["users"]),
        "user_messages_agent_running": sum(any(a <= ts <= b for a, b in spans) for ts, _ in main["users"]),
        "returns": len(returns),
        "returns_then_own_command": sum(next((what for ts, what in main["acts"] if ts > end), None) == "check" for end in returns),
        "late_reminders": late_reminders(main["sends"], agents), "sent_back": main["sent_back"],
        "last_text": main["last_text"],
        "rounds_by_name": rounds, "reviewers_without_round": unnamed,
        "agent_list": [{k: v for k, v in a.items() if k not in ("turns", "received", "said", "path")} for a in agents],
    }
