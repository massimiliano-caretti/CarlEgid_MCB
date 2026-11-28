"""Helpers reach the local engine over HTTPS or HTTP (live 2026-11-06: http-only helpers found an HTTPS engine off)."""

from __future__ import annotations

import http.server
import json
import threading

from engine.core.platform import local_engine


def _serve(body: dict):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                                    # noqa: N802
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_an_http_engine_is_still_found_after_https_is_tried():
    server = _serve({"conversation_ids": ["c1"]})
    try:
        port = server.server_address[1]
        assert json.loads(local_engine.fetch("/api/chat-active", port)) == {"conversation_ids": ["c1"]}
        assert local_engine.running(port)
    finally:
        server.shutdown()


def test_no_engine_is_off():
    server = _serve({})
    port = server.server_address[1]
    server.shutdown()
    server.server_close()
    assert not local_engine.running(port)
