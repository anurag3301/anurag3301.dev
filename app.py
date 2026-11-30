import os
import re

from flask import Flask, Response, abort, render_template, request, send_file, send_from_directory
from werkzeug.security import safe_join

import og_image
from learn import bp as learn_bp

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HOME_DIR = os.path.join(BASE_DIR, "home", "public")
BLOG_DIR = os.path.join(BASE_DIR, "blog", "public")

UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "/var/lib/noti-upload/files")
UPLOAD_ID_RE = re.compile(r"^[A-Za-z0-9]{8}$")
# Types a browser may render inline; everything else (html, svg, ...) is forced to download.
INLINE_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "mp4", "webm", "mp3", "ogg", "wav", "pdf", "txt"}

app = Flask(__name__)
app.register_blueprint(learn_bp)   # /learn: the video course (see learn/__init__.py)


def serve(root, path):
    """Serve a file (or a directory's index.html) from a built Zola site, never outside `root`."""
    target = safe_join(root, path)
    if target is None:
        abort(404)
    if os.path.isdir(target):
        target = os.path.join(target, "index.html")
    if not os.path.isfile(target):
        abort(404)
    return send_file(target)


@app.route("/", defaults={"path": "index.html"})
@app.route("/<path:path>")
def index(path):
    return serve(HOME_DIR, path)


@app.route("/classgap")
def contact_page():
    return render_template("classgap.html")


@app.route("/resume")
def get_resume():
    return send_file(os.path.join(BASE_DIR, "static", "anurag_resume.pdf"), mimetype="application/pdf")


@app.route("/blog/og-image.png")
def blog_og_image():
    png_bytes = og_image.generate(request.args.get("title", ""))
    resp = Response(png_bytes, mimetype="image/png")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.route("/blog/", defaults={"path": "index.html"})
@app.route("/blog/<path:path>")
def blog(path):
    return serve(BLOG_DIR, path)


@app.route("/f/<upload_id>/<name>")
def uploaded_file(upload_id, name):
    """Read-only, unauthenticated download of files stored by noti-upload-recv."""
    if not UPLOAD_ID_RE.match(upload_id) or name.startswith("."):
        abort(404)
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    inline = ext in INLINE_EXTS
    resp = send_from_directory(
        os.path.join(UPLOAD_DIR, upload_id),
        name,
        as_attachment=not inline,
        mimetype=None if inline else "application/octet-stream",
        conditional=True,
        max_age=3600,
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if ext != "pdf":  # a sandbox CSP stops browsers' built-in PDF viewers
        resp.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp
