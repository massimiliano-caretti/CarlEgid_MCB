"""
An OpenAI-compatible chat endpoint over Ollama's native API, for another tool under comparison (PC-1.3: OpenHands in
its container). Two reasons: Ollama here listens on 127.0.0.1 only, which a container on Docker's bridge cannot
reach, and Ollama's OpenAI endpoint cannot set the context length, while OpenHands needs at least 22k tokens and the
shared Ollama must not be restarted with another default. The proxy listens on the address given (Docker's bridge
gateway, so only containers and this machine reach it), turns each /v1/chat/completions request into an /api/chat
request with num_ctx fitted to the prompt (never below --num-ctx, doubled when the prompt needs more, as CarlEgid's
own client fits it) and turns the answer back, tool calls included. Every call is logged as one JSON line (the task
named by the X-Bench-Task header, prompt and generated tokens, seconds, num_ctx).

    python scripts/bench/ollama_openai_proxy.py --listen 172.17.0.1:11435 --num-ctx 32768 --log calls.jsonl

Not a general proxy: no images, no embeddings; a streaming request gets the whole answer as one chunk.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OLLAMA = "http://127.0.0.1:11434"
MAX_CTX = 131072
CHARS_PER_TOKEN = 3.0              # a cautious estimate: the context is fitted before the tokens are counted
OPTION_KEYS = {"temperature": "temperature", "top_p": "top_p", "seed": "seed", "stop": "stop",
               "max_tokens": "num_predict", "max_completion_tokens": "num_predict",
               "presence_penalty": "presence_penalty", "frequency_penalty": "frequency_penalty"}


def text_of(content) -> str:
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content or "")


def to_ollama(body: dict, base_ctx: int, pinned: int = 0) -> dict:
    """The /api/chat request of an OpenAI chat-completions body (num_ctx never below `pinned`, the task's largest)."""
    names: dict[str, str] = {}
    messages = []
    for message in body.get("messages") or []:
        out = {"role": message.get("role", "user"), "content": text_of(message.get("content"))}
        calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            arguments = function.get("arguments") or "{}"
            try:
                arguments = json.loads(arguments) if isinstance(arguments, str) else arguments
            except ValueError:
                arguments = {"raw": arguments}
            names[str(call.get("id"))] = function.get("name", "")
            calls.append({"function": {"name": function.get("name", ""), "arguments": arguments}})
        if calls:
            out["tool_calls"] = calls
        if message.get("role") == "tool":
            out["tool_name"] = names.get(str(message.get("tool_call_id")), message.get("name") or "")
        if message.get("reasoning_content"):
            out["thinking"] = str(message["reasoning_content"])
        messages.append(out)
    options = {target: body[source] for source, target in OPTION_KEYS.items() if body.get(source) is not None}
    estimate = int(sum(len(m["content"]) + len(json.dumps(m.get("tool_calls", ""))) for m in messages) / CHARS_PER_TOKEN
                   + len(json.dumps(body.get("tools") or [])) / CHARS_PER_TOKEN)
    num_ctx = max(base_ctx, pinned)
    while num_ctx < estimate + 4096 and num_ctx < MAX_CTX:
        num_ctx *= 2
    options["num_ctx"] = num_ctx
    request = {"model": body.get("model", ""), "messages": messages, "stream": False, "options": options}
    if body.get("tools"):
        request["tools"] = body["tools"]
    effort = body.get("reasoning_effort")
    if effort is not None:
        request["think"] = str(effort).lower() not in ("none", "off", "false")
    return request


def to_openai(reply: dict, model: str) -> dict:
    """The chat-completions answer of an /api/chat reply."""
    message = reply.get("message") or {}
    calls = [{"id": f"call_{index}_{int(time.time() * 1000) % 10**8}", "type": "function",
              "function": {"name": (call.get("function") or {}).get("name", ""),
                           "arguments": json.dumps((call.get("function") or {}).get("arguments") or {})}}
             for index, call in enumerate(message.get("tool_calls") or [])]
    out = {"role": "assistant", "content": message.get("content") or ""}
    if message.get("thinking"):
        out["reasoning_content"] = message["thinking"]
    if calls:
        out["tool_calls"] = calls
    finish = "tool_calls" if calls else ("length" if reply.get("done_reason") == "length" else "stop")
    prompt, generated = int(reply.get("prompt_eval_count") or 0), int(reply.get("eval_count") or 0)
    return {"id": f"chatcmpl-{int(time.time() * 1000)}", "object": "chat.completion", "created": int(time.time()),
            "model": model, "choices": [{"index": 0, "message": out, "finish_reason": finish}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": generated, "total_tokens": prompt + generated}}


def stream_chunks(answer: dict) -> bytes:
    """The whole answer as one server-sent chunk, then [DONE] (for a client that asked to stream)."""
    choice = answer["choices"][0]
    delta = {key: value for key, value in choice["message"].items()}
    if "tool_calls" in delta:
        delta["tool_calls"] = [{**call, "index": index} for index, call in enumerate(delta["tool_calls"])]
    chunk = {"id": answer["id"], "object": "chat.completion.chunk", "created": answer["created"],
             "model": answer["model"], "choices": [{"index": 0, "delta": delta,
                                                    "finish_reason": choice["finish_reason"]}],
             "usage": answer["usage"]}
    return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()


class Proxy(BaseHTTPRequestHandler):
    upstream, base_ctx, log_path, lock = OLLAMA, 32768, "", threading.Lock()
    pinned: dict[str, int] = {}

    def log_message(self, *args):                       # quiet: the JSON log says what happened
        return

    def _send(self, code: int, payload: bytes, kind: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):                                   # noqa: N802 - the http.server API
        if self.path.rstrip("/").endswith("/models"):
            try:
                with urllib.request.urlopen(f"{self.upstream}/v1/models", timeout=30) as response:
                    return self._send(200, response.read())
            except OSError as exc:
                return self._send(502, json.dumps({"error": str(exc)}).encode())
        return self._send(404, b'{"error": "not found"}')

    def do_POST(self):                                  # noqa: N802
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._send(404, b'{"error": "not found"}')
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        task = self.headers.get("X-Bench-Task", "")
        with self.lock:                                 # one context per task: it grows, never shrinks (no reload)
            request = to_ollama(body, self.base_ctx, self.pinned.get(task, 0))
            self.pinned[task] = request["options"]["num_ctx"]
        started, entry = time.time(), {"task": task, "model": request["model"],
                                       "num_ctx": request["options"]["num_ctx"], "think": request.get("think")}
        try:
            call = urllib.request.Request(f"{self.upstream}/api/chat", data=json.dumps(request).encode(),
                                          headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(call, timeout=1800) as response:
                reply = json.loads(response.read().decode())
            answer = to_openai(reply, body.get("model", ""))
            message = answer["choices"][0]["message"]
            entry.update(prompt_tokens=answer["usage"]["prompt_tokens"], generated=answer["usage"]["completion_tokens"],
                         done_reason=reply.get("done_reason"), tool_calls=len(message.get("tool_calls") or []),
                         thought_chars=len(message.get("reasoning_content") or ""),
                         load_s=round((reply.get("load_duration") or 0) / 1e9, 2))
            if body.get("stream"):
                self._send(200, stream_chunks(answer), "text/event-stream")
            else:
                self._send(200, json.dumps(answer).encode())
        except (OSError, ValueError, urllib.error.HTTPError) as exc:
            entry["error"] = str(exc)[:300]
            self._send(502, json.dumps({"error": {"message": str(exc)[:300], "type": "upstream"}}).encode())
        entry["seconds"] = round(time.time() - started, 2)
        entry["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        if self.log_path:
            with self.lock, open(self.log_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - a server
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--listen", default="127.0.0.1:11435", help="host:port to listen on")
    parser.add_argument("--ollama", default=OLLAMA)
    parser.add_argument("--num-ctx", type=int, default=32768, help="the smallest context of a call")
    parser.add_argument("--log", default="", help="append one JSON line per call to this file")
    args = parser.parse_args(argv)
    host, port = args.listen.rsplit(":", 1)
    Proxy.upstream, Proxy.base_ctx, Proxy.log_path = args.ollama.rstrip("/"), args.num_ctx, args.log
    server = ThreadingHTTPServer((host, int(port)), Proxy)
    print(f"listening on {args.listen} -> {args.ollama} (num_ctx from {args.num_ctx})", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
