"""
Signed outbound webhooks (engine/integrations/webhooks.py) to a REAL receiver: an HTTP server this test opens on
127.0.0.1 (the port the trial picked in 8790-8796), reached over a real socket with the engine's own client (no mock
transport): off sends nothing; on, an endpoint created with "allow local network" gets the signed event, the
receiver checks the signature with the reference verify_signature() and refuses a replayed copy; an endpoint created
WITHOUT "allow local network" is refused before any connection; a 503 is retried and the attempts are bounded.
"""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Receiver:
    def __init__(self, port: int, secret_of):
        self.seen: list[dict] = []
        self.statuses: list[int] = []
        self.secret_of = secret_of
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):                                   # noqa: N802 - http.server's name
                from engine.integrations.webhooks import SIGNATURE_HEADER, TIMESTAMP_HEADER, verify_signature

                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path = self.path.strip("/")
                secret = receiver.secret_of(path)
                valid = verify_signature(secret, self.headers.get(TIMESTAMP_HEADER, ""),
                                         self.headers.get(SIGNATURE_HEADER, ""), body)
                status = receiver.statuses.pop(0) if receiver.statuses else (204 if valid else 401)
                receiver.seen.append({"path": path, "valid": valid, "body": json.loads(body or b"{}"),
                                      "headers": dict(self.headers), "status": status, "raw": body})
                self.send_response(status)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def _task(endpoint_ids: list[str]) -> dict:
    return {"id": "task1", "title": "Morning digest", "user_id": None, "webhooks": endpoint_ids}


def test_webhooks_to_a_real_receiver(standin, services, monkeypatch):
    from engine.integrations import webhooks

    real_sleep = asyncio.sleep
    monkeypatch.setattr(webhooks.asyncio, "sleep", lambda seconds: real_sleep(0))         # no back-off wait
    port = int(standin["receiver_port"])
    secrets: dict[str, str] = {}
    local, local_secret = services.webhooks.create("receiver", f"http://127.0.0.1:{port}/local", allow_lan=True)
    strict, strict_secret = services.webhooks.create("strict", f"http://127.0.0.1:{port}/strict")
    secrets.update({"local": local_secret, "strict": strict_secret})
    with Receiver(port, lambda path: secrets.get(path, "")) as receiver:
        off = asyncio.run(webhooks.notify_automation(services, _task([local["id"]]), "completed", "c1"))
        assert off == [] and receiver.seen == []                                      # off: nothing is sent
        services.settings.integrations["webhooks"] = {"enabled": True, "max_attempts": 3, "timeout_s": 10}
        sent = asyncio.run(webhooks.notify_automation(services, _task([local["id"], strict["id"]]), "completed",
                                                      "c1"))
        assert sent[0] == "ok (204)", sent
        assert sent[1].startswith("refused"), sent                                    # this computer: not allowed
        assert len(receiver.seen) == 1 and receiver.seen[0]["valid"]
        event = receiver.seen[0]
        assert event["body"]["event"] == webhooks.EVENT_COMPLETED and local_secret not in event["raw"].decode()
        replay = webhooks.verify_signature(local_secret, event["headers"][webhooks.TIMESTAMP_HEADER],
                                           event["headers"][webhooks.SIGNATURE_HEADER], event["raw"],
                                           now=float(event["headers"][webhooks.TIMESTAMP_HEADER]) + 3600)
        assert replay is False                                                        # a late copy is refused
        receiver.statuses = [503, 503, 503, 503]
        retried = asyncio.run(webhooks.notify_automation(services, _task([local["id"]]), "failed", "c1"))
        assert retried == ["HTTP 503"] and len(receiver.seen) == 1 + 3                # bounded: 3 attempts
