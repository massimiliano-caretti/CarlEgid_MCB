"""
A counting pass-through in front of Ollama for one trial (perf-1c-next-cut): the trial's staging copy gets
ollama.base_url = this proxy, every request is forwarded unchanged to the real Ollama (streams streamed, a request the
engine drops is dropped upstream too) and counted by kind:

  summary   a chat request whose prompt is the short-term memory's summary prompt (engine/memory/short_term_memory.py
            SUMMARY_PROMPT; tests/tooling/test_trial_next_cut.py checks the mark still matches it)
  model     any other /api/chat, /api/generate or OpenAI-style completion with something to read (a turn's steps,
            side calls, a cache re-read)
  embed     embeddings
  other     the rest (tags, show, ps, version, a load or unload with nothing to read)

Per request: its kind, seconds and Ollama's own prompt_eval_count / eval_count (the prompt tokens really read, the
tokens written) from the final record; with `inspect`, what it returns for a model request's JSON body too (the trial's
next_cut_budget.request_shape: the window and the fixed prompt the copy sent). Only loopback: it listens on 127.0.0.1 on a port the system picks (never
8770-8779, never the live app's ports); nothing is kept but counts. Behind it the copy's engine sees Ollama on another
port: its own wait for other programs is off in every trial copy (residency.external_wait_s=0), and only its stall
diagnosis texts may name its Ollama's runner as another server's; the same in both arms.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

SUMMARY_MARK = "You are the memory module of an assistant. Update the SUMMARY of a conversation."
MODEL_PATHS = ("/api/chat", "/api/generate", "/v1/chat/completions", "/v1/completions")
EMBED_PATHS = ("/api/embed", "/api/embeddings", "/v1/embeddings")
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "proxy-connection", "upgrade", "te",
       "trailer"}
TAIL_BYTES = 65536
FORBIDDEN_PORTS = range(8770, 8780)


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):                          # OpenAI parts
        return " ".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return ""


def classify(path: str, body: bytes) -> str:
    path = path.split("?", 1)[0]
    if path in EMBED_PATHS:
        return "embed"
    if path not in MODEL_PATHS:
        return "other"
    try:
        request = json.loads(body or b"{}")
    except ValueError:
        return "model"
    if not isinstance(request, dict):
        return "model"
    messages = request.get("messages") or []
    texts = [_text(m.get("content")) for m in messages if isinstance(m, dict)] if isinstance(messages, list) else []
    prompt = str(request.get("prompt") or "")
    if not any(texts) and not prompt:
        return "other"                                     # a load / unload: nothing to read
    if any(text.lstrip().startswith(SUMMARY_MARK) for text in texts) or prompt.lstrip().startswith(SUMMARY_MARK):
        return "summary"
    return "model"


def final_record(tail: bytes) -> dict:
    """Ollama's last record (done: true) in the end of a reply: one JSON body or NDJSON lines."""
    for line in reversed(tail.splitlines()):
        line = line.strip()
        if line.startswith(b"data:"):
            line = line[5:].strip()
        if not line.startswith(b"{"):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and (record.get("done") or "prompt_eval_count" in record):
            return record
    return {}


class CountingProxy:
    def __init__(self, upstream: str = "http://127.0.0.1:11434", host: str = "127.0.0.1", port: int = 0,
                 clock=time.monotonic, inspect=None):
        parts = urlsplit(upstream)
        self.upstream = (parts.hostname or "127.0.0.1", parts.port or 11434)
        self.clock = clock
        self.inspect = inspect                             # model request JSON -> extra fields of its record
        self.records: list[dict] = []
        self.lock = threading.Lock()
        self.busy = 0
        self.last_activity = clock()
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):                  # quiet: the counts are the record
                pass

            def _forward(self):
                proxy.forward(self)

            do_GET = do_POST = do_DELETE = do_HEAD = do_PUT = _forward

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.server.daemon_threads = True
        if self.server.server_address[1] in FORBIDDEN_PORTS:
            self.server.server_close()
            raise RuntimeError("the counting proxy got a port in 8770-8779: refused")
        self.thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> str:
        self.thread = threading.Thread(target=self.server.serve_forever, name="count-proxy", daemon=True)
        self.thread.start()
        return self.url

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # ------------------------------------------------------------------ the counts
    def snapshot(self) -> dict:
        """The counts so far (a later snapshot minus an earlier one = what happened between)."""
        with self.lock:
            records = list(self.records)
        kinds = Counter(record["kind"] for record in records)
        model = [record for record in records if record["kind"] in ("summary", "model")]
        return {"summary": kinds.get("summary", 0), "model": kinds.get("model", 0) + kinds.get("summary", 0),
                "embed": kinds.get("embed", 0), "other": kinds.get("other", 0),
                "prompt_tokens": sum(record.get("prompt_tokens") or 0 for record in model),
                "summary_prompt_tokens": sum(record.get("prompt_tokens") or 0 for record in model
                                             if record["kind"] == "summary"),
                "output_tokens": sum(record.get("output_tokens") or 0 for record in model),
                "cancelled": sum(1 for record in model if record.get("cancelled")),
                "model_seconds": round(sum(record.get("seconds") or 0 for record in model), 2)}

    def mark(self) -> int:
        """A point in the records (since() gives what came after it)."""
        with self.lock:
            return len(self.records)

    def since(self, mark: int) -> list[dict]:
        with self.lock:
            return [dict(record) for record in self.records[mark:]]

    @staticmethod
    def delta(after: dict, before: dict) -> dict:
        return {key: round(value - before.get(key, 0), 2) if isinstance(value, float) else value - before.get(key, 0)
                for key, value in after.items()}

    def idle_for(self) -> float:
        """Seconds since the last GPU request (summary, model, embed) started or ended; 0 while one runs."""
        with self.lock:
            return 0.0 if self.busy else self.clock() - self.last_activity

    def wait_quiet(self, quiet_s: float, max_s: float, sleep=time.sleep, poll_s: float = 0.25) -> float:
        """After a turn: wait until no GPU request ran for quiet_s (its summary update done), at most max_s."""
        started = self.clock()
        while self.idle_for() < quiet_s and self.clock() - started < max_s:
            sleep(poll_s)
        return round(self.clock() - started, 2)

    # ------------------------------------------------------------------ one request
    def _mark(self, counted: bool, delta: int) -> None:
        if counted:
            with self.lock:
                self.busy += delta
                self.last_activity = self.clock()

    def forward(self, handler: BaseHTTPRequestHandler) -> None:
        length = int(handler.headers.get("Content-Length") or 0)
        body = handler.rfile.read(length) if length else b""
        kind = classify(handler.path, body)
        counted = kind != "other"
        record = {"kind": kind, "path": handler.path.split("?", 1)[0], "started": self.clock()}
        if self.inspect is not None and kind in ("model", "summary"):
            try:
                record.update(self.inspect(json.loads(body or b"{}")) or {})
            except Exception:                              # noqa: BLE001 - a count never fails on its extras
                pass
        self._mark(counted, 1)
        upstream = http.client.HTTPConnection(*self.upstream, timeout=1800)
        try:
            headers = {key: value for key, value in handler.headers.items() if key.lower() not in HOP}
            if body:
                headers["Content-Length"] = str(len(body))
            upstream.request(handler.command, handler.path, body=body or None, headers=headers)
            reply = upstream.getresponse()
            self._relay(handler, reply, record)
        except (BrokenPipeError, ConnectionResetError):
            record["cancelled"] = True                     # the engine dropped it: closed upstream too
        except OSError as exc:
            record["error"] = str(exc)[:200]
            try:
                handler.send_error(502, "upstream unreachable")
            except OSError:
                pass
        finally:
            upstream.close()
            record["seconds"] = round(self.clock() - record.pop("started"), 3)
            with self.lock:
                self.records.append(record)
            self._mark(counted, -1)

    def _relay(self, handler, reply, record: dict) -> None:
        handler.send_response(reply.status, reply.reason)
        for key, value in reply.getheaders():
            if key.lower() not in HOP:
                handler.send_header(key, value)
        size = reply.getheader("Content-Length")
        chunked = size is None and handler.command != "HEAD"
        if chunked:
            handler.send_header("Transfer-Encoding", "chunked")
        elif size is not None:
            handler.send_header("Content-Length", size)
        handler.end_headers()
        tail = b""
        while handler.command != "HEAD":
            piece = reply.read1(65536) if hasattr(reply, "read1") else reply.read(65536)
            if not piece:
                break
            tail = (tail + piece)[-TAIL_BYTES:]
            handler.wfile.write(f"{len(piece):X}\r\n".encode() + piece + b"\r\n" if chunked else piece)
            handler.wfile.flush()
        if chunked:
            handler.wfile.write(b"0\r\n\r\n")
            handler.wfile.flush()
        final = final_record(tail)
        record["status"] = reply.status
        record["prompt_tokens"] = int(final.get("prompt_eval_count") or 0)
        record["output_tokens"] = int(final.get("eval_count") or 0)
