"""A fake CarlEgid engine for the client tests: HTTPS with a throwaway local authority (openssl), the routes the
clients use to find it, trust it and sign in (health, the authority's certificate, login with an optional code)."""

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
