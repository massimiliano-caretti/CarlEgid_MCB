"""
RG-13: the built-in skill carlegid-builder (scripts/dev/builder_skill.py).

  - the committed files are what the generator gives (`--check`): a change of docs/openapi.json's /v1 routes or of the
    MCP server's default tools asks for `python scripts/dev/builder_skill.py`; scripts/dev/bump_version.py writes them
    again at each release;
  - nothing private in them (the repository is public): no home path, user name, e-mail or key; the examples read the
    key from the environment;
  - the examples run for real: the engine created in-process (create_app) serves on a free loopback port under
    uvicorn, with a scripted agent and a fake model list; examples/chat.py (and examples/chat.mjs when Node is
    installed) list the models, ask once and stream, with the key read from CARLEGID_API_KEY; without it, HTTP 401.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dev" / "builder_skill.py"
FOLDER = ROOT / "engine" / "memory" / "builtin_skills" / "carlegid-builder"
KEY = "test-key-for-the-examples"
MODEL = "fake-coder:7b"


def test_the_committed_skill_is_current():
    result = subprocess.run([sys.executable, str(SCRIPT), "--check"], cwd=ROOT, capture_output=True, text=True,
                            timeout=120)
    assert result.returncode == 0, f"{result.stderr}\nrun: python scripts/dev/builder_skill.py"


def test_the_check_names_a_stale_or_extra_file(tmp_path):
    sys.path.insert(0, str(SCRIPT.parent))
    import builder_skill

    files = {"SKILL.md": "a\n", "examples/chat.py": "b\n"}
    assert builder_skill.write(files, tmp_path) == ["SKILL.md", "examples/chat.py"]
    assert builder_skill.stale(files, tmp_path) == [] and builder_skill.write(files, tmp_path) == []
    (tmp_path / "SKILL.md").write_text("edited by hand\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x\n", encoding="utf-8")
    assert builder_skill.stale(files, tmp_path) == ["SKILL.md", "notes.txt"]


def test_nothing_private_in_the_generated_files():
    home = str(Path.home())
    private = [re.compile(r"/home/[a-z]|/Users/[A-Za-z]|[A-Z]:\\\\Users"),              # a home folder
               re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),                                   # an e-mail address
               re.compile(r"\bgk_[A-Za-z0-9]{6,}"),                                      # a per-user key
               re.compile(r"Bearer [A-Za-z0-9_\-]{12,}")]                                # a literal key
    for path in FOLDER.rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        assert home not in text, path
        for pattern in private:
            assert not pattern.search(text), f"{path.name}: {pattern.pattern} -> {pattern.search(text).group(0)}"
    for example in ("chat.py", "chat.mjs"):
        assert "CARLEGID_API_KEY" in (FOLDER / "examples" / example).read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# The examples against the engine, in-process
# --------------------------------------------------------------------------- #

def free_port() -> int:
    """A free loopback port, never CarlEgid's own (8770-8789)."""
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if not 8770 <= port <= 8789:
            return port


@pytest.fixture()
def engine(isolated_settings, monkeypatch):
    import uvicorn

    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.main import create_app

    monkeypatch.delenv("CARLEGID_OPENAI_API_KEY", raising=False)
    application = create_app()
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(application, host="127.0.0.1", port=port, log_level="warning",
                                           lifespan="on"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 60
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.1)
    assert server.started, "the engine did not start"
    services = application.state.services
    model = ModelInfo(name=MODEL, capabilities=["completion", "tools"], context_length=32768)

    async def list_models(check=False):
        return [model]

    async def stream_turn(turn, detach_on_disconnect=True):          # the agent, scripted
        for piece in ("Hello ", "from ", "CarlEgid"):
            yield f"data: {json.dumps({'type': 'token', 'text': piece})}\n\n"
        yield 'data: {"type": "done"}\n\n'

    monkeypatch.setattr(services.models, "list_models", list_models)
    monkeypatch.setattr(application.state.chat_runner, "stream_turn", stream_turn)
    services.settings.integrations.setdefault("openai_api", {})["api_key"] = KEY
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        services.settings.integrations["openai_api"]["api_key"] = ""
        server.should_exit = True
        thread.join(timeout=30)


def run_example(command: list[str], base: str, key: str | None) -> subprocess.CompletedProcess:
    environment = {name: value for name, value in os.environ.items()
                   if name not in ("CARLEGID_API_KEY", "CARLEGID_MODEL", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy",
                                   "https_proxy", "ALL_PROXY", "all_proxy")}
    environment["CARLEGID_URL"] = base
    environment["NO_PROXY"] = "127.0.0.1,localhost"
    if key is not None:
        environment["CARLEGID_API_KEY"] = key
    return subprocess.run(command + ["Say hello"], cwd=FOLDER / "examples", env=environment, capture_output=True,
                          text=True, timeout=120)


def check_output(result: subprocess.CompletedProcess) -> None:
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == f"models: carlegid, {MODEL}", result.stdout
    assert lines[1].startswith("answer: ") and lines[1].endswith("Hello from CarlEgid"), result.stdout
    assert lines[2].startswith("stream: ") and lines[2].endswith("Hello from CarlEgid"), result.stdout


def test_the_python_example_runs_against_the_engine(engine):
    check_output(run_example([sys.executable, "-I", "chat.py"], engine, KEY))
    refused = run_example([sys.executable, "-I", "chat.py"], engine, None)
    assert refused.returncode == 1 and "HTTP 401" in refused.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_javascript_example_runs_against_the_engine(engine):
    check_output(run_example(["node", "chat.mjs"], engine, KEY))
    refused = run_example(["node", "chat.mjs"], engine, None)
    assert refused.returncode == 1 and "HTTP 401" in refused.stderr
