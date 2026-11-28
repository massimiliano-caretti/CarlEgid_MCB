"""The one guard of every stop (engine/app/stop_guard.py): a chat running refuses it, --force overrides, an engine
that does not answer is stopped as before; stop_carlegid.sh refuses through it."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from engine.app import stop_guard

PROJECT = Path(__file__).resolve().parents[3]
CONFIG = {"server": {"engine_port": 8780, "lan_access": False}}


def fetcher(chats: list):
    answers = {"/api/chat-active/all": {"conversation_ids": chats}}
    return lambda url: next((value for route, value in answers.items() if url.endswith(route)), None)


def test_free_busy_and_unknown():
    asked = []
    assert stop_guard.reasons(CONFIG, lambda url: asked.append(url) or {"conversation_ids": []}) == []
    assert [url.rsplit("/api/", 1)[1] for url in asked] == ["chat-active/all"]      # the one route asked
    assert stop_guard.reasons(CONFIG, fetcher(["c1", "c2"])) == ["a chat turn is running (c1)",
                                                                 "a chat turn is running (c2)"]
    assert stop_guard.reasons(CONFIG, lambda url: None) is None


def test_check_refuses_unless_forced(monkeypatch):
    out = io.StringIO()
    busy = fetcher(["c1"])
    monkeypatch.delenv("CARLEGID_STOP_FORCE", raising=False)
    assert stop_guard.check(CONFIG, [], out, busy) == stop_guard.BUSY and "--force" in out.getvalue()
    assert stop_guard.check(CONFIG, ["--force"], out, busy) == 0
    monkeypatch.setenv("CARLEGID_STOP_FORCE", "1")
    assert stop_guard.check(CONFIG, [], out, busy) == 0
    monkeypatch.delenv("CARLEGID_STOP_FORCE")
    assert stop_guard.check(CONFIG, [], out, lambda url: None) == 0      # the engine does not answer: stop it


class _Engine(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 -- http.server's name
        body = {"/api/chat-active/all": {"conversation_ids": ["c1"]}}.get(self.path, {})
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.mark.skipif(not Path("/proc").exists(), reason="needs /proc")
def test_the_stop_script_refuses_while_a_chat_runs(tmp_path):
    server = HTTPServer(("127.0.0.1", 0), _Engine)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run_dir = tmp_path / "data" / "run"
    run_dir.mkdir(parents=True)
    config = tmp_path / "staging.yaml"
    config.write_text(f"paths:\n  data_dir: {tmp_path / 'data'}\nserver:\n  engine_port: {server.server_port}\n"
                      "  lan_access: false\n")
    engine = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "engine.main"])
    try:
        (run_dir / "engine.pid").write_text(str(engine.pid))
        env = {**os.environ, "CARLEGID_CONFIG": str(config), "CARLEGID_PYTHON": sys.executable,
               "CARLEGID_LOCAL_CONFIG": str(tmp_path / "none.yaml"), "CARLEGID_STOP_TIMEOUT": "1"}
        env.pop("CARLEGID_STOP_FORCE", None)
        script = str(PROJECT / "scripts" / "launch" / "stop_carlegid.sh")
        refused = subprocess.run(["bash", script], capture_output=True, text=True, timeout=60, env=env)
        assert refused.returncode == 3 and "a chat turn is running (c1)" in refused.stdout, refused.stdout + refused.stderr
        assert engine.poll() is None and (run_dir / "engine.pid").exists()
        forced = subprocess.run(["bash", script, "--force"], capture_output=True, text=True, timeout=60, env=env)
        assert forced.returncode == 0 and not (run_dir / "engine.pid").exists(), forced.stdout + forced.stderr
        assert "engine " in forced.stdout and "not running" not in forced.stdout.split("engine", 1)[1][:20]
    finally:
        engine.kill()
        server.shutdown()
