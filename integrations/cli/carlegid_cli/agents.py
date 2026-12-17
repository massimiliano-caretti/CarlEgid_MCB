"""
`carlegid start AGENT [-- agent arguments]` (UNS-18): an installed coding agent started in this folder and pointed at
the running engine's own compatible endpoint (/v1: OpenAI Chat Completions and Responses, Anthropic Messages;
docs/CLIENTS.md). `carlegid start` with no agent still starts CarlEgid itself (carlegid_cli/launch.py).

  claude    Claude Code         Anthropic Messages   ANTHROPIC_BASE_URL / _AUTH_TOKEN / _MODEL (+ the background model),
                                                     a cache-stable prefix and the engine's window for compaction
  opencode  OpenCode            Chat Completions     an inline config (OPENCODE_CONFIG_CONTENT), --model carlegid/MODEL
  pi        pi coding agent     Chat Completions     CarlEgid's own agent folder with its models.json (never ~/.pi)
  codex     Codex CLI           Responses            -c overrides of a "carlegid" provider (~/.codex untouched)
  aider     Aider               Chat Completions     OPENAI_API_BASE / OPENAI_API_KEY, --model openai/MODEL
  qwen      Qwen Code           Chat Completions     OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL

Nothing is installed: an agent that is not on the PATH (or in the usual user folders) is reported, never fetched.
The user's own configuration files are never written. The endpoint's key travels only in the agent's environment,
never on its command line (other users can read a process list). The address, the key and the HTTPS trust come from
the engine's own Integrations data (GET /api/system/client-configs, owner only), so they always match the engine;
an engine that does not answer is a clear refusal. The model: --model, else the catalogue's installed coding choice;
"carlegid" = the full CarlEgid agent instead of the agent's own tools.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, TextIO

EXIT_OK, EXIT_ERROR = 0, 1
KEY_ENV = "CARLEGID_API_KEY"
USER_BINS = ("~/.npm-global/bin", "~/.local/bin", "~/.opencode/bin", "~/.claude/local", "~/.bun/bin")
OFFLINE = {"DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
# Claude Code's request prefix kept byte-stable, so the local model's prompt cache is reused at every step (2026-11-27,
# as Unsloth's `unsloth start`): no per-request attribution header and no token countdown in the system prompt, no
# experimental betas the endpoint does not speak
CACHE_STABLE = {"CLAUDE_CODE_ATTRIBUTION_HEADER": "0", "CLAUDE_CODE_TOTAL_TOKENS_REMINDER": "off",
                "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1"}
# A cloud route in the user's environment would win over ANTHROPIC_BASE_URL and bypass the local engine
CLAUDE_CLOUD_ENV = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_UNIX_SOCKET", "CLAUDE_CODE_USE_BEDROCK",
                    "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "ANTHROPIC_FOUNDRY_BASE_URL",
                    "ANTHROPIC_FOUNDRY_RESOURCE")
MIN_AUTO_COMPACT_WINDOW = 100_000     # Claude Code ignores a smaller CLAUDE_CODE_AUTO_COMPACT_WINDOW
COMPACT_OUTPUT_RESERVE = 20_000       # it reserves min(max output, 20k) before compacting


def claude_window_env(window: int | None) -> dict[str, str]:
    """
    Claude Code's window and compaction from the context the engine gives the model: unknown models are taken for
    200k, so a 32k local model never compacted and the engine refused the long requests.
    """
    if not window or window <= 0:
        return {}
    env = {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(window),
           "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(window) if window >= MIN_AUTO_COMPACT_WINDOW else ""}
    output = max(4096, window // 4)
    if output < COMPACT_OUTPUT_RESERVE:          # its 32k default output would take 20k of a 32k window
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(output)
    return env


@dataclass(frozen=True)
class Agent:
    name: str
    title: str
    program: str
    protocol: str                         # anthropic | chat | responses
    trust: str = "node"                   # how it trusts CarlEgid's local HTTPS authority: node | bundle


AGENTS: dict[str, Agent] = {agent.name: agent for agent in (
    Agent("claude", "Claude Code", "claude", "anthropic"),
    Agent("opencode", "OpenCode", "opencode", "chat"),
    Agent("pi", "pi coding agent", "pi", "chat"),
    Agent("codex", "Codex CLI", "codex", "responses", trust="bundle"),
    Agent("aider", "Aider", "aider", "chat", trust="bundle"),
    Agent("qwen", "Qwen Code", "qwen", "chat"),
)}


# --------------------------------------------------------------------------- #
# The machine
# --------------------------------------------------------------------------- #

def find_program(program: str, which: Callable[[str], str | None] = shutil.which) -> str | None:
    """The program on the PATH, else in the user-level install folders; None when it is not installed."""
    found = which(program)
    if found:
        return found
    for folder in USER_BINS:
        candidate = Path(os.path.expanduser(folder)) / program
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def own_folder(agent: Agent) -> Path:
    """CarlEgid's own state folder for an agent that needs a file of its own (beside the CLI configuration)."""
    from carlegid_cli.client import CLI_CONFIG

    return CLI_CONFIG.parent / "agents" / agent.name


# --------------------------------------------------------------------------- #
# The launch of each agent
# --------------------------------------------------------------------------- #

def launch(agent: Agent, binary: str, base: str, key: str, model: str, trust: Mapping[str, str],
           extra: list[str], window: int | None = None) -> tuple[list[str], dict[str, str], dict[Path, str]]:
    """(argv, environment additions, files written in CarlEgid's own folder) of one agent; window: the model's context
    on the engine (tokens), None when unknown."""
    v1 = f"{base.rstrip('/')}/v1"
    env = dict(trust)
    files: dict[Path, str] = {}
    argv = [binary]
    if agent.name == "claude":
        env.update(OFFLINE, ANTHROPIC_BASE_URL=base, ANTHROPIC_AUTH_TOKEN=key, ANTHROPIC_MODEL=model,
                   ANTHROPIC_DEFAULT_HAIKU_MODEL=model,        # one model on the GPU: background calls use it too
                   CLAUDE_CODE_SUBAGENT_MODEL=model)
        env.update(CACHE_STABLE)
        env.update(claude_window_env(window))
    elif agent.name == "opencode":
        config = {"$schema": "https://opencode.ai/config.json", "provider": {"carlegid": {
            "npm": "@ai-sdk/openai-compatible", "name": "CarlEgid",
            "options": {"baseURL": v1, "apiKey": f"{{env:{KEY_ENV}}}"}, "models": {model: {}}}},
            "model": f"carlegid/{model}"}
        env.update({KEY_ENV: key, "OPENCODE_CONFIG_CONTENT": json.dumps(config), "OPENCODE_DISABLE_AUTOUPDATE": "1"})
        argv += ["--model", f"carlegid/{model}"]
    elif agent.name == "pi":
        folder = own_folder(agent)
        files[folder / "models.json"] = json.dumps({"providers": {"carlegid": {
            "baseUrl": v1, "api": "openai-completions", "apiKey": f"${KEY_ENV}", "models": [{"id": model}]}}}, indent=2)
        env.update({KEY_ENV: key, "PI_CODING_AGENT_DIR": str(folder), "PI_TELEMETRY": "0"})
        argv += ["--provider", "carlegid", "--model", model]
    elif agent.name == "codex":
        provider = (f'{{name = "CarlEgid", base_url = "{v1}", wire_api = "responses", env_key = "{KEY_ENV}"}}')
        env[KEY_ENV] = key
        argv += ["-c", f'model="{model}"', "-c", 'model_provider="carlegid"', "-c", f"model_providers.carlegid={provider}"]
    elif agent.name == "aider":
        env.update(OPENAI_API_BASE=v1, OPENAI_API_KEY=key, AIDER_CHECK_UPDATE="false", AIDER_ANALYTICS="false")
        argv += ["--model", f"openai/{model}"]
    elif agent.name == "qwen":
        env.update(OPENAI_BASE_URL=v1, OPENAI_API_KEY=key, OPENAI_MODEL=model)
    return [*argv, *extra], env, files


# --------------------------------------------------------------------------- #
# The engine's endpoint
# --------------------------------------------------------------------------- #

def endpoint(client, model: str) -> tuple[str, str, dict, int | None]:
    """(base URL, key, trust variables by kind, the model's context window) from the engine's Integrations data (the
    key revealed: owner only)."""
    import urllib.parse

    configs = client.get(f"/api/system/client-configs?reveal=true&model={urllib.parse.quote(model)}") or {}
    shell = next((item.get("text") or "" for item in configs.get("clients") or [] if item.get("id") == "claude_code"), "")
    exported = dict(line.removeprefix("export ").split("=", 1) for line in shell.splitlines()
                    if line.startswith("export ") and "=" in line)
    trust = configs.get("trust") or {}
    window = configs.get("context_window")
    return (str(configs.get("base_url") or client.base_url), exported.get("ANTHROPIC_AUTH_TOKEN") or "local", trust,
            int(window) if isinstance(window, int) and window > 0 else None)


def default_model(client) -> str | None:
    """The catalogue's coding choice when it is installed (the same proposal as the model guide)."""
    proposal = ((client.get("/api/system/model-catalogue") or {}).get("proposals") or {}).get("coding") or {}
    return proposal.get("model") if proposal.get("installed") else None


# --------------------------------------------------------------------------- #
# Command
# --------------------------------------------------------------------------- #

def list_agents(out: TextIO, which=shutil.which) -> int:
    for agent in AGENTS.values():
        found = find_program(agent.program, which)
        out.write(f"{agent.name:<9} {agent.title:<17} {found or 'not installed'}\n")
    out.write("CarlEgid never installs an agent: install it yourself, then: carlegid start AGENT\n")
    return EXIT_OK


def _call(argv: list[str], env: dict[str, str]) -> int:
    """The agent in the foreground of this terminal; Ctrl+C is the agent's (the CLI only waits)."""
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN) if sys.platform != "win32" else None
    try:
        return subprocess.call(argv, env=env)
    finally:
        if previous is not None:
            signal.signal(signal.SIGINT, previous)


def cmd_start_agent(args, extra: list[str], out: TextIO, err: TextIO, *, client=None, runner=_call,
                    which=shutil.which, environ: Mapping[str, str] | None = None) -> int:
    from carlegid_cli.client import EngineClient, EngineError, default_engine_url, default_token

    if args.list_agents:
        return list_agents(out, which)
    agent = AGENTS.get(str(args.agent).lower())
    if agent is None:
        err.write(f"error: unknown agent '{args.agent}' (known: {', '.join(AGENTS)}); `carlegid start` alone "
                  "starts CarlEgid\n")
        return EXIT_ERROR
    binary = find_program(agent.program, which)
    if binary is None:
        err.write(f"error: {agent.title} is not installed ('{agent.program}' not found). CarlEgid never installs "
                  f"it: install it yourself, then run carlegid start {agent.name} again\n")
        return EXIT_ERROR
    try:
        client = client or EngineClient(args.engine or default_engine_url(), token=default_token())
        model = args.model or default_model(client)
        if not model:
            err.write("error: no installed coding model: choose one with --model NAME (or --model carlegid)\n")
            return EXIT_ERROR
        base, key, trust, window = endpoint(client, model)
        if key == "local":                          # no api_key: this computer's own proof (SEC-16b), when it has one
            key = getattr(client, "local_key", lambda: None)() or key
    except EngineError as exc:
        err.write("error: " + ("CarlEgid is not running: start it first with `carlegid start`" if exc.status == 0
                               else exc.detail) + "\n")
        return EXIT_ERROR
    argv, additions, files = launch(agent, binary, base, key, model, trust.get(agent.trust) or {},
                                    extra[1:] if extra[:1] == ["--"] else extra, window)
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
    env = {**(os.environ if environ is None else environ), **additions}
    if agent.name == "claude":
        for name in CLAUDE_CLOUD_ENV:               # the endpoint's token, not a cloud key or route, signs the requests
            env.pop(name, None)
    err.write(f"{agent.title} on {base} with model {model} (in {os.getcwd()})\n")
    err.flush()
    try:
        return runner(argv, env)
    except OSError as exc:
        err.write(f"error: could not start {agent.program}: {exc}\n")
        return EXIT_ERROR
