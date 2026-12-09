"""
`carlegid connect` (STR-3, integrations/cli/carlegid_cli/connect.py) against a fake engine on a loopback port: the
list of the clients, one client's configuration (the key masked unless --reveal), the check in words and as JSON, the
exit codes, the owner-only refusal. The check's report the fake engine sends is a real one: engine/integrations/
client_check.py run against the scripted /v1 server of tests/unit/integrations/test_client_check.py.
"""

from __future__ import annotations

import asyncio
import http.server
import io
import json
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))
from carlegid_cli import app, connect  # noqa: E402
from carlegid_cli.arguments import build_parser  # noqa: E402

from engine.integrations import client_check  # noqa: E402
from tests.unit.integrations.test_client_check import MODEL, FakeV1, settings  # noqa: E402

KEY = "sk-carlegid-0123456789abcdef"


def configs(model: str, reveal: bool) -> dict:
    key = KEY if reveal else "sk-c…cdef"
    return {"base_url": "http://127.0.0.1:8780", "model": model or "carlegid", "key_set": True,
            "key_masked": "sk-c…cdef",
            "revealed": reveal, "clients": [
                {"id": "continue", "name": "Continue", "file": "~/.continue/config.yaml",
                 "text": f"models:\n  - model: {model or 'carlegid'}\n    apiKey: {key}\n"},
                {"id": "cline", "name": "Cline", "file": "Settings > API Provider: OpenAI Compatible",
                 "text": f"API Key: {key}\nModel ID: {model or 'carlegid'}"},
                {"id": "zed", "name": "Zed (ACP)", "file": "~/.config/zed/settings.json", "text": "{}\n"}]}


class Engine:
    """The two owner routes `carlegid connect` calls; `owner=False` answers 403 like a signed-in non-admin."""

    def __init__(self, fake: FakeV1 | None = None, owner: bool = True):
        self.fake, self.owner, self.seen = fake or FakeV1(), owner, []
        engine = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):                                   # noqa: N802
                url = urlparse(self.path)
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                engine.seen.append(("GET", url.path, query))
                if not engine.owner:
                    return self._send(403, {"detail": "Only the owner can do this"})
                self._send(200, configs(query.get("model", ""), query.get("reveal") == "true"))

            def do_POST(self):                                  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                engine.seen.append(("POST", self.path, body))
                if not engine.owner:
                    return self._send(403, {"detail": "Only the owner can do this"})
                report = asyncio.run(client_check.check(settings(), body["client"], body["model"],
                                                        transport=engine.fake.transport()))
                self._send(200, report)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def engine():
    found = Engine()
    yield found
    found.close()


def cli(engine: Engine, *args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = app.main(["connect", *args, "--engine", engine.url], stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_the_parser_and_the_listing(engine):
    parsed = build_parser().parse_args(["connect", "codex", "--model", "m", "--check", "--output", "json"])
    assert (parsed.command, parsed.client, parsed.model, parsed.check, parsed.output) == ("connect", "codex", "m",
                                                                                          True, "json")
    code, out, err = cli(engine)
    assert code == connect.EXIT_OK and not err
    assert out.startswith("Coding clients of CarlEgid at http://127.0.0.1:8780 (model carlegid):")
    assert "  continue     Continue" in out and "OpenAI Chat Completions" in out and "Agent Client Protocol" in out
    assert engine.seen == [("GET", "/api/system/client-configs", {})]


def test_one_configuration_masked_unless_revealed(engine):
    code, out, _ = cli(engine, "cline", "--model", "qwen3:4b")
    assert code == 0 and out == ("# Cline: Settings > API Provider: OpenAI Compatible\n"
                                 "# the API key is masked: add --reveal to print it\n"
                                 "API Key: sk-c…cdef\nModel ID: qwen3:4b\n")
    code, out, _ = cli(engine, "Continue", "--reveal")
    assert code == 0 and KEY in out and "masked" not in out
    assert engine.seen[-1] == ("GET", "/api/system/client-configs", {"reveal": "true"})


def test_the_check_in_words_with_its_exit_code(engine):
    code, out, err = cli(engine, "cline", "--model", MODEL, "--check")
    assert code == connect.EXIT_OK and not err
    lines = out.splitlines()
    assert lines[0] == f"OK  Cline works with {MODEL}: it answers and its tool calls come back well formed."
    assert lines[1] == "      OpenAI Chat Completions at http://127.0.0.1:8780"
    assert lines[3].startswith("  OK     model list  ") and lines[3].endswith(" ms")
    assert lines[5].startswith("  OK     a short prompt  ") and "(first event " in lines[5]
    assert lines[6] == '         Answered: "OK"'
    assert lines[8] == '         read_file({"path": "README.md"}) came back well formed.'
    assert engine.seen[0] == ("POST", "/api/system/client-configs/check", {"client": "cline", "model": MODEL})


def test_the_check_as_json_and_the_exit_codes_of_watch_and_bad():
    watch = Engine(FakeV1(call="text"))
    try:
        code, out, _ = cli(watch, "codex", "--model", MODEL, "--check", "--output", "json")
        report = json.loads(out)
        assert code == connect.EXIT_WATCH and report["state"] == "watch" and report["protocol"] == "responses"
        assert [step["code"] for step in report["steps"]] == ["listed", "answered", "no_call"]
    finally:
        watch.close()
    bad = Engine(FakeV1(key="another"))
    try:
        code, out, _ = cli(bad, "claude-code", "--model", MODEL, "--check")
        assert code == connect.EXIT_ERROR and out.startswith("FAIL  ")
        assert "  FAIL   model list" in out and "The API key was refused." in out
        assert out.count("Not tried: the step before failed.") == 2
    finally:
        bad.close()


def test_usage_errors_and_the_owner_only_refusal(engine):
    code, _, err = cli(engine, "notepad")
    assert code == connect.EXIT_USAGE and "unknown client 'notepad'" in err and engine.seen == []
    code, _, err = cli(engine, "--check")
    assert code == connect.EXIT_USAGE and "needs a CLIENT" in err
    stranger = Engine(owner=False)
    try:
        code, _, err = cli(stranger, "cline", "--check")
        assert code == connect.EXIT_ERROR and "for the owner" in err
    finally:
        stranger.close()


def test_every_step_code_has_words():
    for code in ("listed", "not_listed", "key_refused", "unreachable", "error", "answered", "empty", "well_formed",
                 "malformed", "no_call", "cut", "agent", "skipped", "found", "not_installed"):
        words = connect.step_words({"code": code, "detail": "d", "text": "t", "tool": "read_file",
                                    "arguments": {"path": "a"}}, "m")
        assert words and words != "d" or code in ("unreachable", "error"), code
    assert set(connect.CLIENT_PROTOCOLS) == set(client_check.PROTOCOLS)    # the CLI knows the engine's clients
