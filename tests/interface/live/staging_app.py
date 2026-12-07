"""
The staging copy of the live interface checks (tests/interface/live): a throwaway CarlEgid started the way
tests/interface/smoke_app.py starts one (the export tree copied, its own empty data folder, HOME a new folder, the
engine offline), but on the staging ports 8783-8785 and while holding the staging lock, so only one staging copy
runs on this computer at a time. It never touches the live app (8780-8782) nor its data/.

    app = StagingApp(base, model="fake").start()    # the fake Ollama behind an OllamaFront
    app = StagingApp(base, model="real").start()    # the real Ollama (qwen3.5:4b only) behind an OllamaFront

OllamaFront is a small loopback proxy in front of the Ollama the engine talks to. It lets a test:
  - offer only the models of the run (the real Ollama's other models stay invisible);
  - answer the embeddings itself (the deterministic bag of words of the fake: no embedding model is loaded);
  - report a model as loaded with a chosen expiry (/api/ps), for the memory clock's countdown;
  - force a tiny context (/api/show context_length), for the /compact fallback;
  - refuse what a shared Ollama must never get from a test: pulls, deletes, copies, creations, and a request that
    unloads a model (keep_alive 0) the test did not load itself.
The payloads of the chat calls are kept (`front.chats`), so a test can check what the engine really sent.

Environment: CARLEGID_STAGING_LOCK (the lock file, default <tmp>/carlegid_staging.lock), CARLEGID_GPU_LOCK (the GPU
lock of the real-model run), CARLEGID_STAGING_LOCK_WAIT_S (how long to wait for a lock, default 1800).
CARLEGID_STAGING_SCRATCH=1 (while writing a check only): the free scratch ports of the interface smoke instead of
8783-8785 and no staging lock, exactly like tests/interface/test_new_features_smoke.py; a recorded run never sets it.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tests.interface.smoke_app import CHAT_MODEL, EMBEDDING_MODEL, SmokeApp

STAGING_PORTS = {"engine_port": 8783, "interface_port": 8784, "artifacts_port": 8785}
REAL_OLLAMA = "http://127.0.0.1:11434"
LIVE_ENGINE = ("https://127.0.0.1:8780", "http://127.0.0.1:8780")     # only read: who is chatting on the live app
REFUSED = ("/api/pull", "/api/push", "/api/delete", "/api/copy", "/api/create", "/api/blobs")
STATUS_LINE_COMMAND = "echo staging-status-line-ok"
AGENT_PYTHON = "~/miniforge3/envs/chatbot_agent/bin/python"      # the shared agent environment, only run


def lock_wait_s() -> float:
    return float(os.environ.get("CARLEGID_STAGING_LOCK_WAIT_S") or 1800)


@contextlib.contextmanager
def held(path: str | os.PathLike, what: str, wait_s: float | None = None):
    """An exclusive flock on `path`, waited for up to wait_s seconds (TimeoutError after that)."""
    deadline = time.monotonic() + (lock_wait_s() if wait_s is None else wait_s)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a")                                       # noqa: SIM115 - closed below
    try:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"the {what} lock {path} is still held by another run") from None
                time.sleep(5)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


@contextlib.contextmanager
def held_all(locks: list[tuple[str | os.PathLike, str]], wait_s: float | None = None):
    """
    Exclusive flocks on every (path, what) of `locks`, taken together: while one is busy none is kept, so a run
    waiting for the GPU never sits on the staging copy (and the other way round). TimeoutError after wait_s seconds.
    """
    deadline = time.monotonic() + (lock_wait_s() if wait_s is None else wait_s)
    handles = []
    for path, _ in locks:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        handles.append(open(path, "a"))                            # noqa: SIM115 - closed below
    try:
        while True:
            taken, busy = [], None
            for handle, (path, what) in zip(handles, locks):
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    taken.append(handle)
                except BlockingIOError:
                    busy = (path, what)
                    break
            if busy is None:
                break
            for handle in taken:
                fcntl.flock(handle, fcntl.LOCK_UN)
            if time.monotonic() > deadline:
                raise TimeoutError(f"the {busy[1]} lock {busy[0]} is still held by another run")
            time.sleep(5)
        yield
    finally:
        for handle in handles:
            with contextlib.suppress(OSError):
                fcntl.flock(handle, fcntl.LOCK_UN)
            handle.close()


def scratch() -> bool:
    return os.environ.get("CARLEGID_STAGING_SCRATCH") == "1"


def staging_lock() -> str:
    if scratch():
        return str(Path(tempfile.gettempdir()) / f"carlegid_staging_scratch_{os.getpid()}.lock")
    return os.environ.get("CARLEGID_STAGING_LOCK") or str(Path(tempfile.gettempdir()) / "carlegid_staging.lock")


def gpu_lock() -> str:
    return os.environ.get("CARLEGID_GPU_LOCK") or str(Path(tempfile.gettempdir()) / "carlegid_gpu.lock")


def live_chats_active() -> list:
    """The chats of the live CarlEgid with a turn in progress (read only; [] when it is not running)."""
    context = ssl._create_unverified_context()                   # the live app's own self-signed certificate
    for base in LIVE_ENGINE:
        try:
            with urllib.request.urlopen(base + "/api/chat-active/all", timeout=5, context=context) as answer:
                return list(json.loads(answer.read()).get("conversation_ids") or [])
        except (urllib.error.URLError, OSError, ValueError):
            continue
    return []


def wait_no_live_chat(max_wait_s: float = 600) -> bool:
    """Waits while someone chats on the live CarlEgid (the GPU is theirs then). False: still busy after max_wait_s."""
    deadline = time.monotonic() + max_wait_s
    while live_chats_active():
        if time.monotonic() > deadline:
            return False
        time.sleep(10)
    return True


def ports_busy(ports: dict[str, int]) -> list[int]:
    """The staging ports something already listens on (another staging copy left running)."""
    busy = []
    for port in ports.values():
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                busy.append(port)
    return busy


# --------------------------------------------------------------------------- #
# The front of Ollama
# --------------------------------------------------------------------------- #

class OllamaFront:
    """A loopback proxy in front of `upstream` (the fake or the real Ollama); see the module docstring."""

    def __init__(self, upstream: str, models: list[str], fake=None):
        self.upstream = upstream.rstrip("/")
        self.models = list(models)
        self.fake = fake                         # the FakeOllama behind it (its embeddings), when there is one
        self.loaded_for_s: float | None = None   # /api/ps: the chat model loaded, expiring in this many seconds
        self.tiny_context: int | None = None     # /api/show: the chat model's context_length forced to this
        self.chats: list[dict] = []              # the /api/chat payloads, in order
        self.refused: list[str] = []
        self._server: ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def _ps(self) -> dict:
        if self.loaded_for_s is None:
            return {"models": []}
        expiry = datetime.now(timezone.utc) + timedelta(seconds=self.loaded_for_s)
        return {"models": [{"name": CHAT_MODEL, "model": CHAT_MODEL, "size": 3_400_000_000, "size_vram": 3_400_000_000,
                            "digest": CHAT_MODEL, "context_length": 32768,
                            "expires_at": expiry.isoformat().replace("+00:00", "Z")}]}

    def start(self) -> str:
        front = self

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

            def _forward(self, method: str, body: bytes | None) -> None:
                request = urllib.request.Request(front.upstream + self.path, method=method, data=body,
                                                 headers={"Content-Type": "application/json"})
                try:
                    answer = urllib.request.urlopen(request, timeout=900)
                except urllib.error.HTTPError as error:
                    answer = error
                with answer:
                    self.send_response(answer.status if hasattr(answer, "status") else answer.code)
                    self.send_header("Content-Type", answer.headers.get("Content-Type") or "application/json")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    while True:
                        data = answer.read1(65536) if hasattr(answer, "read1") else answer.read(65536)
                        if not data:
                            break
                        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                if self.path == "/api/ps":
                    return self._json(front._ps())
                if self.path == "/api/tags":
                    with urllib.request.urlopen(front.upstream + "/api/tags", timeout=30) as answer:
                        tags = json.loads(answer.read())
                    tags["models"] = [m for m in tags.get("models", []) if m.get("name") in front.models
                                      or m.get("name", "").removesuffix(":latest") in front.models]
                    return self._json(tags)
                return self._forward("GET", None)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                payload = json.loads(raw or b"{}")
                if self.path.startswith(REFUSED):
                    front.refused.append(self.path)
                    return self._json({"error": "a staging copy never changes the shared Ollama"}, 403)
                name = payload.get("model") or payload.get("name")
                if self.path in ("/api/embed", "/api/embeddings"):
                    from fresh_fake_ollama import embedding
                    texts = payload.get("input", payload.get("prompt", ""))
                    vectors = [embedding(text) for text in (texts if isinstance(texts, list) else [texts])]
                    return self._json({"embeddings": vectors, "embedding": vectors[0] if vectors else []})
                if self.path in ("/api/chat", "/api/generate", "/api/show") and name not in front.models:
                    return self._json({"error": f"model '{name}' not found"}, 404)
                if str(payload.get("keep_alive", "")).strip() in ("0", "0s", "0m"):
                    front.refused.append(f"{self.path} keep_alive=0")     # never unload the live app's models
                    return self._json({"model": name, "done": True, "done_reason": "unload"})
                if self.path == "/api/chat":
                    front.chats.append(payload)
                if self.path == "/api/show" and front.tiny_context and name == CHAT_MODEL:
                    with urllib.request.urlopen(urllib.request.Request(front.upstream + "/api/show", data=raw,
                                                                       method="POST"), timeout=30) as answer:
                        card = json.loads(answer.read())
                    for key in list((card.get("model_info") or {})):
                        if key.endswith(".context_length"):
                            card["model_info"][key] = front.tiny_context
                    return self._json(card)
                return self._forward("POST", raw)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self.url

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()

    # ------------------------------------------------------------------ what the engine sent
    def last_chat(self, marker: str) -> dict | None:
        """The last request of a turn (tools offered) whose last user messages carry `marker`."""
        for payload in reversed(self.chats):
            if not payload.get("tools"):
                continue                       # an auxiliary call: title, memory, summary
            users = [m for m in payload.get("messages") or [] if m.get("role") == "user"]
            # the turn's message is the last user message with a marker: the engine may add context ones after it
            if any(marker in str(m.get("content") or "") for m in users[-3:]):
                return payload
        return None

    def tool_results(self, marker: str, tool: str) -> list[str]:
        """What `tool` answered in the turn of `marker` (the agent's own calls, not the reviewer's re-reads)."""
        for payload in reversed(self.chats):
            messages = payload.get("messages") or []
            if any(m.get("role") == "tool" and m.get("tool_name") == tool for m in messages) and \
                    any(marker in str(m.get("content") or "") for m in messages if m.get("role") == "user"):
                return [str(m.get("content")) for m in messages if m.get("tool_name") == tool]
        return []


# --------------------------------------------------------------------------- #
# The staging copy
# --------------------------------------------------------------------------- #

class StagingApp(SmokeApp):
    """SmokeApp on the staging ports, with an OllamaFront, a code project in its HOME and its own settings."""

    def __init__(self, base: Path, scripts: dict | None = None, real_model: bool = False,
                 ports: dict[str, int] | None = None):
        super().__init__(base)
        self.fake.scripts = scripts or {}
        self.real_model = real_model
        if ports is None and scratch():
            from tests.interface.smoke_app import free_port
            taken: set[int] = set()
            ports = {key: free_port(taken) for key in STAGING_PORTS}
        self.wanted_ports = dict(ports or STAGING_PORTS)
        self.front: OllamaFront | None = None
        self.project = self.home / "project"

    def start(self) -> StagingApp:
        from fresh_session import PASSWORD, write_settings

        from tests.integration.fresh_install.export_tree import copy_export
        from tests.interface.smoke_app import HERE, ROOT, USERNAME, set_ports

        busy = ports_busy(self.wanted_ports)
        if busy:
            raise RuntimeError(f"the staging ports {busy} are in use: another staging copy is running")
        copy_export(ROOT, self.root)
        for folder in (self.home, self.logs):
            folder.mkdir(parents=True, exist_ok=True)
        upstream = REAL_OLLAMA if self.real_model else self.fake.start()
        self.front = OllamaFront(upstream, [CHAT_MODEL, EMBEDDING_MODEL], fake=self.fake)
        config = write_settings(self.root, self.base / "settings", self.front.start(), chat_spaces=False)
        text = config.read_text(encoding="utf-8")
        text, found = re.subn(r'^(\s*status_line_command: )""', rf'\g<1>"{STATUS_LINE_COMMAND}"', text, count=1, flags=re.M)
        assert found == 1, "interface.status_line_command not found in config/settings.yaml"
        agent_python = Path(os.path.expanduser(os.environ.get("CARLEGID_STAGING_AGENT_PYTHON") or AGENT_PYTHON))
        if agent_python.is_file():                    # the agent's own environment (SymPy, pint...), as on the live app
            text, found = re.subn(r"^(  python_executable: )python3(\s+# environment where the agent runs)",
                                  rf"\g<1>{agent_python}\g<2>", text, count=1, flags=re.M)
            assert found == 1, "agent.python_executable not found in config/settings.yaml"
        config.write_text(text, encoding="utf-8")
        self.ports = dict(self.wanted_ports)
        set_ports(config, self.ports)
        self.make_project()
        environment = {"PATH": f"{Path(sys.executable).parent}{os.pathsep}/usr/bin{os.pathsep}/bin",
                       "HOME": str(self.home), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                       "PYTHONDONTWRITEBYTECODE": "1", "CARLEGID_CONFIG": str(config),
                       "CARLEGID_PROGRAM_AUTODETECT": "0",
                       "GIT_AUTHOR_NAME": "Staging", "GIT_AUTHOR_EMAIL": "staging@localhost",
                       "GIT_COMMITTER_NAME": "Staging", "GIT_COMMITTER_EMAIL": "staging@localhost"}
        self._spawn("engine", [sys.executable, "-I", str(HERE / "smoke_engine_child.py"), str(self.root)], environment)
        self._wait(f"http://127.0.0.1:{self.ports['engine_port']}/api/health", "engine")
        self._spawn("interface", [sys.executable, "-I", str(self.root / "interface" / "serve_interface.py")], environment)
        self._wait(f"{self.base_url}runtime-config.json", "interface")
        self.token = self.api("POST", "/api/auth/register", {"username": USERNAME, "password": PASSWORD,
                                                             "display_name": "Staging Owner"})["token"]
        return self

    def stop(self) -> None:
        super().stop()
        if self.front is not None:
            self.front.stop()

    # ------------------------------------------------------------------ the code project of the checks
    def git(self, *args: str, cwd: Path | None = None) -> str:
        environment = {**os.environ, "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1",
                       "GIT_AUTHOR_NAME": "Staging", "GIT_AUTHOR_EMAIL": "staging@localhost",
                       "GIT_COMMITTER_NAME": "Staging", "GIT_COMMITTER_EMAIL": "staging@localhost"}
        return subprocess.run(["git", *args], cwd=cwd or self.project, env=environment, check=True,
                              capture_output=True, text=True).stdout

    def make_project(self) -> None:
        """A small git repository: a Python module, a notebook, a docs folder; one commit on main."""
        project = self.project
        (project / "docs").mkdir(parents=True, exist_ok=True)
        (project / "calc.py").write_text(
            "def average(values):\n    return sum(values) / len(values)\n\n\n"
            "def scale(values, factor):\n    return [value * factor for value in values]\n", encoding="utf-8")
        (project / "README.md").write_text("# Calc\n\nSmall helpers: average and scale.\n\nRun `python -m pytest`.\n",
                                           encoding="utf-8")
        (project / "docs" / "usage.md").write_text("# Usage\n\naverage([1, 2, 3]) is 2.\n", encoding="utf-8")
        cell = {"cell_type": "code", "execution_count": None, "id": "c1", "metadata": {}, "outputs": [],
                "source": ["x = 1\n", "print(x)\n"]}
        notebook = {"cells": [cell], "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3",
                                                                 "language": "python"}},
                    "nbformat": 4, "nbformat_minor": 5}
        (project / "analysis.ipynb").write_text(json.dumps(notebook, indent=1) + "\n", encoding="utf-8")
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "First version")

    def open_project(self, conversation_id: str, folder: Path | None = None) -> dict:
        return self.api("PATCH", f"/api/conversations/{conversation_id}", {"code_folder": str(folder or self.project)})

    def conversation(self, conversation_id: str) -> dict:
        return self.api("GET", f"/api/conversations/{conversation_id}")

    def conversations(self) -> list[dict]:
        answer = self.api("GET", "/api/conversations")
        return answer if isinstance(answer, list) else answer.get("conversations", answer.get("items", []))
