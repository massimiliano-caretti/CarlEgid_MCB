"""One address for the page and the engine (server.single_address, the owner, 2026-11-06): a phone accepted the page's
certificate but not the engine's and went round in circles. The page's server forwards /api/ to the engine."""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.request
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _module():
    spec = importlib.util.spec_from_file_location("serve_interface_single", ROOT / "interface/serve_interface.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Engine(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *args):
        return

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Engine.seen.append({"path": self.path, "xff": self.headers.get("X-Forwarded-For"),
                            "host": self.headers.get("Host"), "body": body.decode()})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()                                   # no Content-Length: a stream until the close
        for part in ("data: one\n\n", "data: two\n\n"):
            self.wfile.write(part.encode())
            self.wfile.flush()
        self.close_connection = True

    def do_GET(self):                                        # an artifact's page, with its own sandbox CSP
        Engine.seen.append({"path": self.path})
        body = b"<p>artifact</p>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Security-Policy", "sandbox allow-scripts; default-src 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _serve(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_the_page_forwards_the_engine_and_never_a_forged_address():
    module = _module()
    engine = _serve(ThreadingHTTPServer(("127.0.0.1", 0), Engine))
    handler = partial(module.InterfaceRequestHandler, engine_port=engine.server_address[1], scheme="http",
                      host_check=True, single_address=True)
    page = _serve(module.InterfaceServer(("127.0.0.1", 0), handler))
    base = f"http://127.0.0.1:{page.server_address[1]}"
    try:
        request = urllib.request.Request(f"{base}/api/chat", data=b'{"m": 1}', method="POST",
                                         headers={"X-Forwarded-For": "10.9.9.9", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10) as answer:
            assert answer.read().decode() == "data: one\n\ndata: two\n\n"
        assert Engine.seen[-1] == {"path": "/api/chat", "xff": "127.0.0.1", "host": f"127.0.0.1:{page.server_address[1]}",
                                   "body": '{"m": 1}'}                     # the forged 10.9.9.9 never reaches it
        with urllib.request.urlopen(f"{base}/a/abc/@key/", timeout=10) as answer:     # docs/ARTIFACTS.md §2
            assert answer.read() == b"<p>artifact</p>" and Engine.seen[-1] == {"path": "/a/abc/@key/"}
            assert answer.headers["Content-Security-Policy"].startswith("sandbox allow-scripts")
        with urllib.request.urlopen(f"{base}/runtime-config.json", timeout=10) as answer:
            config = json.loads(answer.read())
        assert config["engine_url"] == base and config["engine_direct_url"].endswith(f":{engine.server_address[1]}")
    finally:
        page.shutdown()
        engine.shutdown()


def test_http_at_the_https_port_is_redirected_and_https_is_served(tmp_path):
    """Live 2026-11-06: an old http://127.0.0.1:8781 bookmark at the HTTPS port failed in silence ("non accedo")."""
    import shutil
    import socket
    import ssl
    import subprocess

    import pytest

    if shutil.which("openssl") is None:
        pytest.skip("openssl not installed")
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    module = _module()
    handler = partial(module.InterfaceRequestHandler, engine_port=1, scheme="https", host_check=True)
    server = module.InterfaceServer(("127.0.0.1", 0), handler)
    server.tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.tls_context.load_cert_chain(cert, key)
    _serve(server)
    port = server.server_address[1]
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=10) as plain:
            plain.sendall(f"GET /chat?x=1 HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
            answer = plain.recv(4096).decode()
        assert answer.startswith("HTTP/1.1 301") and f"Location: https://127.0.0.1:{port}/chat?x=1" in answer
        context = ssl._create_unverified_context()
        with urllib.request.urlopen(f"https://127.0.0.1:{port}/runtime-config.json", context=context, timeout=10) as ok:
            assert "engine_url" in json.loads(ok.read())
    finally:
        server.shutdown()
