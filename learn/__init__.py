"""/learn: the Progressive Learning video course as part of anurag3301.dev.

The videos, plan and page code live in the progressive-learning checkout on this
server (LEARN_ROOT, default ~/progressive-learning), which the nightly pipeline keeps
up to date. This blueprint only serves them:

  /learn/                      course page (LEARN_ROOT/course/web/index.html)
  /learn/static/<file>         page assets
  /learn/api/library           videos found on disk + the plan (public)
  /learn/api/transcript/<t>/<id>
  /learn/media/<t>/<id>.mp4    video, with HTTP Range (seeking)
  /learn/poster/<t>/<id>.jpg   thumbnail uploaded by the PC
  /learn/api/whoami            {"auth_required": true, "authed": bool}
  /learn/api/login  (POST)     {"key": ...} -> sets the key cookie
  /learn/api/logout (POST)
  /learn/api/progress          GET / POST one record     (key cookie required)
  /learn/api/progress/merge    POST {"progress": {...}}   (key cookie required)

Watching needs no key. The key only decides where progress is kept: on the server
(cookie holds the key) or in the browser's localStorage (handled by the page).
The key is read from LEARN_KEY or the file LEARN_DATA/key; progress is stored in
LEARN_DATA/progress.json (LEARN_DATA default ~/.local/share/anurag3301-learn).
"""
import hmac
import json
import os
import re
import threading
import time
from pathlib import Path

from flask import Blueprint, abort, jsonify, make_response, redirect, request, send_file
from werkzeug.security import safe_join

try:
    import fcntl                                  # gunicorn runs several worker processes
except ImportError:                               # Windows dev runs: one process, a thread lock is enough
    fcntl = None

bp = Blueprint("learn", __name__, url_prefix="/learn")

COOKIE = "learn_key"
COOKIE_AGE = 365 * 24 * 3600
SKIP_DIRS = {"src", "temp", "plan", "course", "automation", ".git", ".claude", "node_modules"}
ID_RE = re.compile(r"^[A-Za-z0-9_\-]+$")
TOPIC_NAMES = {
    "cpp": "C++", "linux": "Linux systems programming", "arch": "Architecture & OS",
    "rust": "Rust", "crypto": "Crypto & security", "dsa": "Data structures & algorithms", "tools": "Tooling & debugging",
    "net": "Networking",
}
DAY_RE = re.compile(r"^\*\*(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b[^*]*\*\*")
WEEK_RE = re.compile(r"^##\s+Week\s+(\d+)\s*(?:\(([^)]*)\))?\s*:?\s*(.*)$")
ITEM_RE = re.compile(r"^-\s+\[( |x|X)\]\s+`([^`]+)`:\s*\*\*(.+?)\*\*\s*(.*)$")
_tlock = threading.Lock()


# ------------------------------------------------------------------ configuration
def root() -> Path:
    return Path(os.environ.get("LEARN_ROOT", Path.home() / "progressive-learning"))


def web_dir() -> Path:
    return Path(os.environ.get("LEARN_WEB", root() / "course" / "web"))


def data_dir() -> Path:
    return Path(os.environ.get("LEARN_DATA", Path.home() / ".local" / "share" / "anurag3301-learn"))


def configured_key():
    key = os.environ.get("LEARN_KEY")
    if not key:
        f = data_dir() / "key"
        key = f.read_text(encoding="utf-8").strip() if f.is_file() else ""
    return key or None


# ------------------------------------------------------------------ library (from disk)
def topic_of(vid):
    m = re.match(r"^([a-z]+)\d", vid)
    return m.group(1) if m else None


def read_title(topic, vid):
    t = root() / "src" / topic / vid / "TITLE"
    return t.read_text(encoding="utf-8").strip() if t.is_file() else vid.replace("_", " ")


def discover_videos():
    out, r = {}, root()
    if not r.is_dir():
        return out
    for d in sorted(p for p in r.iterdir() if p.is_dir()):
        if d.name in SKIP_DIRS or d.name.startswith("."):
            continue
        for f in sorted(d.glob("*.mp4")):
            vid = f.stem
            if not ID_RE.match(vid):
                continue
            st = f.stat()
            out[vid] = {
                "id": vid, "topic": d.name, "title": read_title(d.name, vid),
                "src": f"media/{d.name}/{f.name}", "poster": f"poster/{d.name}/{vid}.jpg",
                "size": st.st_size, "mtime": int(st.st_mtime),
                "transcript": (r / "src" / d.name / vid / "transcript.md").is_file(),
            }
    return out


def parse_plans():
    days = []
    for pf in sorted((root() / "plan").glob("PLAN-*.md")):
        week = wtitle = wdates = None
        cur = None
        for line in pf.read_text(encoding="utf-8").splitlines():
            m = WEEK_RE.match(line)
            if m:
                week, wdates, wtitle = int(m.group(1)), m.group(2) or "", m.group(3).strip()
                continue
            m = DAY_RE.match(line)
            if m and week is not None:
                dm = re.search(r"\((\d{4}-\d{2}-\d{2})\)", line)
                cur = {"plan": pf.stem, "week": week, "week_title": wtitle, "dates": wdates,
                       "day": m.group(1), "date": dm.group(1) if dm else None, "items": []}
                days.append(cur)
                continue
            m = ITEM_RE.match(line)
            if m and cur is not None:
                cur["items"].append({"id": m.group(2), "topic": topic_of(m.group(2)),
                                     "title": m.group(3).strip().rstrip("."), "desc": m.group(4).strip()})
    return days


def library():
    vids, days = discover_videos(), parse_plans()
    planned = {it["id"]: {**it, "day_index": i} for i, d in enumerate(days) for it in d["items"]}
    topics = {}
    for vid, v in vids.items():
        topics.setdefault(v["topic"], set()).add(vid)
    for vid, it in planned.items():
        if it["topic"]:
            topics.setdefault(it["topic"], set()).add(vid)
    order = list(TOPIC_NAMES)
    topic_list = [{"id": t, "name": TOPIC_NAMES.get(t, t),
                   "videos": sorted(topics[t], key=lambda x: (planned.get(x, {}).get("day_index", 10**6), x))}
                  for t in sorted(topics, key=lambda x: (order.index(x) if x in order else 99, x))]
    # "today" depends on the viewer's progress, which the page computes itself
    return {"videos": vids, "planned": planned, "days": days, "topics": topic_list,
            "today": 0 if days else None, "generated": int(time.time())}


# ------------------------------------------------------------------ progress store
def _progress_file():
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "progress.json"


def load_progress():
    try:
        return json.loads(_progress_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def update_progress(fn):
    """Read-modify-write under a lock that also holds across gunicorn workers."""
    pf = _progress_file()
    with _tlock, open(pf.with_suffix(".lock"), "w") as lk:
        if fcntl:
            fcntl.flock(lk, fcntl.LOCK_EX)
        data = load_progress()
        result = fn(data)
        tmp = pf.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, pf)
        return result


def apply_patch(rec, body):
    now = int(time.time())
    if "watched" in body:
        rec["watched"] = bool(body["watched"])
        rec["watched_at"] = now if rec["watched"] else None
    if "position" in body:
        rec["position"] = max(0.0, float(body["position"]))
    if "duration" in body:
        rec["duration"] = max(0.0, float(body["duration"]))
    rec["updated"] = now
    return rec


def merge_record(cur, new):
    """Combine two devices' views of one video: watched wins, newest position wins."""
    out = dict(cur)
    if new.get("watched") and not cur.get("watched"):
        out["watched"], out["watched_at"] = True, new.get("watched_at") or int(time.time())
    if new.get("updated", 0) > cur.get("updated", 0):
        for k in ("position", "duration"):
            if k in new:
                out[k] = max(0.0, float(new[k]))
        out["updated"] = int(new["updated"])
    return out


# ------------------------------------------------------------------ auth helpers
def authed():
    key = configured_key()
    got = request.cookies.get(COOKIE, "")
    return bool(key) and hmac.compare_digest(got.encode(), key.encode())


def same_origin():
    """Writes must come from this site's own page (Origin absent or matching)."""
    origin = request.headers.get("Origin")
    return origin is None or origin.rstrip("/") == request.host_url.rstrip("/")


def no_store(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------------------------------------------------ routes: page + files
@bp.route("")
def bare():
    return redirect("/learn/", code=308)


@bp.route("/")
def index():
    f = web_dir() / "index.html"
    if not f.is_file():
        abort(404)
    return no_store(send_file(f, mimetype="text/html"))


@bp.route("/static/<path:name>")
def static_file(name):
    target = safe_join(str(web_dir()), name)
    if target is None or not os.path.isfile(target):
        abort(404)
    resp = send_file(target, conditional=True, max_age=300)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.route("/media/<topic>/<name>")
def media(topic, name):
    if topic in SKIP_DIRS or not ID_RE.match(topic) or not re.fullmatch(r"[A-Za-z0-9_\-]+\.mp4", name):
        abort(404)
    target = safe_join(str(root()), topic, name)
    if target is None or not os.path.isfile(target):
        abort(404)
    # conditional=True gives Range/206 support, so the player can seek
    return send_file(target, mimetype="video/mp4", conditional=True, max_age=3600)


@bp.route("/poster/<topic>/<vid>.jpg")
def poster(topic, vid):
    if not (ID_RE.match(topic) and ID_RE.match(vid)):
        abort(404)
    target = safe_join(str(root()), "temp", "course", "posters", topic, f"{vid}.jpg")
    if target is None or not os.path.isfile(target):
        abort(404)
    return send_file(target, mimetype="image/jpeg", conditional=True, max_age=3600)


# ------------------------------------------------------------------ routes: API
@bp.route("/api/library")
def api_library():
    return no_store(jsonify(library()))


@bp.route("/api/transcript/<topic>/<vid>")
def api_transcript(topic, vid):
    if not (ID_RE.match(topic) and ID_RE.match(vid)):
        abort(404)
    target = safe_join(str(root()), "src", topic, vid, "transcript.md")
    if target is None or not os.path.isfile(target):
        abort(404)
    return send_file(target, mimetype="text/markdown")


@bp.route("/api/whoami")
def api_whoami():
    return no_store(jsonify({"auth_required": True, "authed": authed()}))


@bp.route("/api/login", methods=["POST"])
def api_login():
    if not same_origin():
        abort(403)
    body = request.get_json(silent=True) or {}
    key, given = configured_key(), str(body.get("key", ""))
    if not key or not given or not hmac.compare_digest(given.encode(), key.encode()):
        time.sleep(0.4)                              # slow down guessing
        return no_store(jsonify({"error": "bad key"})), 401
    resp = no_store(jsonify({"ok": True}))
    resp.set_cookie(COOKIE, key, max_age=COOKIE_AGE, path="/learn", secure=request.is_secure,
                    httponly=True, samesite="Strict")
    return resp


@bp.route("/api/logout", methods=["POST"])
def api_logout():
    if not same_origin():
        abort(403)
    resp = no_store(jsonify({"ok": True}))
    resp.delete_cookie(COOKIE, path="/learn", secure=request.is_secure, httponly=True, samesite="Strict")
    return resp


@bp.route("/api/progress", methods=["GET", "POST"])
def api_progress():
    if not authed():
        return no_store(jsonify({"error": "key required"})), 401
    if request.method == "GET":
        return no_store(jsonify(load_progress()))
    if not same_origin():
        abort(403)
    body = request.get_json(silent=True) or {}
    vid = str(body.get("id", ""))
    if not ID_RE.match(vid):
        return jsonify({"error": "bad id"}), 400
    def patch(data):
        data[vid] = apply_patch(dict(data.get(vid, {})), body)
        return data[vid]
    try:
        rec = update_progress(patch)
    except (TypeError, ValueError):
        return jsonify({"error": "bad value"}), 400
    return no_store(jsonify({"ok": True, "record": rec}))


@bp.route("/api/progress/merge", methods=["POST"])
def api_progress_merge():
    if not authed():
        return no_store(jsonify({"error": "key required"})), 401
    if not same_origin():
        abort(403)
    incoming = (request.get_json(silent=True) or {}).get("progress", {})
    if not isinstance(incoming, dict):
        return jsonify({"error": "bad body"}), 400
    good = {k: v for k, v in incoming.items() if ID_RE.match(str(k)) and isinstance(v, dict)}

    def merge(data):
        for vid, rec in good.items():
            data[vid] = merge_record(data.get(vid, {}), rec)
        return len(good)
    try:
        n = update_progress(merge)
    except (TypeError, ValueError):
        return jsonify({"error": "bad value"}), 400
    return no_store(jsonify({"ok": True, "merged": n}))
