"""
SEC-16b over a real socket: the engine (uvicorn on a free port of the loopback) asks for the local owner proof
(server.local_owner_proof: on). A tunnel that adds no header (a plain request from 127.0.0.1) gets 401 on the owner's
routes; the terminal client reads the key file and keeps working; the launcher gets a one-time code for the browser,
which trades it for a local session; a new key (rotate-key) ends the old one and the client follows it.
"""

from __future__ import annotations

import json
import shutil
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.security.auth import local_proof
from tests.conftest import database_template, write_isolated_config

CLI_DIR = Path(__file__).resolve().parents[2] / "integrations" / "cli"
sys.path.insert(0, str(CLI_DIR))

from carlegid_cli import client as cli_client  # noqa: E402


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    import uvicorn

    from engine.core.settings import get_settings
    from engine.main import create_app

    folder = tmp_path_factory.mktemp("cli_local_proof")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CARLEGID_CONFIG", str(write_isolated_config(folder)))
        get_settings.cache_clear()
        settings = get_settings()
        template = database_template()
        if template is not None and not settings.paths.database_file.exists():
            shutil.copyfile(template, settings.paths.database_file)
        settings.server.local_owner_proof = "on"
        app = create_app()
        assert app.state.local_proof.required and app.state.local_proof.has_key
        with TestClient(app):                                  # the services (lifespan) for the socket's requests
            listening = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listening.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning", proxy_headers=False))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listening]}, daemon=True)
            thread.start()
            deadline = time.monotonic() + 20
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.05)
            assert server.started
            port = listening.getsockname()[1]
            yield type("Engine", (), {"url": f"http://127.0.0.1:{port}", "port": port, "settings": settings,
                                      "data_dir": Path(settings.paths.data_dir)})
            server.should_exit = True
            thread.join(10)
    get_settings.cache_clear()


def _status(url: str, headers: dict | None = None, data: bytes | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})},
                                     method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"null")


def test_a_tunnel_from_the_loopback_without_the_proof_gets_401(engine):
    for path in ("/api/auth/users", "/api/settings", "/api/conversations"):
        assert _status(engine.url + path)[0] == 401, path
    assert _status(engine.url + "/api/health")[0] == 200


def test_the_cli_reads_the_key_and_keeps_working(engine, monkeypatch):
    monkeypatch.setenv("CARLEGID_LOCAL_KEY_FILE", str(local_proof.key_path(engine.data_dir)))
    client = cli_client.EngineClient(engine.url)
    assert isinstance(client.get("/api/auth/users"), list)
    assert client.get("/api/config")["access"]["owner"] is True
    monkeypatch.setenv("CARLEGID_LOCAL_KEY_FILE", str(engine.data_dir / "missing.key"))
    with pytest.raises(cli_client.EngineError) as refused:
        cli_client.EngineClient(engine.url).get("/api/auth/users")
    assert refused.value.status == 401


def test_the_cli_finds_the_key_from_the_engine_folders_settings(engine, monkeypatch, tmp_path):
    from carlegid_cli import local_proof as cli_proof

    monkeypatch.delenv("CARLEGID_LOCAL_KEY_FILE", raising=False)
    (tmp_path / "staging.yaml").write_text(f"paths:\n  data_dir: {json.dumps(str(engine.data_dir))}\n")
    monkeypatch.setenv("CARLEGID_CONFIG", str(tmp_path / "staging.yaml"))       # another configuration (staging)
    monkeypatch.setenv("CARLEGID_LOCAL_CONFIG", str(tmp_path / "none.yaml"))
    assert cli_proof.key_file(tmp_path) == local_proof.key_path(engine.data_dir)
    monkeypatch.delenv("CARLEGID_CONFIG")
    assert cli_proof.key_file(tmp_path) == tmp_path / "data" / "run" / "local_owner.key"
    assert cli_proof.key_file(None) is None
    # another host never gets the key, whatever the file says
    assert cli_client.EngineClient("http://192.168.1.10:8780")._local_key.path is None


def test_the_launcher_opens_the_browser_with_a_one_time_code(engine, capsys):
    from engine.app import launch

    config = {"server": {"engine_port": engine.port, "interface_port": 18781, "local_owner_proof": "on"},
              "paths": {"data_dir": str(engine.data_dir)}}
    url = launch.owner_url(config, launch.interface_url(config))
    assert url.startswith("http://127.0.0.1:18781/#local_code=")
    code = url.split("#local_code=", 1)[1]
    status, session = _status(engine.url + "/api/auth/local/session", data=json.dumps({"code": code}).encode())
    assert status == 200 and session["token"].startswith(local_proof.SESSION_PREFIX)
    assert _status(engine.url + "/api/auth/users", {local_proof.HEADER: session["token"]})[0] == 200
    # proof off: the address as before, no request made
    assert launch.owner_url({**config, "server": {**config["server"], "local_owner_proof": "off"}},
                            "http://127.0.0.1:18781") == "http://127.0.0.1:18781"

    # a new key: the old one and the sessions end, the client follows the file by itself
    old_key = local_proof.read_key(engine.data_dir)
    assert launch.rotate_key(config) == 0 and "New local owner key" in capsys.readouterr().out
    assert _status(engine.url + "/api/auth/users", {local_proof.HEADER: old_key})[0] == 401
    assert _status(engine.url + "/api/auth/users", {local_proof.HEADER: session["token"]})[0] == 401
    new_key = local_proof.read_key(engine.data_dir)
    assert new_key != old_key
    assert _status(engine.url + "/api/auth/users", {local_proof.HEADER: new_key})[0] == 200


def test_the_python_client_sends_the_key_too(engine, monkeypatch):
    import tests.support.in_memory_engine  # noqa: F401  (puts integrations/python-client on sys.path)
    from carlegid_client import CarlEgidClient, CarlEgidError

    monkeypatch.setenv("CARLEGID_LOCAL_KEY_FILE", str(local_proof.key_path(engine.data_dir)))
    assert isinstance(CarlEgidClient(engine.url, config_dir=engine.data_dir).request("GET", "/api/auth/users"), list)
    monkeypatch.delenv("CARLEGID_LOCAL_KEY_FILE")
    with pytest.raises(CarlEgidError) as refused:                  # no engine_dir, no file named: no proof
        CarlEgidClient(engine.url, config_dir=engine.data_dir).request("GET", "/api/auth/users")
    assert refused.value.status == 401
