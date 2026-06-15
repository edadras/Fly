#!/usr/bin/env python3
"""
Flight tracker — standard-library HTTP server.

Serves a small JSON API plus the static front-end, and runs a background
monitor that polls FlightRadar24 every 15 minutes.

Run:
    python3 server.py            # http://localhost:8000
    FLY_DEMO=1 python3 server.py # offline demo data
    PORT=9000 python3 server.py

No third-party dependencies.
"""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, unquote

import fr24
from store import Store
from monitor import Monitor, CHECK_INTERVAL

HERE = os.path.dirname(os.path.abspath(__file__))
FRONTEND = os.path.join(HERE, "frontend")
PORT = int(os.environ.get("PORT", "8000"))

store = Store()
monitor = Monitor(store, interval=CHECK_INTERVAL)

_STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "FlyTracker/1.0"

    # --- helpers -------------------------------------------------------- #
    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def _static(self, path):
        entry = _STATIC.get(path)
        if not entry:
            self._json({"error": "not found"}, 404)
            return
        filename, ctype = entry
        full = os.path.join(FRONTEND, filename)
        try:
            with open(full, "rb") as f:
                body = f.read()
        except OSError:
            self._json({"error": "missing asset"}, 404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):  # quieter logs
        return

    # --- routes --------------------------------------------------------- #
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/state":
            state = store.snapshot_all()
            state["config"] = {
                "interval": monitor.interval,
                "demo": fr24.DEMO,
            }
            self._json(state)
        elif path in _STATIC:
            self._static(path)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/flights":
            body = self._read_json()
            number = fr24.normalize_number(body.get("number", ""))
            if not number:
                return self._json({"error": "شماره پرواز خالی است"}, 400)
            added = store.add_flight(number, note=body.get("note", ""))
            if not added:
                return self._json({"error": "این پرواز قبلاً اضافه شده است"}, 409)
            # Fetch this flight immediately so the card isn't empty.
            threading.Thread(
                target=self._refresh_single, args=(number,), daemon=True
            ).start()
            return self._json({"ok": True, "number": number}, 201)

        if path == "/api/refresh":
            monitor.trigger()
            return self._json({"ok": True})

        if path == "/api/alerts/clear":
            store.clear_alerts()
            return self._json({"ok": True})

        self._json({"error": "not found"}, 404)

    def do_DELETE(self):
        path = urlparse(self.path).path
        prefix = "/api/flights/"
        if path.startswith(prefix):
            number = fr24.normalize_number(unquote(path[len(prefix):]))
            removed = store.remove_flight(number)
            return self._json({"ok": removed})
        self._json({"error": "not found"}, 404)

    @staticmethod
    def _refresh_single(number):
        flight = store.get_flight(number)
        if flight:
            try:
                monitor.refresh_one(flight)
            except Exception as e:  # noqa: BLE001
                print(f"[server] immediate refresh failed: {e}")


def main():
    monitor.start()
    httpd = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    mode = "DEMO (synthetic data)" if fr24.DEMO else "live FlightRadar24"
    print(f"✈  Flight tracker running on http://localhost:{PORT}  [{mode}]")
    print(f"   Checking flights every {monitor.interval // 60} minutes.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down…")
    finally:
        monitor.stop()
        httpd.shutdown()


if __name__ == "__main__":
    main()
