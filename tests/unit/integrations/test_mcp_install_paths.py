"""
L5.3c: the MCP registry installer (engine/integrations/mcp_install.py) beyond the basic plans: the plan's choices
(asked remote without one, keyed package, npm missing, pypi), the registry size lookup with a fake HTTP client
(npm unpackedSize, PyPI wheel, errors -> unknown), the npm / pypi installs with the processes faked (command of the
package's bin or console script, env defaults and typed secrets, carlegid.json with the measured size, failures),
the missing-secret refusal, folder sizes and the subprocess helper on a real local Python.
"""

from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path

import pytest

from engine.integrations import mcp_install, mcp_registry

NPM = {"server": {"name": "io.github.someone/files-mcp", "version": "0.1.9", "packages": [
    {"registryType": "npm", "identifier": "@acme/files-mcp", "version": "0.1.9", "transport": {"type": "stdio"},
     "environmentVariables": [{"name": "WORKSPACE_ROOT", "isRequired": True, "default": "/tmp/ws"}]}]}}
PYPI_KEYED = {"server": {"name": "io.github.x/Notes_Server", "version": "2.0", "packages": [
    {"registryType": "pypi", "identifier": "notes-server", "version": "", "transport": {"type": "stdio"},
     "environmentVariables": [{"name": "NOTES_TOKEN", "isRequired": True, "isSecret": True}]}]}}
NOTHING = {"server": {"name": "io.x/empty", "version": "1"}}


def _settings(tmp_path):
    return types.SimpleNamespace(integrations={}, paths=types.SimpleNamespace(data_dir=tmp_path))


def _candidate(entry):
    return mcp_registry.candidate(entry)


# --------------------------------------------------------------------------- #
# Plans
# --------------------------------------------------------------------------- #

def test_plan_refusals(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_install.shutil, "which", lambda name: None)
    no_remote = mcp_install.plan(_candidate(NPM), "remote", _settings(tmp_path))
    assert "no remote address" in no_remote.problem
    nothing = mcp_install.plan(_candidate(NOTHING), "", _settings(tmp_path))
    assert "No remote address and no npm or PyPI package" in nothing.problem
    npm_missing = mcp_install.plan(_candidate(NPM), "", _settings(tmp_path))
    assert npm_missing.how == "npm" and "npm is not installed" in npm_missing.problem


def test_plan_pypi_with_a_secret(tmp_path):
    keyed = mcp_install.plan(_candidate(PYPI_KEYED), "", _settings(tmp_path))
    # no free package: the first package is chosen, its secret is a problem from a chat
    assert keyed.how == "pypi" and keyed.secrets == ["NOTES_TOKEN"] and "NOTES_TOKEN" in keyed.problem
    assert keyed.version == "2.0" and keyed.name == "notes_server" and keyed.folder.endswith("notes_server")
    typed = mcp_install.plan(_candidate(PYPI_KEYED), "", _settings(tmp_path), secrets_typed=True)
    assert typed.problem == "" and typed.to_dict()["identifier"] == "notes-server"
    assert mcp_install.plan(_candidate(PYPI_KEYED), "", None, True).folder == ""


def test_connector_name_edges():
    assert mcp_install.connector_name("") == "mcp-server"
    assert len(mcp_install.connector_name("io.x/" + "a" * 60)) == 31


# --------------------------------------------------------------------------- #
# Registry size
# --------------------------------------------------------------------------- #

class FakeClient:
    def __init__(self, replies):
        self.replies, self.urls = replies, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url):
        self.urls.append(url)
        reply = self.replies[url]
        if isinstance(reply, Exception):
            raise reply
        return types.SimpleNamespace(json=lambda: reply)


def _fake_http(monkeypatch, replies):
    import engine.core.platform.http_client as http_client

    client = FakeClient(replies)
    monkeypatch.setattr(http_client, "make_client", lambda kind, **kwargs: client)
    return client


def test_size_of_npm_and_pypi(monkeypatch):
    _fake_http(monkeypatch, {
        "https://registry.npmjs.org/@acme/files-mcp/0.1.9": {"dist": {"unpackedSize": 12345}},
        "https://registry.npmjs.org/@acme/files-mcp/latest": {"dist": {}},
        "https://pypi.org/pypi/notes-server/2.0/json": {"urls": [{"packagetype": "sdist", "size": 900},
                                                                 {"packagetype": "bdist_wheel", "size": 4567}]},
        "https://pypi.org/pypi/notes-server/json": {"urls": [{"packagetype": "sdist", "size": 900}]},
        "https://pypi.org/pypi/broken/json": ConnectionError("offline"),
    })
    npm = mcp_install.Plan(server="s", name="n", how="npm", identifier="@acme/files-mcp", version="0.1.9")
    assert asyncio.run(mcp_install.size_of(npm, None)) == 12345
    npm.version = ""
    assert asyncio.run(mcp_install.size_of(npm, None)) is None                 # no unpackedSize -> unknown
    pypi = mcp_install.Plan(server="s", name="n", how="pypi", identifier="notes-server", version="2.0")
    assert asyncio.run(mcp_install.size_of(pypi, None)) == 4567                # the wheel, not the sdist
    pypi.version = ""
    assert asyncio.run(mcp_install.size_of(pypi, None)) == 900                 # only an sdist: its size
    pypi.identifier = "broken"
    assert asyncio.run(mcp_install.size_of(pypi, None)) is None
    remote = mcp_install.Plan(server="s", name="n", how="remote")
    assert asyncio.run(mcp_install.size_of(remote, None)) is None


# --------------------------------------------------------------------------- #
# Installs with the processes faked
# --------------------------------------------------------------------------- #

def _fake_npm(monkeypatch, manifest: dict, code: int = 0):
    calls = []

    async def fake_run(arguments, cwd):
        calls.append(arguments)
        if code:
            return code, "npm ERR! 404 Not Found"
        package = Path(cwd) / "node_modules" / "@acme" / "files-mcp"
        package.mkdir(parents=True, exist_ok=True)
        (package / "package.json").write_text(json.dumps(manifest))
        (package / "server.js").write_text("console.log('hi')\n")
        return 0, "added 1 package"

    monkeypatch.setattr(mcp_install, "_run", fake_run)
    monkeypatch.setattr(mcp_install.shutil, "which", lambda name: f"/usr/bin/{name}")
    return calls


def test_npm_install_builds_the_node_command(tmp_path, monkeypatch):
    calls = _fake_npm(monkeypatch, {"name": "@acme/files-mcp", "bin": {"other": "x.js", "files-mcp": "server.js"}})
    plan = mcp_install.plan(_candidate(NPM), "", _settings(tmp_path))
    config = asyncio.run(mcp_install.apply(plan, None))
    folder = tmp_path / "MCP_W" / "files-mcp"
    assert calls[0] == ["/usr/bin/npm", "install", "--prefix", str(folder), "--ignore-scripts", "--no-audit",
                        "--no-fund", "@acme/files-mcp@0.1.9"]
    assert config["command"] == "/usr/bin/node"
    assert config["args"] == [str((folder / "node_modules" / "@acme" / "files-mcp" / "server.js").resolve())]
    assert config["env"] == {"WORKSPACE_ROOT": "/tmp/ws"} and config["sandbox"] and config["permission"] == "ask"
    record = json.loads((folder / "carlegid.json").read_text())
    assert record["how"] == "npm" and record["size_bytes"] == config["size_bytes"] > 0


@pytest.mark.parametrize("manifest,target", [({"bin": "server.js"}, "server.js"),
                                             ({"bin": {"other": "server.js"}}, "server.js"),
                                             ({"main": "main.js"}, "main.js"),
                                             ({}, "index.js")])
def test_npm_command_targets(tmp_path, monkeypatch, manifest, target):
    package = tmp_path / "node_modules" / "@acme" / "files-mcp"
    package.mkdir(parents=True)
    (package / "package.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(mcp_install.shutil, "which", lambda name: None)
    command = mcp_install._npm_command(tmp_path, "@acme/files-mcp")
    assert command == ["node", str((package / target).resolve())]


def test_npm_install_failure(tmp_path, monkeypatch):
    _fake_npm(monkeypatch, {}, code=1)
    plan = mcp_install.plan(_candidate(NPM), "", _settings(tmp_path))
    plan.version = ""
    with pytest.raises(RuntimeError, match="npm install failed: npm ERR! 404"):
        asyncio.run(mcp_install.apply(plan, None))


def _fake_pip(monkeypatch, scripts: str, venv_code: int = 0, pip_code: int = 0, probe_code: int = 0):
    calls = []

    async def fake_run(arguments, cwd):
        calls.append(arguments)
        if arguments[1:3] == ["-m", "venv"]:
            Path(arguments[3], "bin").mkdir(parents=True, exist_ok=True)
            return venv_code, "venv failed" if venv_code else ""
        if arguments[1] == "install":
            return pip_code, "ERROR: No matching distribution" if pip_code else "Successfully installed"
        return probe_code, scripts

    monkeypatch.setattr(mcp_install, "_run", fake_run)
    monkeypatch.setattr(mcp_install.sys, "platform", "linux")
    return calls


def _pypi_plan(tmp_path):
    return mcp_install.plan(_candidate(PYPI_KEYED), "", _settings(tmp_path), secrets_typed=True)


def test_pypi_install_with_a_typed_secret(tmp_path, monkeypatch):
    calls = _fake_pip(monkeypatch, "notes-admin\nnotes-server\n")
    plan = _pypi_plan(tmp_path)
    with pytest.raises(ValueError, match="Missing value: NOTES_TOKEN"):
        asyncio.run(mcp_install.apply(plan, None, {"NOTES_TOKEN": "  "}))
    config = asyncio.run(mcp_install.apply(plan, None, {"NOTES_TOKEN": " s3cret "}))
    folder = tmp_path / "MCP_W" / "notes_server"
    assert calls[0] == [sys.executable, "-m", "venv", str(folder / "venv")]
    assert calls[1] == [str(folder / "venv" / "bin" / "pip"), "install", "--disable-pip-version-check",
                        "notes-server==2.0"]
    assert config["command"] == str(folder / "venv" / "bin" / "notes-server") and config["args"] == []
    assert config["env"] == {"NOTES_TOKEN": "s3cret"} and config["cwd"] == str(folder)


def test_pypi_without_console_scripts_runs_the_module(tmp_path, monkeypatch):
    _fake_pip(monkeypatch, "", probe_code=1)
    plan = _pypi_plan(tmp_path)
    plan.version = ""
    config = asyncio.run(mcp_install.apply(plan, None, {"NOTES_TOKEN": "k"}))
    venv_python = str(tmp_path / "MCP_W" / "notes_server" / "venv" / "bin" / "python")
    assert [config["command"], *config["args"]] == [venv_python, "-m", "notes_server"]
    _fake_pip(monkeypatch, "only-tool\n")
    other = asyncio.run(mcp_install.apply(_pypi_plan(tmp_path), None, {"NOTES_TOKEN": "k"}))
    assert other["command"].endswith("only-tool")


@pytest.mark.parametrize("venv_code,pip_code", [(1, 0), (0, 1)])
def test_pypi_failures(tmp_path, monkeypatch, venv_code, pip_code):
    calls = _fake_pip(monkeypatch, "", venv_code=venv_code, pip_code=pip_code)
    with pytest.raises(RuntimeError, match="pip install failed"):
        asyncio.run(mcp_install.apply(_pypi_plan(tmp_path), None, {"NOTES_TOKEN": "k"}))
    assert len(calls) == (1 if venv_code else 2)                     # a failed venv never runs pip


def test_apply_refuses_a_plan_with_a_problem_and_remote_headers():
    broken = mcp_install.Plan(server="s", name="n", how="npm", problem="no way")
    with pytest.raises(ValueError, match="no way"):
        asyncio.run(mcp_install.apply(broken, None))
    keyed = mcp_install.Plan(server="s", name="n", how="remote", url="https://x/mcp", secrets=["Authorization"])
    config = asyncio.run(mcp_install.apply(keyed, None, {"Authorization": "Bearer k"}))
    assert config["headers"] == {"Authorization": "Bearer k"} and config["url"] == "https://x/mcp"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def test_folder_size_skips_symlinks(tmp_path):
    (tmp_path / "a").write_bytes(b"x" * 10)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b").write_bytes(b"y" * 5)
    (tmp_path / "link").symlink_to(tmp_path / "a")
    assert mcp_install.folder_size(tmp_path) == 15


def test_run_helper_on_a_local_python(tmp_path):
    code, out = asyncio.run(mcp_install._run([sys.executable, "-c", "import sys; print('hi'); sys.exit(3)"],
                                             tmp_path))
    assert code == 3 and out.strip() == "hi"
