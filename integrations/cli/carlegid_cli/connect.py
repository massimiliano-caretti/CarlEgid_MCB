"""
`carlegid connect`: the coding clients that can use CarlEgid, the ready configuration of one, and the real check of a
client (STR-3, 2026-12-09, like `strata connect <app> --check`): the terminal twin of Settings > Integrations > Coding
clients.

    carlegid connect                                    the clients, the file each one reads, its protocol
    carlegid connect CLIENT [--model M] [--reveal]      CLIENT's configuration, ready to paste: the API key masked
                                                        unless --reveal (owner only, as on the page)
    carlegid connect CLIENT --check [--model M] [--output text|json]
                                                        the check: /v1/models, one short prompt and one tool call
                                                        sent the way CLIENT sends them, each with its latency. It
                                                        runs the model (small max_tokens): only when asked

The engine does the work (GET /api/system/client-configs, POST /api/system/client-configs/check, engine/integrations/
client_check.py), so the page and the terminal say the same. Owner only: from this computer the CLI is the owner; from
another device it needs an admin account's token (carlegid login, or CARLEGID_TOKEN).

Exit codes: 0 done (a check: every step ok), 1 the engine not reachable or refused, or a check that does not pass, 2 a
usage error (an unknown client), 3 a check that passes with a point to look at (watch).
"""

from __future__ import annotations

import json
from typing import Any, TextIO
from urllib.parse import urlencode

from carlegid_cli.client import EngineClient, EngineError

COMMAND = "connect"
EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_WATCH = 0, 1, 2, 3
CHECK_TIMEOUT_S = 600.0                  # two model calls, after a model load at worst
PROTOCOLS = {"chat": "OpenAI Chat Completions", "responses": "OpenAI Responses", "messages": "Anthropic Messages",
             "acp": "Agent Client Protocol (stdio)"}
CLIENT_PROTOCOLS = {"continue": "chat", "cline": "chat", "opencode": "chat", "aider": "chat", "codex": "responses",
                    "claude_code": "messages", "zed": "acp", "jetbrains": "acp"}
MARKS = {"ok": "OK   ", "watch": "WATCH", "bad": "FAIL ", "skipped": "SKIP "}
STEP_TITLES = {"models": "model list", "prompt": "a short prompt", "tool": "a tool call", "launcher": "launcher"}
VERDICTS = {"ok": "{client} works with {model}: it answers and its tool calls come back well formed.",
            "watch": "{client} reaches {model}, with a point to look at below.",
            "bad": "{client} cannot use {model} yet: see the first failed step below."}
OWNER_ONLY = ("the coding clients' configurations are for the owner: run this on the engine's computer, or sign in "
              "with an admin account (carlegid login, or CARLEGID_TOKEN)")


def add_parser(commands) -> None:
    connect = commands.add_parser(
        COMMAND, help="coding clients: list them, print one's configuration, or check it for real",
        description="Without CLIENT: the coding clients that can use CarlEgid. With CLIENT: its ready configuration "
                    "(the API key masked unless --reveal). With --check: the model list, one short prompt and one "
                    "tool call sent the way CLIENT sends them, each with its latency (it runs the model). Owner only.",
        epilog="Exit codes: 0 done (a check: every step ok), 1 the engine not reachable or refused, or a check that "
               "does not pass, 2 a usage error, 3 a check that passes with a point to look at.")
    connect.add_argument("client", nargs="?", metavar="CLIENT",
                         help=f"one of: {', '.join(CLIENT_PROTOCOLS)}")
    connect.add_argument("--model", help="the model the client uses (default: carlegid, the full agent)")
    connect.add_argument("--reveal", action="store_true", help="show the API key in the configuration (owner only)")
    connect.add_argument("--check", action="store_true", help="send one short prompt and one tool call as the client "
                                                              "does, and report each step")
    connect.add_argument("--output", choices=("text", "json"), default="text", help="the check's report (default text)")
    connect.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")


# --------------------------------------------------------------------------- #
# The words of a check (the same as the page's, in English)
# --------------------------------------------------------------------------- #

def step_words(step: dict[str, Any], model: str) -> str:
    detail = str(step.get("detail") or "")
    code = step.get("code")
    words = {
        "listed": f"{model} is listed and the key is accepted.",
        "not_listed": f"{model} is not in the model list.",
        "key_refused": "The API key was refused.",
        "unreachable": f"The engine did not answer: {detail}",
        "error": f"Error: {detail}",
        "answered": f"Answered: \"{step.get('text') or ''}\"",
        "empty": f"Answered with no text (stopped by {detail or '?'}): a thinking model may need more tokens.",
        "well_formed": f"{step.get('tool')}({json.dumps(step.get('arguments'))}) came back well formed.",
        "malformed": f"The tool call came back malformed: {detail}",
        "no_call": "The model answered with text instead of calling the tool: it may not support tools.",
        "cut": "The answer stopped before the tool call (the check's token limit).",
        "agent": "The CarlEgid agent runs its own tools: this client's tools are not called back. Choose a local "
                 "model (--model) for the client's agent features.",
        "skipped": "Not tried: the step before failed.",
        "found": f"The editor starts: {detail}",
        "not_installed": f"The editor starts: {detail} (scripts/install/install_cli.sh installs a shorter "
                         "`carlegid` command).",
    }
    return words.get(code, detail)


def render_check(report: dict[str, Any], name: str) -> str:
    state = report.get("state") if report.get("state") in VERDICTS else "watch"
    lines = [f"{MARKS[state].strip()}  " + VERDICTS[state].format(client=name, model=report.get("model")),
             f"      {PROTOCOLS.get(report.get('protocol'), report.get('protocol'))} at {report.get('url')}", ""]
    for step in report.get("steps") or []:
        timing = ""
        if step.get("latency_ms") is not None:
            timing = f"  {step['latency_ms']} ms"
            if step.get("first_token_ms") is not None:
                timing += f" (first event {step['first_token_ms']} ms)"
        title = STEP_TITLES.get(step.get("step"), step.get("step"))
        lines.append(f"  {MARKS.get(step.get('state'), 'WATCH')}  {title}{timing}")
        lines.append(f"         {step_words(step, str(report.get('model') or ''))}")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# The command
# --------------------------------------------------------------------------- #

def cmd_connect(client: EngineClient, args, stdout: TextIO, stderr: TextIO, stdin: Any = None) -> int:
    """`carlegid connect [CLIENT] [--check]`; stdin is not read (the signature of the other simple commands)."""
    name = (args.client or "").strip().lower().replace("-", "_")
    if name and name not in CLIENT_PROTOCOLS:
        stderr.write(f"error: unknown client {args.client!r}: one of {', '.join(CLIENT_PROTOCOLS)}\n")
        return EXIT_USAGE
    try:
        if args.check and name:
            report = client.request("POST", "/api/system/client-configs/check",
                                    {"client": name, "model": args.model or ""}, timeout=CHECK_TIMEOUT_S)
            label = _client_name(client, name, args.model)
            stdout.write(json.dumps(report, indent=2) + "\n" if args.output == "json" else render_check(report, label))
            return {"ok": EXIT_OK, "watch": EXIT_WATCH}.get(report.get("state"), EXIT_ERROR)
        if args.check:
            stderr.write("error: --check needs a CLIENT (carlegid connect CLIENT --check)\n")
            return EXIT_USAGE
        configs = _configs(client, args.model, args.reveal and bool(name))
    except EngineError as exc:
        stderr.write(f"error: {OWNER_ONLY if exc.status in (401, 403) else exc.detail}\n")
        return EXIT_ERROR
    if not name:
        stdout.write(_listing(configs))
        return EXIT_OK
    item = next((entry for entry in configs.get("clients") or [] if entry.get("id") == name), None)
    if item is None:
        stderr.write(f"error: this engine has no configuration for {name}\n")
        return EXIT_ERROR
    key_note = "" if configs.get("revealed") or not configs.get("key_set") else \
        "# the API key is masked: add --reveal to print it\n"
    stdout.write(f"# {item['name']}: {item['file']}\n{key_note}{item['text']}")
    if not item["text"].endswith("\n"):
        stdout.write("\n")
    return EXIT_OK


def _configs(client: EngineClient, model: str | None, reveal: bool) -> dict[str, Any]:
    query = urlencode({**({"model": model} if model else {}), **({"reveal": "true"} if reveal else {})})
    return client.request("GET", "/api/system/client-configs" + (f"?{query}" if query else "")) or {}


def _client_name(client: EngineClient, name: str, model: str | None) -> str:
    try:
        configs = _configs(client, model, False)
    except EngineError:
        return name
    return next((entry.get("name") for entry in configs.get("clients") or [] if entry.get("id") == name), name)


def _listing(configs: dict[str, Any]) -> str:
    lines = [f"Coding clients of CarlEgid at {configs.get('base_url')} (model {configs.get('model')}):", ""]
    for item in configs.get("clients") or []:
        protocol = PROTOCOLS.get(CLIENT_PROTOCOLS.get(item.get("id"), ""), "")
        lines.append(f"  {item.get('id', ''):<12} {item.get('name', ''):<34} {protocol}")
        lines.append(f"  {'':<12} {item.get('file', '')}")
    lines += ["", "carlegid connect CLIENT             its configuration, ready to paste (--reveal: with the key)",
              "carlegid connect CLIENT --check     one short prompt and one tool call as the client sends them"]
    return "\n".join(lines) + "\n"


__all__ = ["COMMAND", "add_parser", "cmd_connect", "render_check", "step_words"]
