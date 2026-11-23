#!/usr/bin/env python3
"""Minimal port-80 responder.

The main app only binds :443 (it serves TLS directly via gunicorn), so
nothing answers HTTP-01 ACME challenges or plain-http requests. This
stdlib-only server fills that gap: it serves certbot's webroot challenge
files and 301-redirects everything else to https. Kept separate from the
Flask app so certbot renewal doesn't depend on the app being healthy, and
so it costs a few MB of RAM instead of a second full gunicorn worker pool.
"""
import http.server
import os

WEBROOT = os.environ["ACME_WEBROOT"]
PORT = int(os.environ.get("PORT", "80"))


class Handler(http.server.BaseHTTPRequestHandler):
    timeout = 10

    def do_GET(self):
        if self.path.startswith("/.well-known/acme-challenge/"):
            token = self.path.rsplit("/", 1)[-1]
            file_path = os.path.join(WEBROOT, ".well-known", "acme-challenge", token)
            if os.path.isfile(file_path):
                with open(file_path, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()
            return

        host = self.headers.get("Host", "").split(":")[0]
        self.send_response(301)
        self.send_header("Location", f"https://{host}{self.path}")
        self.end_headers()

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
