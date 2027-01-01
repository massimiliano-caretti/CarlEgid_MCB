"""
The HTTP side of the T54 client matrix (scripts/dev/client_matrix.py): one engine reached over HTTP, a /api/chat turn
read over SSE (permissions answered, early close, stop mid-turn), uploads, and the wait while a person chats on the
live CarlEgid (the shared GPU is theirs first; the live engine is only asked, never driven).
"""

from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request
import uuid

CONTEXT = ssl._create_unverified_context()
CODE_WORD = "PELICAN-4471"
# Only asked whether someone chats (the GPU is theirs first): over https or plain http, as server.tls set it
LIVE_ENGINE = ("https://127.0.0.1:8780", "http://127.0.0.1:8780")
YIELD_POLL_S = 15


def yield_to_live_chat() -> None:
    """Waits while a person chats on the live CarlEgid (the shared GPU is theirs); never touches the live engine."""
    while True:
        active = live_chats()
        if not active:
            return
        print(f"  waiting: {len(active)} chat(s) in progress on the live CarlEgid", flush=True)
        time.sleep(YIELD_POLL_S)


def live_chats() -> list:
    """The chats in progress on the live CarlEgid; [] when it is not running (scripts/training/lora_backend_bench.py)."""
    for number, base in enumerate(LIVE_ENGINE):
        try:
            with urllib.request.urlopen(base + "/api/chat-active/all", timeout=5, context=CONTEXT) as response:
                return list(json.loads(response.read() or b"{}").get("conversation_ids") or [])
        except urllib.error.URLError as exc:
            # an https call to a plain engine fails at once with an SSL error: then the plain address is asked
            if number < len(LIVE_ENGINE) - 1 and isinstance(exc.reason, ssl.SSLError):
                continue
            return []                               # the live engine is not running: nobody chats
        except (OSError, ValueError):
            return []
    return []


# --------------------------------------------------------------------------- #
# HTTP and SSE
# --------------------------------------------------------------------------- #

class Engine:
    def __init__(self, url: str, token: str | None = None):
        self.url = url.rstrip("/")
        self.token = token

    def headers(self, extra: dict | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return {**headers, **(extra or {})}

    def call(self, method: str, path: str, body=None, headers: dict | None = None, timeout: float = 600,
             raw: tuple[bytes, str] | None = None) -> tuple[int, dict | str]:
        if path.startswith("/v1/") or path.startswith("/api/editor/complete"):
            yield_to_live_chat()
        data = raw[0] if raw else (json.dumps(body).encode() if body is not None else
                                   (b"" if method in ("POST", "PUT") else None))
        hdrs = self.headers(headers)
        if raw:
            hdrs["Content-Type"] = raw[1]
        request = urllib.request.Request(self.url + path, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=CONTEXT) as response:
                text = response.read().decode("utf-8", "replace")
                status = response.status
        except urllib.error.HTTPError as exc:
            text, status = exc.read().decode("utf-8", "replace"), exc.code
        try:
            return status, json.loads(text) if text else {}
        except ValueError:
            return status, text

    def turn(self, body: dict, decide=None, close_after_tokens: int = 0, stop_after_tokens: int = 0,
             headers: dict | None = None, timeout: float = 600) -> dict:
        """One /api/chat turn read over SSE: what came back, the permissions asked and how they were answered."""
        result = {"conversation_id": body.get("conversation_id"), "text": "", "tools": [], "tool_results": [],
                  "permissions": [], "errors": [], "done": False, "status": None, "events": 0, "closed_early": False,
                  "stop_sent": None}
        yield_to_live_chat()
        began = time.monotonic()
        request = urllib.request.Request(self.url + "/api/chat", data=json.dumps(body).encode(), method="POST",
                                         headers=self.headers(headers))
        try:
            response = urllib.request.urlopen(request, timeout=timeout, context=CONTEXT)
        except urllib.error.HTTPError as exc:
            result["status"] = exc.code
            result["errors"].append(exc.read().decode("utf-8", "replace")[:400])
            return result
        result["status"] = response.status
        tokens = 0
        try:
            for event in sse_events(response):
                result["events"] += 1
                kind = event.get("type")
                if kind == "conversation":
                    result["conversation_id"] = (event.get("conversation") or {}).get("id") or result["conversation_id"]
                elif kind == "token":
                    result["text"] += event.get("text", "")
                    tokens += 1
                    result.setdefault("first_token_s", round(time.monotonic() - began, 1))
                    if close_after_tokens and tokens >= close_after_tokens:
                        result["closed_early"] = True
                        break
                    if stop_after_tokens and tokens >= stop_after_tokens and result["stop_sent"] is None:
                        result["stop_sent"] = self.call("POST", f"/api/chat/{result['conversation_id']}/stop")
                elif kind == "tool_call":
                    result["tools"].append(event.get("name") or event.get("tool"))
                elif kind == "tool_result":
                    result["tool_results"].append(f"{event.get('name')} ok={event.get('ok')}: "
                                                  f"{str(event.get('output') or '')[:300]}")
                elif kind == "permission_request":
                    decision = decide(event) if decide else "deny"
                    code, answer = self.call("POST", f"/api/permissions/{event.get('request_id')}",
                                             {"decision": decision})
                    result["permissions"].append({"tool": event.get("tool"), "decision": decision, "answer": code})
                elif kind == "error":
                    result["errors"].append(str(event.get("text") or event)[:300])
                elif kind == "done":
                    result["done"] = True
        finally:
            response.close()
        result["seconds"] = round(time.monotonic() - began, 1)
        return result


def sse_events(response):
    data: list[str] = []
    for raw in response:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if data:
                try:
                    event = json.loads("\n".join(data))
                except ValueError:
                    event = None
                data = []
                if isinstance(event, dict):
                    yield event
            continue
        if line.startswith("data:"):
            data.append(line[5:].lstrip(" ") if line.startswith("data: ") else line[5:])


def json_line(line: str) -> dict | None:
    try:
        message = json.loads(line)
    except ValueError:
        return None
    return message if isinstance(message, dict) and "id" in message else None


def upload(engine: Engine, conversation_id: str, name: str, content: bytes) -> tuple[int, dict | str]:
    boundary = f"t54-{uuid.uuid4().hex}"
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="conversation_id"\r\n\r\n{conversation_id}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f"Content-Type: text/plain\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
    return engine.call("POST", "/api/files/upload", raw=(body, f"multipart/form-data; boundary={boundary}"))
