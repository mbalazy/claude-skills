#!/usr/bin/env python3
"""Read (and optionally wait for) the WebDriverAgent accessibility tree.

Split out of sim-ui.sh so that `elements` and `waitfor` share ONE definition of
"what counts as an element". Without --match it prints the tree, exactly as the
inline version in sim-ui.sh used to. With --match it polls until an element
matches, which is what replaces a fixed `sleep` after a tap or a relaunch: the
wait then costs what the app actually needs instead of a guessed constant.

  curl -s "$WDA/source?format=json" | wda_tree.py            # filtered tree, from stdin
  curl -s "$WDA/source?format=json" | wda_tree.py --all      # every visible node
  wda_tree.py --port 8101 --match 'Schedule' --timeout 10    # poll until it matches

Reading the one-shot tree from stdin keeps curl's download overlapping the parse the
way the original inline version did; fetching it here instead cost ~0.1s per call.
"""
import argparse
import json
import os
import re
import sys
import time

ACCEPTED = {"TextField", "Button", "Switch", "Icon", "SearchField", "StaticText", "Image"}


def _get(url, timeout=20):
    import urllib.request
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def fetch(port, timeout=20):
    # WDA_URL: a phone's WebDriverAgent reached over Wi-Fi (no iproxy tunnel), set by sim-ui.sh.
    root = (os.environ.get("WDA_URL") or f"http://localhost:{port}").rstrip("/")
    return _get(f"{root}/source?format=json", timeout)["value"]


# A cheap WebDriverAgent predicate search (POST /session/<sid>/elements with
# "predicate string") answers in 0.17s against 1.10s for /source on the same screen, so
# it looks like the obvious way to poll. It was implemented, measured and REMOVED:
#
#   - it cannot express the filter this file applies. The pattern is matched against
#     "type label name value" joined, so a multi-word pattern spans field boundaries
#     and any per-field CONTAINS predicate produces false NEGATIVES - `waitfor
#     "StaticText Schedule"` timed out on a screen that plainly had it.
#   - adding `visible == 1` to make it agree costs ~1.8s per query, worse than /source.
#   - and on the one case where polling actually waits - an app cold start - the cheap
#     predicate matched on the FIRST poll while the element was still invisible, so the
#     tree read happened every poll anyway and the saving was zero (measured: 16
#     predicate polls, 16 tree polls, 8.2s).
#
# Left here so the next person does not re-derive it. The poll interval is what to tune.
# A Live Activity on the lock screen is a remote view: inside `activity-content-view` the
# widget's own root restarts at [0,0] in the widget's coordinate space, and it is scaled to
# fit the card (2026-11-23, iPhone 17 Pro sim: card [19,395,364,156], widget root
# [0,0,374,160], its Pause pill [20,104,334,45] - on the screenshot the pill sat at
# [38,496,325,44]). A tap at the raw rect lands in the wallpaper above the clock and
# "the card's buttons do nothing". So a node at the origin inside a card whose host is NOT at
# the origin opens ONE local frame, and every rect below it is mapped back onto the screen.
CARD = "activity-content-view"


def elements(src, show_all):
    out, seen = [], set()

    def walk(n, frame=(0.0, 0.0, 1.0, 1.0), in_card=False, host=None):
        raw = n.get("rect", {})
        ox, oy, sx, sy = frame
        if in_card and frame == (0.0, 0.0, 1.0, 1.0) and host and raw.get("x") == 0 and raw.get("y") == 0 \
                and (host.get("x", 0), host.get("y", 0)) != (0, 0) and raw.get("width") and raw.get("height"):
            ox, oy = host["x"], host["y"]
            sx, sy = host["width"] / raw["width"], host["height"] / raw["height"]
            frame = (ox, oy, sx, sy)
        r = dict(raw)
        if raw and frame != (0.0, 0.0, 1.0, 1.0):
            r = {"x": ox + raw.get("x", 0) * sx, "y": oy + raw.get("y", 0) * sy,
                 "width": raw.get("width", 0) * sx, "height": raw.get("height", 0) * sy}
        visible = n.get("isVisible") == "1" and r.get("width", 0) > 0 and r.get("height", 0) > 0
        labeled = n.get("label") or n.get("name") or n.get("rawIdentifier")
        if n.get("type") in ("TextField", "SearchField"):
            labeled = labeled or n.get("value")
        if visible and (show_all or (n.get("type") in ACCEPTED and labeled)):
            e = {"type": n.get("type")}
            if n.get("label"):
                e["label"] = n["label"]
            if n.get("name") and n.get("name") != n.get("label"):
                e["name"] = n["name"]
            if n.get("value"):
                e["value"] = n["value"]
            e["rect"] = [round(r["x"]), round(r["y"]), round(r["width"]), round(r["height"])]
            key = json.dumps(e)
            if key not in seen:
                seen.add(key)
                out.append(e)
        in_card = in_card or CARD in (n.get("name"), n.get("rawIdentifier"))
        for c in n.get("children") or []:
            walk(c, frame, in_card, r)

    walk(src)
    return out


FIELDS = ("type", "label", "name", "value")


def narrow(els, pattern):
    """Keep elements where ONE field matches. Deliberately per field, unlike --match:
    matching the joined "type label name value" string lets a pattern span two fields,
    and a short one hit something unrelated (`Sign` matched the status bar's
    `"No signal"` and a batch walked on from the launch screen)."""
    pat = regex("--grep", pattern)
    return [e for e in els if any(pat.search(str(e.get(k, ""))) for k in FIELDS)]


def emit(els, names):
    if not names:
        print(json.dumps(els, separators=(",", ":")))
        return
    # One line per element: what you address it by, what it says, where it is.
    for e in els:
        # repr() escapes a tab or newline inside the identifier, so a line stays 4 fields.
        ident = repr(e["name"])[1:-1] if e.get("name") else "-"
        text = e.get("label") or e.get("value") or ""
        extra = f"  value={e['value']!r}" if e.get("value") and e.get("value") != e.get("label") else ""
        print(f"{ident}\t{e.get('type')}\t{json.dumps(e['rect'], separators=(',', ':'))}\t{text!r}{extra}")


def regex(flag, pattern):
    """A bad pattern ends the command with one readable line, not a Python traceback."""
    try:
        return re.compile(pattern, re.I)
    except re.error as e:
        print(f"ERROR: {flag} '{pattern}' is not a valid regular expression: {e}", file=sys.stderr)
        sys.exit(2)


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--port", default="8100")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--grep")
    ap.add_argument("--names", action="store_true")
    ap.add_argument("--refilter", action="store_true")
    ap.add_argument("--match")
    ap.add_argument("--timeout", type=float, default=10.0)
    ap.add_argument("--interval", type=float, default=0.35)
    a = ap.parse_args()
    if a.grep is not None:
        regex("--grep", a.grep)     # refuse a bad pattern BEFORE the 2-4s tree read

    if a.refilter:      # stdin is an element list this script already printed
        els = json.load(sys.stdin)
        emit(narrow(els, a.grep) if a.grep else els, a.names)
        return 0

    if not a.match:
        src = json.load(sys.stdin)["value"] if not sys.stdin.isatty() else fetch(a.port)
        els = elements(src, a.all)
        emit(narrow(els, a.grep) if a.grep else els, a.names)
        return 0

    pat = regex("waitfor", a.match)
    started = time.time()
    deadline = started + a.timeout
    polls = 0
    n_last = 0
    while True:
        polls += 1
        try:
            els = elements(fetch(a.port), a.all)
        except Exception:
            els = []
        n_last = len(els)
        hits = [e for e in els
                if pat.search(" ".join(str(e.get(k, "")) for k in ("type", "label", "name", "value")))]
        if hits:
            print(json.dumps(hits, separators=(",", ":")))
            print(f"matched /{a.match}/ after {polls} poll(s), "
                  f"{time.time() - started:.1f}s", file=sys.stderr)
            return 0
        if time.time() >= deadline:
            print(f"waitfor: nothing matching /{a.match}/ within {a.timeout:g}s "
                  f"({polls} polls, {n_last} elements on the last one)", file=sys.stderr)
            return 1
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
