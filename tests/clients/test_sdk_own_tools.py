"""
Own tools of carlegid_sdk (S5): `carlegid-sdk tool new` and `carlegid-sdk tool register`
(integrations/python-client/carlegid_sdk/scaffold.py, register.py, cli.py, templates.py).
  - new: the Python skeleton (its own tests pass, it speaks MCP over stdio), the TypeScript one (package.json lists
    the MCP library, nothing installed, the install command printed), refusals (name, language, a full folder);
  - serve_stdio: one message per line, notifications unanswered, a broken line a parse error;
  - register: the .mcp.json entry (absolute paths, this interpreter, the SDK on PYTHONPATH), merging with the
    project's servers, a different server of the same name only with replace, a broken file never overwritten, a
    TypeScript tool not built refused with its build command; through the REAL engine routes (GET
    /api/mcp/project, POST /api/mcp/project/consent): pending, then approved; not approved without yes / confirm;
    --url through POST /api/mcp/servers (template "remote");
  - the command line: exit codes and messages.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

import tests.support.in_memory_engine  # noqa: F401  (puts integrations/python-client on sys.path)
from carlegid_client import CarlEgidError
from carlegid_sdk import cli, create_mcp_server, tool
from carlegid_sdk.register import (RegisterError, merged_project_file, register_project, register_url,
                                   server_entry)
from carlegid_sdk.scaffold import MANIFEST, SDK_FOLDER, new_tool


def _lines(*messages) -> str:
    return "".join((m if isinstance(m, str) else json.dumps(m)) + "\n" for m in messages)


# --------------------------------------------------------------------------- #
# tool new
# --------------------------------------------------------------------------- #

def test_python_skeleton_passes_its_own_tests(tmp_path):
    made = new_tool("wordcount", "python", tmp_path)
    assert made.folder == tmp_path / "wordcount" and not made.install
    assert made.files == ["README.md", MANIFEST, "server.py", "test_server.py"]
    manifest = json.loads((made.folder / MANIFEST).read_text())
    assert manifest["command"] == "python" and manifest["args"] == ["server.py"] and manifest["transport"] == "stdio"
    done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"],
                          cwd=made.folder, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "Ran 4 tests" in done.stderr


def test_typescript_skeleton_lists_the_library_and_installs_nothing(tmp_path):
    made = new_tool("ts-tool", "typescript", tmp_path)
    package = json.loads((made.folder / "package.json").read_text())
    assert "@modelcontextprotocol/sdk" in package["dependencies"] and package["name"] == "ts-tool"
    assert not (made.folder / "node_modules").exists() and not (made.folder / "package-lock.json").exists()
    assert made.install == f"cd {made.folder} && npm install"
    assert "Nothing was installed" in made.summary() and "npm install" in made.summary()
    server = (made.folder / "src" / "server.ts").read_text()
    assert "StdioServerTransport" in server and 'name: "ts-tool"' in server
    assert "${clean}" in (made.folder / "src" / "tools.ts").read_text()          # the braces of the template
    assert json.loads((made.folder / MANIFEST).read_text())["args"] == ["dist/src/server.js"]


def test_new_refuses(tmp_path):
    with pytest.raises(ValueError):
        new_tool("Bad Name", "python", tmp_path)
    with pytest.raises(ValueError):
        new_tool("good", "cobol", tmp_path)
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "keep.txt").write_text("mine")
    with pytest.raises(FileExistsError):
        new_tool("full", "python", tmp_path)
    assert sorted(p.name for p in (tmp_path / "full").iterdir()) == ["keep.txt"]


# --------------------------------------------------------------------------- #
# serve_stdio
# --------------------------------------------------------------------------- #

def test_serve_stdio_one_answer_per_line():
    @tool("double", "Double a number", {"x": int})
    def double(args):
        return args["x"] * 2

    out = io.StringIO()
    create_mcp_server("calc", [double]).serve_stdio(io.StringIO(_lines(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"}, "", "not json",
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "double", "arguments": {"x": 4}}})), out)
    answers = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [a.get("id") for a in answers] == [1, None, 2]
    assert answers[0]["result"]["serverInfo"]["name"] == "calc"
    assert answers[1]["error"]["code"] == -32700
    assert answers[2]["result"]["content"][0]["text"] == "8"


# --------------------------------------------------------------------------- #
# register: the entry and the file
# --------------------------------------------------------------------------- #

def test_server_entry_python_and_typescript(tmp_path):
    python = new_tool("pytool", "python", tmp_path)
    entry = server_entry(python.folder, json.loads((python.folder / MANIFEST).read_text()), python="/x/python")
    assert entry == {"command": "/x/python", "args": [str(python.folder / "server.py")],
                     "env": {"PYTHONPATH": SDK_FOLDER}}
    ts = new_tool("tstool", "typescript", tmp_path)
    entry = server_entry(ts.folder, json.loads((ts.folder / MANIFEST).read_text()))
    assert entry == {"command": "node", "args": [str(ts.folder / "dist" / "src" / "server.js")]}
    other = server_entry(tmp_path, {"command": "./bin", "args": ["--port", "-v", "https://x.test/y", "data"],
                                    "env": {"KEY": "${MY_KEY}"}})
    assert other["args"] == ["--port", "-v", "https://x.test/y", "data"] and other["env"] == {"KEY": "${MY_KEY}"}


def test_merged_project_file(tmp_path):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "keep": 1}))
    data, changed = merged_project_file(tmp_path, "mine", {"command": "y"})
    assert changed and data == {"mcpServers": {"other": {"command": "x"}, "mine": {"command": "y"}}, "keep": 1}
    (tmp_path / ".mcp.json").write_text(json.dumps(data))
    assert merged_project_file(tmp_path, "mine", {"command": "y"})[1] is False
    with pytest.raises(RegisterError, match="--replace"):
        merged_project_file(tmp_path, "mine", {"command": "z"})
    assert merged_project_file(tmp_path, "mine", {"command": "z"}, replace=True)[0]["mcpServers"]["mine"] == {"command": "z"}
    (tmp_path / ".mcp.json").write_text("{broken")
    with pytest.raises(RegisterError, match="not valid JSON"):
        merged_project_file(tmp_path, "mine", {"command": "y"})


def test_typescript_not_built_is_refused_with_its_build_command(tmp_path):
    made = new_tool("tstool", "typescript", tmp_path)
    (tmp_path / "project").mkdir()
    with pytest.raises(RegisterError, match="npm install && npm run build"):
        register_project(object(), made.folder, tmp_path / "project", yes=True)
    assert not (tmp_path / "project" / ".mcp.json").exists()


# --------------------------------------------------------------------------- #
# register: through the engine's real routes
# --------------------------------------------------------------------------- #

class EngineTransport:
    """carlegid_sdk's transport over a FastAPI TestClient (request only)."""

    def __init__(self, client):
        self.client, self.requests = client, []

    def request(self, method, path, body=None):
        self.requests.append((method, path, body))
        response = self.client.request(method, path, json=body)
        if response.status_code >= 400:
            raise CarlEgidError(response.status_code, response.text)
        return response.json()


@pytest.fixture()
def engine(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        yield EngineTransport(client)


def test_register_project_through_the_engine(engine, tmp_path):
    made = new_tool("wordcount", "python", tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    questions = []
    held = register_project(engine, made.folder, project, confirm=lambda q: questions.append(q) or False)
    assert held.status == "pending" and "not approved now" in held.notes[-1]
    assert questions and "wordcount" in questions[0] and str(made.folder / "server.py") in questions[0]
    written = json.loads((project / ".mcp.json").read_text())["mcpServers"]["wordcount"]
    assert written["args"] == [str(made.folder / "server.py")] and written["command"] == sys.executable

    done = register_project(engine, made.folder, project, confirm=lambda q: True)
    assert done.status == "approved" and done.file == str(project / ".mcp.json")
    consent = [r for r in engine.requests if r[1] == "/api/mcp/project/consent"]
    assert len(consent) == 1 and consent[0][2]["approved"] is True and consent[0][2]["folder"] == str(project)
    again = register_project(engine, made.folder, project)           # unchanged file: nothing to approve
    assert again.status == "approved" and "already approved" in again.notes[-1]
    assert len([r for r in engine.requests if r[1] == "/api/mcp/project/consent"]) == 1


class FakeTransport:
    def __init__(self, answer):
        self.answer, self.requests = answer, []

    def request(self, method, path, body=None):
        self.requests.append((method, path, body))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_register_url_uses_the_remote_connector(tmp_path):
    transport = FakeTransport([{"name": "mine", "status": "error", "error": "connection refused"}])
    result = register_url(transport, None, "http://127.0.0.1:9000/mcp", name="mine")
    assert transport.requests == [("POST", "/api/mcp/servers", {"name": "mine", "template": "remote",
                                   "values": {"url": "http://127.0.0.1:9000/mcp"}, "permission": "ask"})]
    assert result.how == "connector" and "connection refused" in result.notes[0]
    with pytest.raises(RegisterError):
        register_url(transport, None, "ftp://x", name="mine")


# --------------------------------------------------------------------------- #
# The command line
# --------------------------------------------------------------------------- #

def test_cli(tmp_path, capsys):
    assert cli.main(["version"]) == 0 and capsys.readouterr().out.strip() == cli.__version__
    assert cli.main(["tool", "new", "clitool", "--dir", str(tmp_path)]) == 0
    assert "Register in CarlEgid" in capsys.readouterr().out
    assert cli.main(["tool", "new", "clitool", "--dir", str(tmp_path)]) == 1
    assert "not empty" in capsys.readouterr().err
    assert cli.main(["tool", "register", str(tmp_path / "missing"), "--project", str(tmp_path)],
                    transport=FakeTransport({})) == 1
    assert "carlegid-tool.json" in capsys.readouterr().err
    unreachable = FakeTransport(CarlEgidError(0, "connection refused"))
    assert cli.main(["tool", "register", str(tmp_path / "clitool"), "--project", str(tmp_path), "--yes"],
                    transport=unreachable) == 1
    assert "not reachable" in capsys.readouterr().err
    with pytest.raises(SystemExit) as wrong:
        cli.main(["tool", "new", "x", "--lang", "cobol"])
    assert wrong.value.code == 2


def test_python_m_carlegid_sdk(tmp_path):
    done = subprocess.run([sys.executable, "-m", "carlegid_sdk", "version"], cwd=SDK_FOLDER, capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0 and done.stdout.strip() == cli.__version__
    assert Path(SDK_FOLDER, "carlegid_sdk", "__main__.py").is_file()
