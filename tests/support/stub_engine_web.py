"""
A stand-in engine for the real web interface (index.html + main.js) in a headless browser: the interface's static
files, runtime-config.json pointing at itself, and the /api routes the page calls at load with harmless answers. The
owner is signed in, MainProfile's photo avatar is reachable (a blank page stands for the avatar app), the voice is a short tone.

A chat turn plays the shape of a real one (17/11 live turn): a tool step after a slow prefill, an answer written and
withdrawn (message_withdrawn), then the answer; /api/chat/<id>/busy and /api/chat/<id>/stream let a reopened chat
follow it again. Every /api request is recorded: GET /__log returns them, POST /__state changes the knobs (prefill,
token delay, the words the microphone "hears" next).

    with StubEngine(interface_dir) as engine:  engine.url, engine.log(), engine.set(heard="ciao MainProfile")
"""

from __future__ import annotations

import json
import math
import struct
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ANSWER = "Ciao Alex, sono contenta di sentirti oggi. Come stai? Io bene, grazie."
WITHDRAWN = "Una prima risposta che viene ritirata subito. resto"
PERSONAS = [{"id": "assistant", "person": "MainProfile", "person_full": "MainProfile Test", "builtin": True, "label": "Assistant",
             "avatar": {"character": "orb"}, "voice": "it"}]
LISTS = ("/api/conversations", "/api/models", "/api/profiles", "/api/prompts", "/api/agents", "/api/notifications",
         "/api/inbox", "/api/jobs", "/api/artifacts", "/api/projects", "/api/channels", "/api/chat-active",
         "/api/output-styles", "/api/chat-interrupted", "/api/knowledge/collections", "/api/persons")


def tone_wav(seconds: float = 0.4, rate: int = 8000) -> bytes:
    """A quiet tone, PCM 16-bit mono: what the stub's voice says."""
    frames = b"".join(struct.pack("<h", int(math.sin(i / 8) * 800)) for i in range(int(rate * seconds)))
    return (b"RIFF" + struct.pack("<I", 36 + len(frames)) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) + b"data" + struct.pack("<I", len(frames)) + frames)


def speech_wav(path: Path, rate: int = 16000) -> Path:
    """The fake microphone's input (Chrome --use-file-for-fake-audio-capture): 1 s silence, 1.5 s of 'speech', silence."""
    samples = [int(math.sin(2 * math.pi * 220 * i / rate) * 12000) if rate <= i < rate * 2.5 else 0
               for i in range(rate * 8)]
    data = b"".join(struct.pack("<h", value) for value in samples)
    path.write_bytes(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
                     + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) + b"data" + struct.pack("<I", len(data)) + data)
    return path


class _Run:
    """One turn's events, appended as they are 'written'; any number of readers follow them."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.done = False
        self.changed = threading.Condition()

    def add(self, event: dict | None) -> None:
        with self.changed:
            if event is None:
                self.done = True
            else:
                self.events.append(event)
            self.changed.notify_all()


class StubEngine:
    def __init__(self, interface: Path) -> None:
        self.interface = Path(interface)
        self.requests: list[dict] = []
        self.state = {"prefill": 0.6, "token_delay": 0.03, "heard": ""}
        self.runs: dict[str, _Run] = {}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> "StubEngine":
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()

    def log(self) -> list[dict]:
        return list(self.requests)

    def set(self, **knobs) -> None:
        self.state.update(knobs)

    # ------------------------------------------------------------------ the turn
    def _play(self, run: _Run, conversation_id: str, new: bool) -> None:
        state = self.state
        if new:
            run.add({"type": "conversation", "conversation": {"id": conversation_id, "title": "Chat", "model": "m"}})
        run.add({"type": "message_start", "message_id": "m0", "model": "m"})
        run.add({"type": "tool_call", "call_id": "t1", "name": "recall", "arguments": {}})
        time.sleep(state["prefill"])
        run.add({"type": "tool_result", "call_id": "t1", "name": "recall", "result": "ok"})
        run.add({"type": "message_end", "message": {"id": "m0", "role": "assistant", "content": ""}})
        for message_id, text in (("mw", WITHDRAWN), ("m1", ANSWER)):
            run.add({"type": "message_start", "message_id": message_id, "model": "m"})
            for word in text.split(" "):
                run.add({"type": "token", "text": word + " "})
                time.sleep(state["token_delay"])
            if message_id == "mw":
                run.add({"type": "message_withdrawn", "id": "mw"})
                run.add({"type": "message_end", "message": {"id": "mw", "role": "assistant", "content": ""}})
        run.add({"type": "message_end", "message": {"id": "m1", "role": "assistant", "content": ANSWER}})
        run.add(None)

    # ------------------------------------------------------------------ http
    def _handler(self):
        engine = self

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(engine.interface), **kwargs)

            def log_message(self, *args):
                pass

            def end_headers(self):
                self.send_header("Cache-Control", "no-store")
                super().end_headers()

            def _send(self, data: bytes, kind: str = "application/json", code: int = 200) -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _json(self, value) -> None:
                self._send(json.dumps(value).encode())

            def _body(self):
                size = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(size) if size else b""
                try:
                    return json.loads(raw or b"null")
                except ValueError:
                    return None

            def _follow(self, run: _Run) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                sent = 0
                try:
                    while True:
                        with run.changed:
                            while sent == len(run.events) and not run.done:
                                run.changed.wait(1)
                            fresh, finished = run.events[sent:], run.done      # done: every event is in the list
                        for event in fresh:
                            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                        self.wfile.flush()
                        sent += len(fresh)
                        if finished:
                            return
                except (BrokenPipeError, ConnectionResetError):          # the page let it go (another chat)
                    return

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/runtime-config.json":
                    return self._json({"engine_url": engine.url})
                if path == "/__log":
                    return self._json(engine.log())
                if path == "/__avatar.html":
                    return self._send(b"<!doctype html><title>avatar</title><body></body>", "text/html")
                if not path.startswith("/api/"):
                    return super().do_GET()
                engine.requests.append({"method": "GET", "path": path, "at": time.monotonic()})
                parts = path.split("/")
                if path.startswith("/api/chat/") and parts[-1] == "busy":
                    run = engine.runs.get(parts[3])
                    return self._json({"busy": bool(run and not run.done)})
                if path.startswith("/api/chat/") and parts[-1] == "stream":
                    return self._follow(engine.runs[parts[3]])
                if path.startswith("/api/conversations/"):
                    return self._json({"id": parts[3], "title": "Chat", "model": "m", "messages": []})
                return self._json(self._answer(path))

            def _answer(self, path: str):
                fixed = {
                    "/api/health": {"status": "ok", "ollama": True, "comfyui": False},
                    "/api/system/resources": {"gpu": {"available": False}, "ram": {"total_mb": 0}, "models": []},
                    "/api/config": {"features": ["memory", "knowledge", "voice", "self", "media"], "default_voice": "it",
                                    "assistant_name": "MainProfile", "default_model": "m"},
                    "/api/personas": PERSONAS,
                    "/api/auth/me": {"id": "u1", "username": "alex.example", "role": "admin", "is_owner": True},
                    "/api/avatar-photo": {"enabled": True, "reachable": True, "embed_url": f"{engine.url}/__avatar.html",
                                          "who": "person", "has_3d": False, "mode": "2d"},
                    "/api/personality": {"on": True, "available": True, "changed_at": 0},
                }
                if path in fixed:
                    return fixed[path]
                return [] if path in LISTS else {}

            def do_POST(self):
                path = self.path.split("?")[0]
                body = self._body()
                if path == "/__state":
                    engine.set(**(body or {}))
                    return self._json(engine.state)
                engine.requests.append({"method": self.command, "path": path, "body": body, "at": time.monotonic()})
                if path == "/api/speech/synthesize":
                    return self._send(tone_wav(), "audio/wav")
                if path == "/api/speech/transcribe":
                    heard, engine.state["heard"] = engine.state["heard"], ""
                    return self._json({"text": heard})
                if path.endswith("/interject"):
                    return self._json({"queued": True})
                if path == "/api/chat":
                    conversation_id = (body or {}).get("conversation_id") or f"c{len(engine.runs) + 1}"
                    run = engine.runs[conversation_id] = _Run()
                    threading.Thread(target=engine._play, args=(run, conversation_id, not (body or {}).get("conversation_id")),
                                     daemon=True).start()
                    return self._follow(run)
                return self._json({"ok": True})

            do_PUT = do_PATCH = do_DELETE = do_POST

        return Handler
