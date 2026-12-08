#!/usr/bin/env python3
"""jira-media: fetch the video attachments of a Jira issue and cut them into frame sheets.

    jira_media.py hook                          PostToolUse hook on mcp__<server>__jira_get_issue (stdin JSON)
    jira_media.py list   KEY --server NAME      attachments of KEY as JSON (--all: not only videos)
    jira_media.py fetch  KEY --server NAME      download the videos to <work_dir>/<KEY>/, print their paths
    jira_media.py frames FILE [--crop x,y,w,h]  overview sheets of the whole video (2 fps up to 60 s)
    jira_media.py window FILE START END         dense sheets of START..END s (--fps 6 --cols 6 --crop x,y,w,h)
    jira_media.py config                        print the resolved config (secrets masked)

Config: ${JIRA_MEDIA_CONFIG:-${CLAUDE_CONFIG_DIR:-~/.claude}/jira-media/config.yaml}.
`--server` is the MCP server name as in Claude's config (the hook reads it from the tool name).
Standard library only; ffmpeg / ffprobe for frames.
"""
import base64, json, math, os, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

HOME = os.path.expanduser("~")
CFG_DIR = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude")
CONFIG_PATH = os.environ.get("JIRA_MEDIA_CONFIG") or os.path.join(CFG_DIR, "jira-media", "config.yaml")
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".webm", ".mkv", ".avi", ".3gp", ".hevc"}
SCRIPT = os.path.abspath(__file__)


# ---------------------------------------------------------------- config

def _scalar(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    low = v.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("", "~", "null"):
        return None
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    if re.fullmatch(r"-?\d+\.\d*", v):
        return float(v)
    return v


def _strip_comment(line):
    out, q = [], None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        out.append(ch)
    return "".join(out).rstrip()


def _inline_map(text):
    body = text.strip()[1:-1]
    out = {}
    for part in filter(None, (p.strip() for p in body.split(","))):
        k, _, v = part.partition(":")
        out[k.strip()] = _scalar(v)
    return out


def parse_yaml(text):
    """The subset the config uses: nested mappings by indentation, `key: value`,
    inline `{ a: b, c: d }`, comments, quoted or plain scalars. No lists."""
    root = {}
    stack = [(-1, root)]
    for n, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        key, sep, val = line.strip().partition(":")
        if not sep:
            raise ValueError(f"config line {n}: expected 'key: value': {raw.strip()}")
        while stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1]
        key, val = key.strip(), val.strip()
        if val == "":
            parent[key] = {}
            stack.append((indent, parent[key]))
        elif val.startswith("{") and val.endswith("}"):
            parent[key] = _inline_map(val)
        else:
            parent[key] = _scalar(val)
    return root


def load_config(required=True):
    if not os.path.exists(CONFIG_PATH):
        if required:
            die(f"no config at {CONFIG_PATH} - copy config.example.yaml from the skill and fill it")
        return None
    with open(CONFIG_PATH) as f:
        cfg = parse_yaml(f.read())
    cfg.setdefault("servers", {})
    cfg["work_dir"] = os.path.expanduser(str(cfg.get("work_dir") or "/tmp/jira-media"))
    cfg["max_mb"] = float(cfg.get("max_mb") or 200)
    return cfg


def _read_env_file(path):
    env = {}
    with open(os.path.expanduser(path)) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip().removeprefix("export ").strip()
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                v = v[1:-1]
            env[k] = v
    return env


def _env_from_claude_json(server, cwd):
    path = os.path.join(os.path.dirname(CFG_DIR), ".claude.json") if CFG_DIR.endswith("/.claude") else os.path.join(CFG_DIR, ".claude.json")
    if not os.path.exists(path):
        path = os.path.join(HOME, ".claude.json")
    with open(path) as f:
        data = json.load(f)
    candidates = []
    for proj, pv in (data.get("projects") or {}).items():
        srv = (pv.get("mcpServers") or {}).get(server)
        if srv and srv.get("env"):
            match = cwd and (cwd == proj or cwd.startswith(proj.rstrip("/") + "/"))
            candidates.append((1 if match else 0, len(proj) if match else 0, srv["env"]))
    glob = (data.get("mcpServers") or {}).get(server)
    if glob and glob.get("env"):
        candidates.append((0, -1, glob["env"]))
    if not candidates:
        return {}
    candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
    return candidates[0][2]


def credentials(cfg, server, cwd=None):
    entry = cfg["servers"].get(server)
    if entry is None:
        return None
    if isinstance(entry, dict) and entry.get("env_file"):
        env = _read_env_file(entry["env_file"])
    elif isinstance(entry, dict) and entry.get("from_claude_json"):
        env = _env_from_claude_json(server, cwd or os.getcwd())
    else:
        raise ValueError(f"server {server}: needs env_file or from_claude_json")
    url = (env.get("JIRA_URL") or "").rstrip("/")
    if not url:
        raise ValueError(f"server {server}: no JIRA_URL in its credentials")
    if env.get("JIRA_PERSONAL_TOKEN"):
        auth = "Bearer " + env["JIRA_PERSONAL_TOKEN"]
    elif env.get("JIRA_USERNAME") and env.get("JIRA_API_TOKEN"):
        auth = "Basic " + base64.b64encode(f"{env['JIRA_USERNAME']}:{env['JIRA_API_TOKEN']}".encode()).decode()
    else:
        raise ValueError(f"server {server}: needs JIRA_USERNAME + JIRA_API_TOKEN or JIRA_PERSONAL_TOKEN")
    return {"url": url, "auth": auth}


# ---------------------------------------------------------------- jira

def _get(url, auth, timeout):
    req = urllib.request.Request(url, headers={"Authorization": auth, "Accept": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)


def is_video(att):
    return (att.get("mimeType") or "").startswith("video/") or os.path.splitext(att.get("filename", ""))[1].lower() in VIDEO_EXT


def list_attachments(creds, key, timeout=10):
    fake = os.environ.get("JIRA_MEDIA_FAKE_ATTACHMENTS")  # tests only
    if fake:
        with open(fake) as f:
            return json.load(f)
    last = None
    for api in ("3", "2"):  # Cloud, then Server / Data Center
        try:
            with _get(f"{creds['url']}/rest/api/{api}/issue/{urllib.parse.quote(key)}?fields=attachment", creds["auth"], timeout) as r:
                data = json.load(r)
            break
        except urllib.error.HTTPError as e:
            last = e
            if e.code != 404:
                raise
    else:
        raise last
    out = []
    for a in (data.get("fields") or {}).get("attachment") or []:
        out.append({
            "id": a.get("id"),
            "filename": a.get("filename"),
            "mimeType": a.get("mimeType"),
            "size": a.get("size") or 0,
            "created": (a.get("created") or "")[:10],
            "author": (a.get("author") or {}).get("displayName"),
            "content": a.get("content"),
        })
    return out


def _safe_name(att):
    name = os.path.basename(att.get("filename") or f"attachment-{att.get('id')}")
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip() or f"attachment-{att.get('id')}"
    return name


def fetch(creds, cfg, key, atts):
    dest = os.path.join(cfg["work_dir"], key)
    os.makedirs(dest, exist_ok=True)
    results, names = [], set()
    for a in atts:
        name = _safe_name(a)
        if name in names:  # two attachments with one file name
            stem, ext = os.path.splitext(name)
            name = f"{stem}-{a.get('id')}{ext}"
        names.add(name)
        path = os.path.join(dest, name)
        mb = a["size"] / 1e6
        if mb > cfg["max_mb"]:
            results.append({"file": name, "status": f"skipped: {mb:.1f} MB > max_mb {cfg['max_mb']:g}"})
            continue
        if os.path.exists(path) and os.path.getsize(path) == a["size"]:
            results.append({"file": path, "status": "already here"})
            continue
        tmp = f"{path}.part{os.getpid()}"  # two sessions fetching one issue must not share it
        with _get(a["content"], creds["auth"], 120) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        got = os.path.getsize(tmp)
        if a["size"] and got != a["size"]:
            os.remove(tmp)
            results.append({"file": name, "status": f"FAILED: got {got} bytes, Jira says {a['size']}"})
            continue
        os.replace(tmp, path)
        results.append({"file": path, "status": f"downloaded {mb:.1f} MB"})
    return results


# ---------------------------------------------------------------- frames

def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def probe(path):
    r = _run(["ffprobe", "-v", "error", "-show_entries",
              "format=duration:stream=codec_type,width,height:stream_tags=rotate:stream_side_data=rotation",
              "-of", "json", path])
    if r.returncode != 0:
        die(f"ffprobe failed on {path}: {r.stderr.strip()[:300]}")
    d = json.loads(r.stdout)
    dur = float(d.get("format", {}).get("duration") or 0)
    vids = [s for s in d.get("streams", []) if s.get("codec_type") == "video" and s.get("width")]
    has_audio = any(s.get("codec_type") == "audio" for s in d.get("streams", []))
    w, h = (vids[0]["width"], vids[0]["height"]) if vids else (0, 0)
    if vids:
        # a phone video stores its rotation as a tag (old) or a display matrix (new);
        # ffmpeg applies it when decoding, so the tiles come out upright
        rot = [str((vids[0].get("tags") or {}).get("rotate", "0"))]
        rot += [str(sd.get("rotation")) for sd in vids[0].get("side_data_list") or [] if "rotation" in sd]
        if any(x.lstrip("-") in ("90", "270") for x in rot):
            w, h = h, w
    return {"duration": dur, "width": w, "height": h, "audio": has_audio}


def _mmss(t):
    m, s = divmod(t, 60)
    return f"{int(m):02d}:{s:04.1f}"


_DRAWTEXT = None


def _has_drawtext():
    global _DRAWTEXT
    if _DRAWTEXT is None:
        r = _run(["ffmpeg", "-hide_banner", "-filters"])
        _DRAWTEXT = bool(re.search(r"\bdrawtext\b", r.stdout))
    return _DRAWTEXT


MAX_SHEET_H = 2700  # px; a taller sheet is shrunk by the image reader until its text is gone


def _crop_filter(crop):
    """`x,y,w,h` as fractions of the frame (0-1) -> an ffmpeg crop, or ''."""
    if not crop:
        return "", 1.0
    try:
        x, y, w, h = (float(v) for v in crop.split(","))
    except ValueError:
        die("--crop takes x,y,w,h as fractions of the frame, e.g. 0.3,0.1,0.4,0.8", 2)
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x + 1e-9 and 0 < h <= 1 - y + 1e-9):
        die("--crop must stay inside the frame: 0 <= x, y and x + w, y + h <= 1", 2)
    return f"crop=iw*{w}:ih*{h}:iw*{x}:ih*{y},", h / w


def _sheet(path, out_png, start, length, fps, aspect, cols, crop=None):
    """One contact sheet, tiles left to right, top to bottom. Returns the png and the
    time of every tile (ffmpeg builds without drawtext cannot stamp the tiles).
    `aspect` = height / width of one (uncropped) frame."""
    crop_vf, crop_aspect = _crop_filter(crop)
    n = max(1, math.ceil(length * fps - 1e-6))
    rows = max(1, math.ceil(n / cols))
    cols = min(cols, n)
    width = 2400 // cols
    stamp = ""
    if _has_drawtext():
        # setpts restores the source clock, so the stamp is the time in the video
        stamp = (f"setpts=PTS+{start:.2f}/TB,drawtext=text='%{{pts\\:hms}}':x=8:y=8:fontsize={max(18, width // 14)}:"
                 f"fontcolor=yellow:box=1:boxcolor=black@0.6,")
    vf = f"fps={fps},{crop_vf}{stamp}scale={width}:-2,tile={cols}x{rows}"
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", path, "-an",
           "-vf", vf, "-frames:v", "1", out_png]
    r = _run(cmd)
    if r.returncode != 0:
        die(f"ffmpeg failed: {r.stderr.strip()[:300]}")
    return {"png": out_png, "grid": f"{cols}x{rows}", "tile_times": [_mmss(start + i / fps) for i in range(n)]}


def _sheets(path, out_base, start, length, fps, aspect, cols, crop=None):
    """Like _sheet, split into several sheets so none is taller than MAX_SHEET_H."""
    _, crop_aspect = _crop_filter(crop)
    tile_h = (2400 // cols) * aspect * crop_aspect
    per = cols * max(1, int(MAX_SHEET_H // max(tile_h, 1)))
    n = max(1, math.ceil(length * fps - 1e-6))
    out, i = [], 0
    while i < n:
        k = min(per, n - i)
        name = out_base if n <= per else f"{out_base[:-4]}-{len(out) + 1}.png"
        out.append(_sheet(path, name, start + i / fps, k / fps, fps, aspect, cols, crop))
        i += k
    return out


def audio_level(path):
    r = _run(["ffmpeg", "-v", "info", "-i", path, "-vn", "-af", "volumedetect", "-f", "null", "-"])
    mean = re.search(r"mean_volume: (-?[0-9.]+) dB", r.stderr)
    peak = re.search(r"max_volume: (-?[0-9.]+) dB", r.stderr)
    return (float(mean.group(1)) if mean else None, float(peak.group(1)) if peak else None)


def frames(path, out=None, crop=None):
    """Overview sheets of the whole video, big enough tiles to see which screen is up.
    No automatic scene detection: on a phone filmed by another camera a hand is always
    moving and a screen change scores ~0.05 (tested 2026-12-08: a relative-peak detector
    missed the one transition that mattered). The reader finds the moments here and
    zooms with `window`."""
    info = probe(path)
    out = out or os.path.splitext(path)[0] + "-frames"
    os.makedirs(out, exist_ok=True)
    dur = info["duration"]
    aspect = info["height"] / max(info["width"], 1)
    fps = 2.0 if dur <= 60 else 1.0 if dur <= 180 else 0.5
    cols = 4 if aspect * _crop_filter(crop)[1] > 1 else 3  # portrait tiles 4 wide, landscape 3
    sheets = _sheets(path, os.path.join(out, "overview.png"), 0.0, dur, fps, aspect, cols, crop)
    mean, peak = audio_level(path) if info["audio"] else (None, None)
    return {
        "video": path,
        "duration": _mmss(dur),
        "size": f"{info['width']}x{info['height']}",
        "overview_fps": fps,
        "overview": sheets,
        "audio": ("no audio track" if not info["audio"] else
                  f"audio track: mean {mean} dB, peak {peak} dB - level cannot tell speech from room noise; "
                  "transcribe it only when the reporter may narrate"),
        "zoom": f"python3 {SCRIPT} window {json.dumps(path)} <start_s> <end_s> [--fps 30 --cols 5] [--crop x,y,w,h]",
    }


# ---------------------------------------------------------------- hook

def _seen(cfg, session, key):
    d = os.path.join(cfg["work_dir"], ".seen")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, re.sub(r"[^A-Za-z0-9_-]", "_", session or "nosession"))
    keys = set()
    if os.path.exists(p):
        with open(p) as f:
            keys = set(f.read().split())
    if key in keys:
        return True
    with open(p, "a") as f:
        f.write(key + "\n")
    return False


def _log(cfg, msg):
    try:
        os.makedirs(cfg["work_dir"], exist_ok=True)
        with open(os.path.join(cfg["work_dir"], "hook.log"), "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def hook():
    """Never fails the tool call: any problem is logged and the hook stays silent."""
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    cfg = load_config(required=False)
    if not cfg:
        return 0
    tool = data.get("tool_name") or ""
    # mcp_server arrives as {"name": ..., "source": ...} (Claude Code 2026-12); a plain
    # string is accepted too, and the tool name mcp__<server>__<tool> is the fallback
    srv = data.get("mcp_server")
    server = (srv.get("name") if isinstance(srv, dict) else srv) or (tool.split("__")[1] if tool.count("__") >= 2 else "")
    if not isinstance(server, str):
        return 0
    key = ((data.get("tool_input") or {}).get("issue_key") or "").strip().upper()
    if not server or not key or server not in cfg["servers"]:
        return 0
    if _seen(cfg, data.get("session_id"), key):
        return 0
    try:
        creds = credentials(cfg, server, data.get("cwd"))
        vids = [a for a in list_attachments(creds, key, timeout=8) if is_video(a)]
    except Exception as e:  # noqa: BLE001 - a hook must not break the session
        _log(cfg, f"{server} {key}: {type(e).__name__}: {e}")
        return 0
    if not vids:
        return 0
    listed = ", ".join(f"{a['filename']} ({a['size'] / 1e6:.1f} MB, {a['created']}, {a['author']})" for a in vids)
    msg = (f"jira-media: {key} has {len(vids)} video attachment(s) on the issue or its comments: {listed}. "
           f"What they show is not in the issue text. Before you describe, reproduce or fix this issue, have them watched: "
           f"invoke the Skill tool with skill `jira-media` and args `{key} --server {server}` (add what to look for). "
           f"It runs as its own Opus agent and returns what the videos show. "
           f"Without the Skill tool: Read {os.path.join(os.path.dirname(os.path.dirname(SCRIPT)), 'SKILL.md')} and follow it; "
           f"it starts with `python3 {SCRIPT} fetch {key} --server {server}`.")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))
    return 0


# ---------------------------------------------------------------- cli

def die(msg, code=1):
    print(f"jira-media: {msg}", file=sys.stderr)
    sys.exit(code)


def _arg(args, flag, default=None):
    if flag in args:
        i = args.index(flag)
        if i + 1 >= len(args):
            die(f"{flag} needs a value", 2)
        val = args[i + 1]
        del args[i:i + 2]
        return val
    return default


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    cmd, args = argv[0], argv[1:]
    if cmd == "hook":
        return hook()
    if cmd == "config":
        cfg = load_config()
        for name in cfg["servers"]:
            try:
                c = credentials(cfg, name)
                state = f"ok ({c['url']}, {c['auth'].split()[0]})"
            except Exception as e:  # noqa: BLE001
                state = f"ERROR: {e}"
            print(f"{name}: {state}")
        print(f"work_dir: {cfg['work_dir']}  max_mb: {cfg['max_mb']:g}  config: {CONFIG_PATH}")
        return 0
    if cmd in ("list", "fetch"):
        server = _arg(args, "--server")
        show_all = "--all" in args
        args = [a for a in args if a != "--all"]
        if len(args) != 1 or not server:
            die(f"usage: {cmd} KEY --server NAME", 2)
        key = args[0].strip().upper()
        cfg = load_config()
        if server not in cfg["servers"]:
            die(f"server {server} is not in {CONFIG_PATH}", 2)
        creds = credentials(cfg, server)
        atts = list_attachments(creds, key)
        vids = atts if show_all else [a for a in atts if is_video(a)]
        if cmd == "list":
            print(json.dumps([{k: v for k, v in a.items() if k != "content"} for a in vids], indent=1, ensure_ascii=False))
            return 0
        if not vids:
            print(f"{key}: no video attachments")
            return 0
        res = fetch(creds, cfg, key, vids)
        for r in res:
            print(f"{r['status']}: {r['file']}")
        return 1 if any(r["status"].startswith("FAILED") for r in res) else 0
    if cmd == "frames":
        out = _arg(args, "--out")
        crop = _arg(args, "--crop")
        if len(args) != 1:
            die("usage: frames FILE [--out DIR] [--crop x,y,w,h]", 2)
        print(json.dumps(frames(os.path.abspath(args[0]), out, crop), indent=1, ensure_ascii=False))
        return 0
    if cmd == "window":
        fps = float(_arg(args, "--fps", "6"))
        cols = int(_arg(args, "--cols", "6"))
        crop = _arg(args, "--crop")
        out = _arg(args, "--out")
        if len(args) != 3:
            die("usage: window FILE START END [--fps 6] [--cols 6] [--crop x,y,w,h] [--out DIR]", 2)
        path, s, e = os.path.abspath(args[0]), float(args[1]), float(args[2])
        if e <= s:
            die("END must be after START", 2)
        info = probe(path)
        out = out or os.path.splitext(path)[0] + "-frames"
        os.makedirs(out, exist_ok=True)
        tag = f"window-{s:g}-{e:g}s-{cols}c" + ("-crop" if crop else "")
        print(json.dumps(_sheets(path, os.path.join(out, tag + ".png"), s, e - s, fps,
                                 info["height"] / max(info["width"], 1), cols, crop), indent=1))
        return 0
    die(f"unknown command: {cmd}", 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
