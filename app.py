import os

from flask import Flask, Response, abort, render_template, request, send_file
from werkzeug.security import safe_join

import og_image

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HOME_DIR = os.path.join(BASE_DIR, "home", "public")
BLOG_DIR = os.path.join(BASE_DIR, "blog", "public")

app = Flask(__name__)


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
