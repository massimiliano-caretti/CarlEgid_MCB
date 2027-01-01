"""
`carlegid mcp list | get | add | remove` (integrations/cli/carlegid_cli/connectors.py) over the owner's routes
(POST /api/mcp/servers/custom, engine/integrations/mcp_catalog.py custom_config): a URL is an HTTP server, `-- COMMAND
ARGS` a stdio program (on the PATH or absolute, never a shell line); -e / -H stored and listed masked; a real test
server added through the route connects and its tools appear; remove takes it away.
"""

from __future__ import annotations

import io
import sys
import time
from pathlib import Path

import pytest

from engine.integrations.mcp_catalog import custom_config
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "integrations" / "cli"))
from carlegid_cli import connectors  # noqa: E402
from carlegid_cli.arguments import build_parser  # noqa: E402

FAKE_SERVER = Path(__file__).resolve().parents[2] / "support" / "fake_mcp_server.py"


def _args(*argv):
    return build_parser().parse_known_args(["mcp", *argv])[0]


def test_the_command_line_reads_like_claude_mcp_add():
    http = connectors.custom_body(_args("add", "docs", "https://example.com/mcp", "-H", "Authorization: Bearer x"))
    assert http == {"name": "docs", "permission": "ask", "roots": [], "url": "https://example.com/mcp",
                    "headers": {"Authorization": "Bearer x"}}
    stdio = connectors.custom_body(_args("add", "fs", "-e", "TOKEN=abc", "--permission", "auto", "--root", "/tmp",
                                         "--", "npx", "-y", "@scope/server", "/tmp"))
    assert stdio == {"name": "fs", "permission": "auto", "roots": ["/tmp"], "command": "npx",
                     "args": ["-y", "@scope/server", "/tmp"], "env": {"TOKEN": "abc"}}
    for argv in (("add", "x"), ("add", "x", "https://a/mcp", "extra"), ("add", "x", "-e", "NOEQUALS", "--", "npx"),
                 ("add", "x", "-H", "Auth: y", "--", "npx")):
        with pytest.raises(ValueError):
            connectors.custom_body(_args(*argv))


def test_the_engine_checks_a_custom_connector():
    assert custom_config({"url": "http://127.0.0.1:9/mcp", "headers": {"Authorization": "Bearer t"}}) == {
        "template": "custom", "permission": "ask", "enabled": True, "url": "http://127.0.0.1:9/mcp",
        "headers": {"Authorization": "Bearer t"}}
    config = custom_config({"command": sys.executable, "args": ["-c", "pass"], "env": {"A_B": "1"}, "permission": "auto",
                            "roots": ["~/x"]})
    assert config["command"] == sys.executable and config["permission"] == "auto" and config["roots"][0].endswith("/x")
    for bad in ({}, {"url": "https://a/mcp", "command": "python"}, {"command": "no-such-program-zz"},
                {"command": "python; rm -rf /"}, {"url": "ftp://a"}, {"url": "https://u:p@a/mcp"},
                {"command": sys.executable, "headers": {"X": "1"}}, {"command": sys.executable, "env": {"1A": "x"}},
                {"url": "https://a/mcp", "args": ["x"]}):
        with pytest.raises(ValueError):
            custom_config(bad)


class Client:
    """The CLI's EngineClient over the TestClient of the app."""

    def __init__(self, http):
        self.http = http

    def get(self, path):
        return _ok(self.http.get(path))

    def post(self, path, body=None):
        return _ok(self.http.post(path, json=body))

    def request(self, method, path, body=None):
        return _ok(self.http.request(method, path, json=body))


def _run(client, *argv):
    out, err = io.StringIO(), io.StringIO()
    code = connectors.run_command(client, _args(*argv), out, err)
    return code, out.getvalue(), err.getvalue()


def test_add_list_get_and_remove_a_real_server(isolated_settings):
    with _client() as http:
        client = Client(http)
        code, out, err = _run(client, "add", "tfake", "-e", "SECRET_X=hidden", "--", sys.executable, str(FAKE_SERVER), "2")
        assert code == 0 and out.startswith("tfake added"), err
        for _ in range(100):                                   # the connection starts in the background
            code, out, _ = _run(client, "get", "tfake", "--json")
            if '"connected"' in out:
                break
            time.sleep(0.1)
        assert '"connected"' in out and "mcp__tfake__echo" in out
        assert "hidden" not in out and '"SECRET_X"' in out          # the secret is masked
        code, out, _ = _run(client, "list")
        assert code == 0 and "tfake: connected" in out
        code, out, _ = _run(client, "remove", "tfake")
        assert code == 0 and out.startswith("tfake removed")
        assert _run(client, "get", "tfake")[0] == 1
