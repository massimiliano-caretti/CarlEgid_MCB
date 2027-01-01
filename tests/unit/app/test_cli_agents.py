"""
`carlegid start AGENT` (integrations/cli/carlegid_cli/agents.py): an installed coding agent pointed at the engine's
own endpoint, the key only in its environment (never on its command line), nothing installed, the user's own
configuration untouched. A fake engine client and a recording runner only: no agent is started, no network.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import stat
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))

from carlegid_cli import agents, app, client as client_module  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402

KEY = "sk-secret-1234"
BASE = "https://127.0.0.1:8780"
CONFIGS = {"base_url": BASE, "trust": {"node": {"NODE_EXTRA_CA_CERTS": "/ca.pem"}, "bundle": {"SSL_CERT_FILE": "/ca.pem"}},
           "clients": [{"id": "claude_code", "text": f"export ANTHROPIC_BASE_URL={BASE}\nexport ANTHROPIC_AUTH_TOKEN={KEY}\n"
                                                     "export ANTHROPIC_MODEL=m\n"}]}


class FakeClient:
    base_url = BASE

    def __init__(self, down=False, coding=None):
        self.down, self.coding, self.paths = down, coding, []

    def get(self, path):
        self.paths.append(path)
        if self.down:
            raise EngineError(0, "not reachable")
        if path.startswith("/api/system/model-catalogue"):
            return {"proposals": {"coding": self.coding or {}}}
        return CONFIGS


class Runner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, env):
        self.calls.append((argv, env))
        return 0


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    """No real ~/.npm-global or ~/.local/bin is searched, and CarlEgid's own folder is a temporary one."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(client_module, "CLI_CONFIG", tmp_path / "carlegid" / "cli.json")
    return tmp_path


def start(agent, *extra, model="qwen3-coder:30b", client=None, installed=True, list_agents=False):
    args = argparse.Namespace(agent=agent, model=model, engine=None, list_agents=list_agents)
    out, err, runner = io.StringIO(), io.StringIO(), Runner()
    code = agents.cmd_start_agent(args, list(extra), out, err, client=client or FakeClient(), runner=runner,
                                  which=lambda program: f"/bin/{program}" if installed else None, environ={"PATH": "/bin",
                                                                                                  "ANTHROPIC_API_KEY": "cloud"})
    return code, runner.calls, out.getvalue(), err.getvalue()


# --------------------------------------------------------------------------- #
# Each agent
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name", list(agents.AGENTS))
def test_every_agent_gets_the_endpoint_and_the_key_only_in_its_environment(name):
    code, calls, _, _ = start(name, "--", "--flag")
    assert code == 0
    ((argv, env),) = calls
    assert argv[0] == f"/bin/{agents.AGENTS[name].program}" and argv[-1] == "--flag"
    assert KEY not in " ".join(argv) and KEY in env.values()
    assert name == "pi" or any(BASE in value for value in [*env.values(), *argv])     # pi: its models.json


def test_claude_code_uses_the_anthropic_route_and_one_model():
    _, ((_, env),), _, _ = start("claude")
    assert env["ANTHROPIC_BASE_URL"] == BASE and env["ANTHROPIC_AUTH_TOKEN"] == KEY
    assert env["ANTHROPIC_MODEL"] == env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "qwen3-coder:30b"
    assert "ANTHROPIC_API_KEY" not in env and env["NODE_EXTRA_CA_CERTS"] == "/ca.pem"
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert env["CLAUDE_CODE_ATTRIBUTION_HEADER"] == "0" and env["CLAUDE_CODE_TOTAL_TOKENS_REMINDER"] == "off"
    assert "CLAUDE_CODE_MAX_CONTEXT_TOKENS" not in env                  # the engine did not say the window


def test_claude_code_compacts_inside_the_engines_window_and_drops_cloud_routes():
    configs = {**CONFIGS, "context_window": 32768}

    class Windowed(FakeClient):
        def get(self, path):
            return configs if path.startswith("/api/system/client-configs") else super().get(path)

    args = argparse.Namespace(agent="claude", model="m", engine=None, list_agents=False)
    runner = Runner()
    agents.cmd_start_agent(args, [], io.StringIO(), io.StringIO(), client=Windowed(), runner=runner,
                           which=lambda program: f"/bin/{program}",
                           environ={"PATH": "/bin", "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_CODE_OAUTH_TOKEN": "t"})
    ((_, env),) = runner.calls
    assert env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "32768" and env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == ""
    assert env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "8192"
    assert "CLAUDE_CODE_USE_BEDROCK" not in env and "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert agents.claude_window_env(131072)["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "131072"


def test_opencode_gets_an_inline_configuration():
    _, ((argv, env),), _, _ = start("opencode")
    config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert config["provider"]["carlegid"]["options"]["baseURL"] == f"{BASE}/v1"
    assert KEY not in env["OPENCODE_CONFIG_CONTENT"] and argv[1:3] == ["--model", "carlegid/qwen3-coder:30b"]


def test_codex_trusts_the_bundle_and_uses_responses():
    _, ((argv, env),), _, _ = start("codex")
    assert env["SSL_CERT_FILE"] == "/ca.pem" and "NODE_EXTRA_CA_CERTS" not in env
    assert any('wire_api = "responses"' in part for part in argv)


def test_pi_writes_only_carlegids_own_private_models_file(private_home):
    _, ((_, env),), _, _ = start("pi")
    models = Path(env["PI_CODING_AGENT_DIR"]) / "models.json"
    assert models.parent == private_home / "carlegid" / "agents" / "pi"
    assert json.loads(models.read_text())["providers"]["carlegid"]["baseUrl"] == f"{BASE}/v1"
    assert KEY not in models.read_text() and stat.S_IMODE(os.stat(models).st_mode) == 0o600
    assert not (private_home / "home" / ".pi").exists()


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #

def test_a_missing_agent_is_reported_and_never_installed():
    code, calls, _, err = start("claude", installed=False)
    assert code == 1 and calls == [] and "never installs" in err


def test_an_unknown_agent():
    code, calls, _, err = start("emacs")
    assert code == 1 and calls == [] and "known: claude" in err


def test_the_engine_must_be_running():
    code, calls, _, err = start("claude", client=FakeClient(down=True))
    assert code == 1 and calls == [] and "carlegid start" in err


def test_the_default_model_is_the_installed_coding_choice():
    _, ((_, env),), _, _ = start("claude", model=None, client=FakeClient(coding={"model": "c:7b", "installed": True}))
    assert env["ANTHROPIC_MODEL"] == "c:7b"
    code, calls, _, err = start("claude", model=None, client=FakeClient(coding={"model": "c:7b", "installed": False}))
    assert code == 1 and calls == [] and "--model" in err


def test_list_agents():
    code, calls, out, _ = start(None, list_agents=True, installed=False)
    assert code == 0 and calls == [] and "not installed" in out and "codex" in out


# --------------------------------------------------------------------------- #
# Through `carlegid start`
# --------------------------------------------------------------------------- #

def test_start_with_an_agent_goes_to_the_agent_and_never_to_the_launcher(monkeypatch):
    seen = {}
    monkeypatch.setattr(agents, "cmd_start_agent", lambda args, extra, out, err: seen.update(agent=args.agent,
                                                                                            extra=extra) or 0)
    monkeypatch.setattr("carlegid_cli.launch.engine_folder", lambda *a: pytest.fail("the launcher must not run"))
    code = app.main(["start", "claude", "--", "--continue"], stdin=io.StringIO(), stdout=io.StringIO(),
                    stderr=io.StringIO())
    assert code == 0 and seen == {"agent": "claude", "extra": ["--continue"]}


def test_model_without_an_agent_is_an_error(monkeypatch):
    monkeypatch.setattr("carlegid_cli.launch.engine_folder", lambda *a: pytest.fail("the launcher must not run"))
    err = io.StringIO()
    assert app.main(["start", "--model", "x"], stdin=io.StringIO(), stdout=io.StringIO(), stderr=err) == 1
    assert "go with an agent" in err.getvalue()


def test_the_parser_names_every_agent_without_loading_the_table():
    from carlegid_cli import launch

    assert launch.AGENT_NAMES == tuple(agents.AGENTS)


def test_without_an_api_key_the_agent_gets_this_computers_proof():
    """SEC-16b: with no api_key the agent's key slot carries the local owner proof (when this computer has one)."""
    keyless = {**CONFIGS, "clients": [{"id": "claude_code", "text": f"export ANTHROPIC_BASE_URL={BASE}\n"}]}

    class Keyless(FakeClient):
        def __init__(self, proof):
            super().__init__()
            self.proof = proof

        def get(self, path):
            self.paths.append(path)
            return keyless

        def local_key(self):
            return self.proof

    _, ((_, env),), _, _ = start("claude", client=Keyless("k" * 43))
    assert env["ANTHROPIC_AUTH_TOKEN"] == "k" * 43
    _, ((_, env),), _, _ = start("claude", client=Keyless(None))
    assert env["ANTHROPIC_AUTH_TOKEN"] == "local"                       # no proof file: as before
    _, ((_, env),), _, _ = start("claude")
    assert env["ANTHROPIC_AUTH_TOKEN"] == KEY                           # a configured api_key always wins
