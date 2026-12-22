"""
DESK-14 from the terminal and from external clients (integrations/cli/carlegid_cli/desktop.py, desktop_view.py,
desktop_uplink.py, the `/desktop` command of acp_sessions.py), end to end on the real engine routes (the in-memory
app through TestClient, the fixture desktop of tests/unit/tools/desktop/test_desktop_surface.py: no display reached):

  - `carlegid desktop` start / status / locate / act / pause / resume / history with --json, on the SAME chat session
    as the chat; the CLI never approves a card ("needs_confirmation": nothing sent, exit 2)
  - the console view of `status --watch` (mode, target, next step, last verdict), plain text
  - `carlegid desktop mcp`: tools/list offers only the token's scopes (pause and stop always); desktop_act without the
    act scope, desktop_resume of the owner's pause and desktop_approve are REFUSED by the engine (isError)
  - the uplink never sends the owner's sign-in nor this computer's local proof, only the client's own token
  - `/desktop ...` in an editor running `carlegid acp`: the same relay, the same refusals
  - `carlegid desktop simulate`: headless, in Simulazione, zero inputs to the app
"""

from __future__ import annotations

import http.server
import io
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli import client as cli_client  # noqa: E402
from carlegid_cli import desktop, desktop_uplink, desktop_view  # noqa: E402
from carlegid_cli.app import main  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402
from tests.unit.api.routes.system.test_desktop_surface_routes import (  # noqa: E402
    CLIENTS, _cleanup, _new_client, _switches)
from tests.unit.api.test_web_contracts_owner_devices import _client  # noqa: E402
from tests.unit.tools.desktop.test_desktop_surface import fixture_desktop  # noqa: E402,F401


class RouteEngine:
    """The CLI's EngineClient over the in-memory app: the same paths and bodies, errors as EngineError."""

    def __init__(self, http, token: str | None = None):
        self.http, self.base_url = http, "http://127.0.0.1:9"
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    def _answer(self, response):
        if response.status_code >= 400:
            detail = response.json().get("detail", "") if response.content else ""
            raise EngineError(response.status_code, str(detail))
        return response.json() if response.content else None

    def get(self, path):
        return self._answer(self.http.get(path, headers=self.headers))

    def post(self, path, body=None):
        return self._answer(self.http.post(path, json=body if body is not None else {}, headers=self.headers))

    def create_conversation(self, model=None, project_id=None):
        return self.post("/api/conversations", {"model": model, "project_id": project_id})


@pytest.fixture
def engine(isolated_settings, fixture_desktop, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(cli_client, "CLI_CONFIG", tmp_path / "cli.json")
    monkeypatch.delenv(desktop_uplink.TOKEN_ENV, raising=False)
    with _client() as http:
        http.fixture = fixture_desktop
        _switches(http)
        yield SimpleNamespace(http=http, owner=RouteEngine(http), fixture=fixture_desktop)
    _cleanup()


def run_cli(engine, argv: list[str]) -> tuple[int, str, str]:
    from carlegid_cli import arguments

    args = arguments.build_parser().parse_args(["desktop", *argv])
    out, err = io.StringIO(), io.StringIO()
    return desktop.cmd_desktop(engine.owner, args, out, err), out.getvalue(), err.getvalue()


def run_json(engine, argv: list[str]) -> tuple[int, dict]:
    code, out, err = run_cli(engine, [*argv, "--json"])
    return code, (json.loads(out) if out.strip() else {"error": err})


# --------------------------------------------------------------------------- #
# The owner's `carlegid desktop`
# --------------------------------------------------------------------------- #

def test_the_command_line_reaches_the_desktop_command(monkeypatch):
    seen = {}
    monkeypatch.setattr(desktop, "cmd_desktop", lambda client, args, out, err, stdin=None: seen.setdefault("a", args)
                        and 0)
    assert main(["desktop", "act", "click", "--label", "Send", "--json", "--engine", "http://127.0.0.1:9"],
                stdout=io.StringIO(), stderr=io.StringIO()) == 0
    args = seen["a"]
    assert args.desktop_command == "act" and args.action == "click" and args.label == "Send" and args.json
    assert desktop.arguments_of(args) == {"action": "click", "label": "Send"}


def test_every_listed_command_answers_json_on_the_chat_session(engine):
    code, started = run_json(engine, ["start", "--mode", "background"])
    assert code == 0 and started["on"] is True and started["mode"] == "background"
    chat = started["chat_id"]
    assert json.loads(cli_client.CLI_CONFIG.read_text())[desktop.CONFIG_KEY] == chat        # remembered
    assert run_json(engine, ["doctor"])[1]["status"] == "ok"
    assert run_json(engine, ["status"])[1]["chat_id"] == chat
    seen = run_json(engine, ["observe"])[1]
    assert seen["untrusted"] is True and "Search" in {element["name"] for element in seen["elements"]}
    assert run_json(engine, ["locate", "--label", "Search"])[1]["status"] == "found"
    assert run_json(engine, ["verify", "--label", "Search"])[1]["status"] in ("verified", "not_verified")
    assert run_json(engine, ["annotate", "--label", "Send", "--note", "here"])[1]["status"] == "shown"
    code, sent = run_json(engine, ["act", "click", "--label", "Send"])
    assert code == desktop.EXIT_REFUSED and sent["status"] == "needs_confirmation" and sent["sent"] is False
    assert engine.fixture.app.sent == 0                                     # the CLI never approves a card
    history = run_json(engine, ["history", "--limit", "20"])[1]
    assert history["lines"] and all("text" not in line for line in history["lines"])
    code, paused = run_json(engine, ["pause"])
    assert code == 0 and paused["paused"]["kind"] == "owner"
    code, _ = run_json(engine, ["act", "click", "--label", "Search"])
    assert code == desktop.EXIT_REFUSED                                       # the pause holds for the CLI too
    assert run_json(engine, ["resume"])[1]["paused"] is None
    assert run_json(engine, ["stop"])[1]["on"] is False


def test_no_chat_yet_and_desktop_off_are_said_plainly(engine):
    code, _, err = run_cli(engine, ["status"])
    assert code == desktop.EXIT_REFUSED and "carlegid desktop start" in err
    engine.http.app.state.services.settings.desktop_agent.enabled = False
    code, _, err = run_cli(engine, ["doctor"])
    assert code == desktop.EXIT_ERROR and "desktop_agent.enabled" in err


def test_the_console_view_says_mode_target_next_step_and_verdict(engine):
    run_cli(engine, ["start", "--mode", "simulation"])
    run_cli(engine, ["act", "click", "--label", "Search"])
    code, out, _ = run_cli(engine, ["status", "--watch", "--count", "2", "--interval", "0.25"])
    assert code == 0 and out.count("CarlEgid Desktop - chat") == 2 and "\x1b[" not in out    # no terminal codes
    for label in ("Mode         Simulazione", "Target", "Next step", "Last verdict"):
        assert label in out
    text = desktop_view.console({"chat_id": "c", "on": True, "mode": "direct", "paused": {"by": "owner"},
                                 "target": "push button \"Send\"", "next": "waiting", "last_verdict": "allow"})
    assert "PAUSED" in text and "only the owner resumes" in text and "allow" in text


# --------------------------------------------------------------------------- #
# External clients: MCP and ACP relays
# --------------------------------------------------------------------------- #

def _mcp(engine, token: str, messages: list[dict]) -> list[dict]:
    out = io.StringIO()
    server = desktop_uplink.DesktopMcp(RouteEngine(engine.http, token), out, io.StringIO())
    server.serve(io.StringIO("".join(json.dumps(message) + "\n" for message in messages)))
    return [json.loads(line) for line in out.getvalue().splitlines()]


def _tool(name: str, arguments: dict | None = None, ident: int = 3) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}}


def test_mcp_offers_only_the_granted_scopes_and_the_engine_refuses_the_rest(engine):
    chat = run_json(engine, ["start", "--mode", "background"])[1]["chat_id"]
    token = _new_client(engine.http, chat)                                 # default: observe, status
    answers = _mcp(engine, token, [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        _tool("desktop_act", {"action": "click", "label": "Search"}, 3),
        _tool("desktop_observe", {}, 4)])
    assert [answer["id"] for answer in answers] == [1, 2, 3, 4]
    listed = {tool["name"] for tool in answers[1]["result"]["tools"]}
    assert {"desktop_observe", "desktop_status", "desktop_pause", "desktop_stop"} <= listed
    assert not listed & {"desktop_act", "desktop_annotate", "desktop_resume"}
    assert answers[2]["result"]["isError"] is True and "REFUSED (403)" in answers[2]["result"]["content"][0]["text"]
    assert answers[3]["result"]["isError"] is False and answers[3]["result"]["structuredContent"]["untrusted"]
    assert engine.fixture.app.inputs == 0


def test_mcp_approve_or_resume_of_the_owners_pause_is_refused(engine):
    chat = run_json(engine, ["start", "--mode", "background"])[1]["chat_id"]
    every = ["observe", "status", "locate", "verify", "history", "annotate", "act"]
    token = _new_client(engine.http, chat, every, "all-scopes")
    run_cli(engine, ["pause"])                                              # the OWNER's pause
    answers = _mcp(engine, token, [_tool("desktop_resume", {}, 1), _tool("desktop_approve", {}, 2),
                                   _tool("desktop_start", {"mode": "direct"}, 3),
                                   _tool("desktop_act", {"action": "click", "label": "Search"}, 4)])
    assert all(answer["result"]["isError"] for answer in answers)
    assert "REFUSED (403)" in answers[0]["result"]["content"][0]["text"]
    assert "REFUSED (409)" in answers[3]["result"]["content"][0]["text"]  # the pause holds
    assert run_json(engine, ["status"])[1]["paused"]["kind"] == "owner" and engine.fixture.app.inputs == 0
    other = _mcp(engine, "cdc_" + "0" * 40, [_tool("desktop_status", {}, 1)])
    assert "REFUSED (401)" in other[0]["result"]["content"][0]["text"]       # a token of no client


def test_acp_slash_desktop_relays_with_the_client_token_only(engine, monkeypatch):
    from carlegid_cli import acp_sessions

    chat = run_json(engine, ["start", "--mode", "background"])[1]["chat_id"]
    token = _new_client(engine.http, chat)
    monkeypatch.setattr(desktop_uplink, "uplink", lambda base_url, token_=None: RouteEngine(engine.http, token_))
    assert desktop_uplink.acp_command("http://127.0.0.1:9", "status", token="").startswith("/desktop: no desktop")
    assert "Mode" in desktop_uplink.acp_command("http://127.0.0.1:9", "status", token=token)
    refused = desktop_uplink.acp_command("http://127.0.0.1:9", "act click label=Search", token=token)
    assert "REFUSED (403)" in refused
    assert "REFUSED (403)" in desktop_uplink.acp_command("http://127.0.0.1:9", "resume", token=token)
    assert desktop_uplink.acp_arguments(["click", "x=10", "y=-2", "label=Send"]) == {
        "action": "click", "x": 10, "y": -2, "label": "Send"}

    def no_commands(path):
        raise EngineError(404, "no file commands")

    class Server:
        def __init__(self):
            self.client, self.sent = SimpleNamespace(base_url="http://127.0.0.1:9", get=no_commands), []

        def update(self, session, update):
            self.sent.append(update["content"]["text"])

        def log(self, text):
            pass

    monkeypatch.setenv(desktop_uplink.TOKEN_ENV, token)
    server = Server()
    assert acp_sessions.builtin(server, SimpleNamespace(session_id="s"), "/desktop status")
    assert "Mode" in server.sent[-1]
    assert any(item["name"] == "desktop" for item in acp_sessions.available_commands(server, "s"))


class _Recorder(http.server.BaseHTTPRequestHandler):
    seen: list[dict] = []

    def do_POST(self):  # noqa: N802
        self.seen.append(dict(self.headers))
        body = b'{"command": "status", "status": "ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_the_uplink_sends_only_the_client_token_never_the_local_proof(tmp_path, monkeypatch):
    from carlegid_cli import local_proof

    monkeypatch.setattr(cli_client, "CLI_CONFIG", tmp_path / "cli.json")
    monkeypatch.setattr(local_proof.LocalKey, "current", lambda self: "the-owner-proof")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        assert desktop_uplink.call(desktop_uplink.uplink(url, "cdc_client"), "status")["status"] == "ok"
    finally:
        server.shutdown()
        server.server_close()
    headers = {key.lower(): value for key, value in _Recorder.seen[-1].items()}
    assert headers["authorization"] == "Bearer cdc_client"
    assert local_proof.HEADER.lower() not in headers
    assert desktop_uplink.uplink(url, "cdc_client").local_key() is None
    code_err = io.StringIO()
    assert desktop_uplink.run_mcp(url, io.StringIO(""), io.StringIO(), code_err, token="") == 1
    assert desktop_uplink.TOKEN_ENV in code_err.getvalue()


# --------------------------------------------------------------------------- #
# Headless simulation
# --------------------------------------------------------------------------- #

def test_simulate_runs_headless_in_simulazione_with_zero_inputs(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_HOME", str(ROOT))
    monkeypatch.setenv("CARLEGID_PYTHON", sys.executable)
    monkeypatch.setattr(cli_client, "CLI_CONFIG", tmp_path / "cli.json")
    args = SimpleNamespace(json=True, steps=None)
    out, err = io.StringIO(), io.StringIO()
    assert desktop.simulate(args, out, err) == 0, err.getvalue()
    report = json.loads(out.getvalue())
    assert report["mode"] == "simulation" and report["inputs_to_the_app"] == 0
    assert any(step.get("status") == "simulated" for step in report["steps"])
