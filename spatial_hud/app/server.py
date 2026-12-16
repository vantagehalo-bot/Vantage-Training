"""Tiny web server for the two app modes (standard library only, runs on the CM5).

    /            start screen: pick Test (overlay) or Wearer (voice only)
    /test        overlay GUI for the team: live camera/depth overlay, radar, map, telemetry, controls, chat
    /wearer      minimal voice-first page: talk to Vantage, hear the answers, nothing else

API: /api/state, /api/world, /api/stream.mjpg, /api/frame.jpg, /api/audio?from=N, /api/scenarios,
     POST /api/say {"text", "voice"}, POST /api/control {"action", "value"}
"""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .engine import Engine

STATIC = Path(__file__).resolve().parent / "static"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


def _clean(o):
    """JSON-safe: NaN/inf -> None (browsers reject them)."""
    if isinstance(o, float):
        return o if o == o and o not in (float("inf"), float("-inf")) else None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


def make_handler(engine: Engine, fixed_mode: str = ""):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # quiet
            pass

        # -------------------------------------------------------------- helpers
        def _send(self, code: int, body: bytes, ctype: str, extra: dict = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(_clean(obj), allow_nan=False, default=str).encode(), "application/json")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 65536:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode() or "{}")
            except json.JSONDecodeError:
                return {}

        def _static(self, name: str):
            p = (STATIC / name).resolve()
            if STATIC not in p.parents or not p.is_file():
                return self._send(404, b"not found", "text/plain")
            self._send(200, p.read_bytes(), TYPES.get(p.suffix, "application/octet-stream"))

        # -------------------------------------------------------------- routes
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            u = urlparse(self.path)
            path, q = u.path, parse_qs(u.query)
            if path == "/":
                if fixed_mode:
                    self.send_response(302)
                    self.send_header("Location", "/" + fixed_mode)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                return self._static("index.html")
            if path in ("/test", "/wearer"):
                engine.control("mode", path[1:])
                return self._static(path[1:] + ".html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/api/state":
                return self._json(engine.state())
            if path == "/api/world":
                return self._json(engine.world())
            if path == "/api/scenarios":
                from ..sim.scenarios import SCENARIOS
                return self._json([dict(name=n, description=s.description) for n, s in SCENARIOS.items()])
            if path == "/api/frame.jpg":
                return self._send(200, engine.jpeg(q.get("view", [None])[0]), "image/jpeg")
            if path == "/api/audio":
                start = int(q.get("from", ["-1"])[0])
                s0, s1, data = engine.audio.read(start)
                return self._send(200, data, "application/octet-stream",
                                  {"X-Audio-Start": str(s0), "X-Audio-End": str(s1), "X-Sample-Rate": str(engine.audio.sr)})
            if path == "/api/stream.mjpg":
                return self._mjpeg(q.get("view", [None])[0])
            return self._send(404, b"not found", "text/plain")

        def do_POST(self):
            path = urlparse(self.path).path
            body = self._body()
            if path == "/api/say":
                text = str(body.get("text", ""))[:300]
                if body.get("voice"):               # hands-free microphone: wake word / follow-up rules
                    reply = engine.hear(text)
                    return self._json({"reply": reply or "", "ignored": reply is None})
                return self._json({"reply": engine.say(text), "ignored": False})
            if path == "/api/control":
                return self._json(engine.control(str(body.get("action", "")), body.get("value")))
            return self._send(404, b"not found", "text/plain")

        def _mjpeg(self, view):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            last = b""
            try:
                while True:
                    t_frame = time.perf_counter()
                    try:
                        jpg = last = engine.jpeg(view)
                    except Exception:  # noqa: BLE001 - keep the stream alive; resend the last picture
                        if not last:
                            raise
                        jpg = last
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                                     str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                    self.wfile.flush()
                    time.sleep(max(0.005, 1.0 / 20 - (time.perf_counter() - t_frame)))
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

    return H


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        import sys
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return                     # the browser closed a request (page refresh / tab closed): not an error
        super().handle_error(request, client_address)


def serve(engine: Engine, host: str = "127.0.0.1", port: int = 8765, fixed_mode: str = "", block: bool = True):
    httpd = _Server((host, port), make_handler(engine, fixed_mode))
    httpd.daemon_threads = True
    where = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}/{fixed_mode}"
    print(f"Vantage app running: {where}")
    if host == "0.0.0.0":
        print(f"  from a phone/laptop on the same network: http://{lan_ip()}:{port}/{fixed_mode}")
    if not block:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return httpd
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return httpd
