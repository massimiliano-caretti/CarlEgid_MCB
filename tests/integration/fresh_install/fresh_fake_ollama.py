"""
A fake Ollama server for the fresh-installation check (standard library only: it runs inside the check's child
process, next to an engine copied out of the repository).

It serves, on a loopback port, what a new installation's Ollama would have after its two first pulls: the default
chat model and the embedding model of config/settings.yaml. /api/chat answers from SCRIPTS: the script of the first
marker found in the last user message, its step chosen by how many tool results follow that message (so the turn's
own calls follow the script, and an auxiliary call of the same turn, without tools, gets a plain line). A step:

    {"text": "..."}                                    the answer
    {"tools": ["edit_file", "write_file"], "args": {name: {...}}}   a call of the first of these tools the request offers
    {"hang": True}                                     the stream sends one chunk and never ends (a turn cut mid-way)

/api/embed answers a deterministic bag-of-words vector (so a document search finds the words it was asked for).
`chat_installed = False` hides the chat model (an Ollama with only the embedding model: the first-run guide's case).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EMBED_DIMENSIONS = 1024
DEFAULT_TEXT = "Done."
AUX_TEXT = "Fresh."


def embedding(text: str) -> list[float]:
    vector = [0.0] * EMBED_DIMENSIONS
    for word in re.findall(r"\w+", str(text).lower()):
        digest = hashlib.sha1(word.encode("utf-8")).digest()
        vector[int.from_bytes(digest[:4], "little") % EMBED_DIMENSIONS] += 1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector] if any(vector) else [1.0 / math.sqrt(EMBED_DIMENSIONS)] * EMBED_DIMENSIONS


def _model_card(name: str, chat_model: str) -> dict:
    if name == chat_model:
        return {"capabilities": ["completion", "vision", "tools", "thinking"], "template": "{{ .Prompt }}",
                "details": {"family": "qwen35", "parameter_size": "4.7B", "quantization_level": "Q4_K_M"},
                "model_info": {"general.architecture": "qwen35", "qwen35.context_length": 32768}}
    return {"capabilities": ["embedding"], "template": "",
            "details": {"family": "bert", "parameter_size": "566M", "quantization_level": "F16"},
            "model_info": {"general.architecture": "bert", "bert.context_length": 8192}}


class FakeOllama:
    def __init__(self, chat_model: str, embedding_model: str, scripts: dict[str, list[dict]]):
        self.chat_model, self.embedding_model = chat_model, embedding_model
        self.scripts = scripts
        self.chat_installed = True                       # False: only the embedding model is installed
        self.requests: list[dict] = []
        self.hung = threading.Event()
        self.release = threading.Event()
        self._server: ThreadingHTTPServer | None = None

    # ------------------------------------------------------------------ answers
    def models(self) -> list[str]:
        return ([self.chat_model] if self.chat_installed else []) + [self.embedding_model]

    def step_for(self, payload: dict) -> tuple[str | None, dict | None]:
        messages = payload.get("messages") or []
        # the turn's message is the last user message with a marker (the engine may add context messages after it)
        marker, asked = None, -1
        for index in range(len(messages) - 1, -1, -1):
            if messages[index].get("role") == "user":
                text = str(messages[index].get("content") or "")
                marker = next((name for name in self.scripts if name in text), None)
                if marker is not None:
                    asked = index
                    break
        if marker is None or not payload.get("tools"):
            return marker, None
        done = sum(1 for m in messages[asked + 1:] if m.get("role") == "tool")
        script = self.scripts[marker]
        return marker, (script[done] if done < len(script) else {"text": DEFAULT_TEXT})

    def message_for(self, payload: dict) -> dict:
        marker, step = self.step_for(payload)
        offered = [t.get("function", {}).get("name") for t in payload.get("tools") or []]
        messages = payload.get("messages") or []
        self.requests.append({"marker": marker, "tools": offered if marker else len(offered), "step": step and sorted(step),
                              "debug": [str(m.get("content"))[:160] for m in messages[:1] + messages[-1:]]})
        if step is None:
            return {"role": "assistant", "content": AUX_TEXT if marker is None else f"{marker} {DEFAULT_TEXT}"}
        if "tools" in step:
            name = next((tool for tool in step["tools"] if tool in offered), None)
            if name is None:
                return {"role": "assistant", "content": f"No tool of {step['tools']} was offered: {sorted(offered)}"}
            return {"role": "assistant", "content": "",
                    "tool_calls": [{"function": {"name": name, "arguments": step["args"][name]}}]}
        return {"role": "assistant", "content": step.get("text", DEFAULT_TEXT), "hang": bool(step.get("hang"))}

    # ------------------------------------------------------------------ server
    def start(self) -> str:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _json(self, body: dict, status: int = 200) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _body(self) -> dict:
                length = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(length) or b"{}") if length else {}

            def do_GET(self):
                if self.path == "/api/version":
                    return self._json({"version": "0.12.0"})
                if self.path == "/api/tags":
                    return self._json({"models": [{"name": name, "model": name, "size": 3_000_000_000,
                                                   "modified_at": "2026-11-01T10:00:00Z", "digest": name,
                                                   "details": _model_card(name, fake.chat_model)["details"]}
                                                  for name in fake.models()]})
                if self.path == "/api/ps":
                    return self._json({"models": []})
                return self._json({"error": "not found"}, 404)

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self):
                payload = self._body()
                if self.path == "/api/show":
                    name = payload.get("model") or payload.get("name")
                    if name not in fake.models():
                        return self._json({"error": f"model '{name}' not found"}, 404)
                    return self._json(_model_card(name, fake.chat_model))
                if self.path in ("/api/embed", "/api/embeddings"):
                    texts = payload.get("input", payload.get("prompt", ""))
                    texts = texts if isinstance(texts, list) else [texts]
                    vectors = [embedding(text) for text in texts]
                    return self._json({"embeddings": vectors, "embedding": vectors[0] if vectors else []})
                if self.path == "/api/generate":
                    return self._json({"model": payload.get("model"), "response": AUX_TEXT, "done": True})
                if self.path == "/api/chat":
                    if payload.get("model") not in fake.models():
                        return self._json({"error": f"model '{payload.get('model')}' not found"}, 404)
                    return self._chat(payload)
                if self.path == "/api/pull":
                    return self._json({"error": "the fresh-installation check never downloads"}, 403)
                return self._json({"error": "not found"}, 404)

            def _chat(self, payload: dict) -> None:
                message = fake.message_for(payload)
                hang = message.pop("hang", False)
                final = {"model": payload.get("model"), "created_at": "2026-11-21T10:00:00Z", "done": True,
                         "done_reason": "stop", "prompt_eval_count": 400, "eval_count": 20,
                         "prompt_eval_duration": 10_000_000, "eval_duration": 20_000_000,
                         "total_duration": 40_000_000, "load_duration": 1_000_000}
                if payload.get("stream") is False:
                    return self._json({**final, "message": message})
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()

                def chunk(body: dict) -> None:
                    data = json.dumps(body).encode() + b"\n"
                    self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                    self.wfile.flush()

                chunk({"model": payload.get("model"), "message": message, "done": False})
                if hang:
                    fake.hung.set()
                    while not fake.release.wait(0.2):     # the child process is killed here
                        time.sleep(0)
                chunk({**final, "message": {"role": "assistant", "content": ""}})
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def stop(self) -> None:
        self.release.set()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
