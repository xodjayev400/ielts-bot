"""
keepalive.py
============
Koyeb (and most free-tier hosts) sleep your container after 60 minutes
of no inbound HTTP traffic.  This module starts a tiny HTTP server on
port 8000 that answers GET / with 200 OK.

A free UptimeRobot monitor pings that URL every 5 minutes, which keeps
the container awake permanently at zero cost.

Import and call  start_keepalive()  once — it spawns a daemon thread
and returns immediately so the bot can keep running normally.
"""

import threading
from http.server import HTTPServer, BaseHTTPRequestHandler


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"OK")

    # silence the default per-request log spam
    def log_message(self, format, *args):
        pass


def start_keepalive(port: int = 8000) -> None:
    """Start the keepalive HTTP server in a background daemon thread."""
    server = HTTPServer(("0.0.0.0", port), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"🏓 Keepalive server listening on port {port}")
