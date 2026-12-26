"""Multi-threaded HTTP Server with Security Headers, Origin-Checked CORS, REST API & SSE Live Stream."""

import json
import mimetypes
import queue
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict

from backend.api.router import handle_api_request
from backend.config import BASE_DIR, settings
from backend.jobs.scheduler import scheduler

FRONTEND_DIR = BASE_DIR / "frontend"


class MarketPulseHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        if args and str(args[0]).startswith("GET /api/v1/stream"):
            return
        print(f"[HTTP] {self.address_string()} - {format % args}", flush=True)

    def _send_security_and_cors_headers(self) -> None:
        origin = (self.headers.get("Origin") or "").strip()
        if origin and origin in settings.cors_origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-API-Key")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'",
        )

    def _send_json(self, status: int, data: Dict[str, Any]) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_security_and_cors_headers()
        if status == 429 and data.get("retry_after"):
            self.send_header("Retry-After", str(data["retry_after"]))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 1024 * 1024))
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _handle_sse(self) -> None:
        self.send_response(200)
        self._send_security_and_cors_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        sub = scheduler.subscribe()
        try:
            hello = f"event: connected\ndata: {json.dumps(scheduler.status())}\n\n"
            self.wfile.write(hello.encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    msg = sub.get(timeout=20)
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
        except Exception:
            pass
        finally:
            scheduler.unsubscribe(sub)

    def _serve_static(self, req_path: str) -> None:
        clean = req_path.lstrip("/") or "index.html"
        target = (FRONTEND_DIR / clean).resolve()
        if not str(target).startswith(str(FRONTEND_DIR.resolve())) or not target.exists() or target.is_dir():
            target = FRONTEND_DIR / "index.html"

        mime, _ = mimetypes.guess_type(str(target))
        content_type = mime or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type += "; charset=utf-8"

        data = target.read_bytes()
        self.send_response(200)
        self._send_security_and_cors_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        client_ip = (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()

        if method == "GET" and path == "/api/v1/stream":
            self._handle_sse()
            return

        if path.startswith("/api/"):
            body = self._read_json_body() if method in ("POST", "PUT", "PATCH") else {}
            headers = {k: v for k, v in self.headers.items()}
            status, payload = handle_api_request(method, path, query, headers, body, client_ip=client_ip)
            self._send_json(status, payload)
            return

        if method == "GET":
            self._serve_static(path)
        else:
            self._send_json(405, {"error": "Method not allowed"})

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._send_security_and_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")


def start_server() -> None:
    scheduler.start()
    server = ThreadingHTTPServer((settings.host, settings.port), MarketPulseHandler)
    print("==================================================================", flush=True)
    print("  MarketPulse AI Micro-SaaS (Hardened) is running!", flush=True)
    print(f"  Dashboard URL : http://localhost:{settings.port}", flush=True)
    print(f"  Database      : {settings.db_path}", flush=True)
    print(f"  Cron Interval : every {settings.cron_interval_seconds}s", flush=True)
    print("==================================================================", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down MarketPulse AI...", flush=True)
    finally:
        scheduler.stop()
        server.server_close()
