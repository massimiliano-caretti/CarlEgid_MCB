"""A fake CarlEgid engine for the client tests: HTTPS with a throwaway local authority (openssl), the routes the
clients use to find it, trust it and sign in (health, the authority's certificate, login with an optional code).
BenchEngine: plain HTTP, the routes of one scripted coding turn (the bench transports, the SDK's TurnResult)."""

from __future__ import annotations

import http.server
import json
import shutil
import ssl
import subprocess
import threading
from pathlib import Path

TOKEN = "session-token-never-printed"


def authority(folder: Path) -> tuple[Path, Path, Path]:
    """(authority certificate, server chain, server key) for 127.0.0.1 / localhost, signed by a new authority."""
    openssl = shutil.which("openssl")
    folder.mkdir(parents=True, exist_ok=True)
    ca, ca_key, key, request, leaf, ext = (folder / name for name in
                                          ("ca.pem", "ca.key", "server.key", "server.csr", "server.pem", "ext"))
    run = lambda *args: subprocess.run([openssl, *args], check=True, capture_output=True)   # noqa: E731
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", str(ca_key), "-out", str(ca),
        "-subj", "/CN=test authority", "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign")
    run("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(request), "-subj", "/CN=t")
    ext.write_text("subjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=critical,CA:FALSE\n"
                   "extendedKeyUsage=serverAuth\n")
    run("x509", "-req", "-in", str(request), "-CA", str(ca), "-CAkey", str(ca_key), "-CAcreateserial",
        "-days", "2", "-extfile", str(ext), "-out", str(leaf))
    chain = folder / "chain.pem"
    chain.write_text(leaf.read_text() + ca.read_text())
    return ca, chain, key


class Engine:
    def __init__(self, folder: Path, totp: bool = False):
        self.ca, chain, key = authority(folder)
        self.seen: list[dict] = []
        self.totp = totp
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _send(self, status: int, body, kind="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):                                   # noqa: N802
                owner.seen.append({"path": self.path, "authorization": self.headers.get("Authorization")})
                if self.path == "/api/tls/authority.crt":
                    return self._send(200, owner.ca.read_bytes(), "application/x-x509-ca-cert")
                if self.path.startswith("/api/conversations"):
                    signed = self.headers.get("Authorization") == f"Bearer {TOKEN}"
                    return self._send(200, [{"id": "c1"}] if signed else [])
                return self._send(200, {"engine": "ok"})

            def do_POST(self):                                  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                owner.seen.append({"path": self.path, "body": body, "authorization": self.headers.get("Authorization")})
                if self.path == "/api/auth/logout":
                    return self._send(200, {"ok": True})
                if body.get("password") != "secret":
                    return self._send(401, {"detail": "Wrong username or password"})
                if owner.totp and body.get("code") != "123456":
                    return self._send(200, {"totp_required": True})
                return self._send(200, {"token": TOKEN, "user": {"username": body["username"],
                                                                 "display_name": "Alex Example"}})

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(chain, key)
        self.server.socket = tls.wrap_socket(self.server.socket, server_side=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"https://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class BenchEngine:
    """
    A plain-HTTP fake engine with the routes a scripted coding turn uses (the coding bench's two transports, the SDK's
    TurnResult): one chat "c1", its turn streamed from `script` (with hold=True the stream then waits for
    POST /api/chat/c1/stop, or for close()), its Run page `view` (run "r1", source "store"), its trace files and
    restore points. Every request is kept in `requests` as (method, path, body). runs / views: the chat's run list and
    the Run pages by run id (instead of the one run "r1"); resume: what GET /api/chat/c1/stream (a client
    reconnecting) streams, None = the route answers 404.
    """

    def __init__(self, script: list[dict], view: dict | None = None, traces: dict[str, bytes] | None = None,
                 checkpoints: list[dict] | None = None, messages: list[dict] | None = None, hold: bool = False,
                 runs: list[dict] | None = None, views: dict[str, dict] | None = None,
                 resume: list[dict] | None = None):
        self.script, self.view, self.traces, self.hold = script, view, traces, hold
        self.runs, self.views, self.resume = runs, views, resume
        self.checkpoints = checkpoints or []
        self.messages = messages or []
        self.requests: list[tuple[str, str, object]] = []
        self.released = threading.Event()
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _send(self, status: int, body, kind="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _body(self):
                size = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(size)) if size else None

            def _route(self, method: str):
                body = self._body() if method in ("POST", "PATCH", "PUT") else None
                path = self.path
                owner.requests.append((method, path, body))
                if path == "/api/chat" and method == "POST":
                    return self._stream()
                if path == "/api/chat/c1/stream" and method == "GET":
                    return self._stream(owner.resume) if owner.resume is not None else self._send(404, {})
                if path == "/api/version":
                    return self._send(200, {"version": "G:001.0619"})
                if path == "/api/chat/c1/stop":
                    owner.released.set()
                    return self._send(200, {"stopped": True})
                if path == "/api/conversations" and method == "POST":
                    return self._send(200, {"id": "c1"})
                if path == "/api/conversations/c1" and method == "GET":
                    return self._send(200, {"id": "c1", "messages": owner.messages})
                if path == "/api/conversations/c1/checkpoints":
                    return self._send(200, owner.checkpoints)
                if path == "/api/runs/c1" and method == "GET":
                    if owner.runs is not None:
                        return self._send(200, {"runs": owner.runs})
                    return self._send(200, {"runs": [{"id": "r1", "source": "store"}] if owner.view else []})
                if path.startswith("/api/runs/c1/run/") and owner.views is not None:
                    found = owner.views.get(path.rsplit("/", 1)[1])
                    return self._send(200, found) if found else self._send(404, {"detail": "no run"})
                if path == "/api/runs/c1/run/r1":
                    return self._send(200, owner.view) if owner.view else self._send(404, {"detail": "no run"})
                if path == "/api/traces/c1":
                    if owner.traces is None:
                        return self._send(404, {"detail": "trace off"})
                    return self._send(200, [{"name": name} for name in owner.traces])
                if path.startswith("/api/traces/c1/") and owner.traces is not None:
                    name = path.rsplit("/", 1)[1]
                    if name in owner.traces:
                        return self._send(200, owner.traces[name], "application/x-ndjson")
                    return self._send(404, {"detail": "no such trace"})
                return self._send(200, {"ok": True})

            def _stream(self, script=None):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.close_connection = True
                for event in owner.script if script is None else script:
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                    self.wfile.flush()
                if owner.hold:
                    owner.released.wait(30)
                    self.wfile.write(f"data: {json.dumps({'type': 'done'})}\n\n".encode())

            def do_GET(self):                                   # noqa: N802
                self._route("GET")

            def do_POST(self):                                  # noqa: N802
                self._route("POST")

            def do_PATCH(self):                                 # noqa: N802
                self._route("PATCH")

            def do_PUT(self):                                   # noqa: N802
                self._route("PUT")

            def do_DELETE(self):                                # noqa: N802
                self._route("DELETE")

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.released.set()
        self.server.shutdown()
        self.server.server_close()
