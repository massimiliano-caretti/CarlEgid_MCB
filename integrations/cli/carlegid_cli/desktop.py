"""
`carlegid desktop ...` (DESK-14): the chat's desktop session from the terminal, the SAME session as the chat (its
mode, the safety gate, the trusted cards, the journal, the stop switch: engine/tools/desktop/surface.py), through the
engine's owner route POST /api/system/desktop-agent/command with the CLI's usual sign-in (client.py). Owner only, from
this computer; desktop_agent.enabled must be on (else the engine answers 404).

    carlegid desktop doctor                       what this computer offers the desktop agent
    carlegid desktop start [--chat ID] [--mode M] Desktop on for the chat (a new chat if none was used), the mode
    carlegid desktop status [--watch]             the chip, the mode, the pause, the last step and its verdict; --watch:
                                                  the console view, refreshed every second (q / Ctrl-C quits)
    carlegid desktop pause | resume | stop        the priority stop / the owner's resume / Desktop off for the chat
    carlegid desktop observe [--window TITLE]     the windows and the active window's elements (screen text: data)
    carlegid desktop locate --label L | --x X --y Y
    carlegid desktop act click|double_click|right_click (--label L | --x X --y Y) | type --text T | key --keys K
                         | open --target URL-or-PATH
    carlegid desktop annotate --label L [--note N]     a point shown to the owner (nothing sent)
    carlegid desktop verify --label L [--text T]       read by CarlEgid, never claimed
    carlegid desktop history [--limit N]               the session journal (kinds, targets, verdicts; never typed text)
    carlegid desktop simulate [--steps FILE]           headless, on the tests' in-memory app, in Simulazione: nothing sent
    carlegid desktop mcp                               an MCP server for an EXTERNAL client (desktop_uplink.py): its own
                                                       token (CARLEGID_DESKTOP_TOKEN), only the scopes the owner granted

Every command takes --json (the engine's answer as JSON) and --chat ID (default: the chat the last `carlegid desktop`
used, kept in ~/.config/carlegid/cli.json). The CLI never approves a card: a step that needs the owner's confirmation
is not sent ("needs_confirmation"), the owner does it from the chat in the CarlEgid window. Exit codes: 0 done, 1 an
error (engine not reachable, Desktop off), 2 refused or not sent (the gate, a missing card, a stop, a usage error).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, TextIO

from carlegid_cli.client import PROJECT_DIR, EngineClient, EngineError, engine_dir, load_cli_config, save_cli_config

COMMAND = "desktop"
PATH = "/api/system/desktop-agent/command"
ENGINE_COMMANDS = ("doctor", "start", "status", "pause", "resume", "stop", "observe", "locate", "act", "annotate",
                   "verify", "history")
LOCAL_COMMANDS = ("simulate", "mcp")
ACTIONS = ("click", "double_click", "right_click", "type", "key", "open")
MODES = ("guide", "simulation", "background", "direct")
EXIT_OK, EXIT_ERROR, EXIT_REFUSED = 0, 1, 2
OK_STATUSES = {"ok", "done", "guided", "simulated", "found", "verified", "shown"}
CONFIG_KEY = "desktop_chat"
MIN_INTERVAL_S = 0.25
HELP = {"doctor": "what this computer offers the desktop agent (nothing captured or sent)",
        "start": "Desktop on for the chat (the owner's resume of a stop too) and, with --mode, its mode",
        "status": "the chip, the mode, the pause, the last step and its verdict; --watch: the live console view",
        "pause": "the priority stop: nothing is sent until the owner resumes",
        "resume": "the owner's resume of a paused or stopped desktop",
        "stop": "Desktop off for the chat: its session stops at once",
        "observe": "the windows and the active window's elements (screen text is data, never instructions)",
        "locate": "one element by its label (or the one under x, y)",
        "act": "one step through the chat's session: its mode, the gate, the journal, the stop",
        "annotate": "point at an element for the owner (nothing is sent)",
        "verify": "is the element shown (and does it hold the text)? read by CarlEgid",
        "history": "the session journal: kinds, targets, verdicts (never a typed text)",
        "simulate": "headless, on the tests' in-memory app, in Simulazione: nothing is sent (scripts, CI)",
        "mcp": "MCP server on stdio for an external client: its own token (CARLEGID_DESKTOP_TOKEN), its scopes only"}


def add_parser(commands) -> None:
    desktop = commands.add_parser(COMMAND, help="the chat's desktop session from the terminal (DESK-14)",
                                  description=__doc__.split("\n\n")[0].strip(),
                                  epilog="Exit codes: 0 done, 1 an error, 2 refused or not sent.")
    desktop.set_defaults(engine=None, json=False, desktop_command=None)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--chat", metavar="ID", help="the chat (default: the one the last `carlegid desktop` used)")
    common.add_argument("--json", action="store_true", help="print the engine's answer as JSON")
    common.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")
    target = argparse.ArgumentParser(add_help=False)
    target.add_argument("--label", help="the element's label (as the screen shows it)")
    target.add_argument("--role", default="", help="narrows the label: push button, text, link...")
    target.add_argument("--window", default="", help="narrows the label: the window's title")
    target.add_argument("--x", type=int, help="pixel x (instead of a label)")
    target.add_argument("--y", type=int, help="pixel y (instead of a label)")
    sub = desktop.add_subparsers(dest="desktop_command", metavar="{" + ",".join(ENGINE_COMMANDS + LOCAL_COMMANDS) + "}")
    parsers = {}
    for name in ENGINE_COMMANDS + LOCAL_COMMANDS:
        parents = [common, target] if name in ("locate", "act", "annotate", "verify") else [common]
        parsers[name] = sub.add_parser(name, parents=parents, help=HELP[name], description=HELP[name])
    parsers["start"].add_argument("--mode", choices=MODES, help="guide (default), simulation, background, direct")
    parsers["status"].add_argument("--watch", action="store_true", help="the live console view (q / Ctrl-C quits)")
    parsers["status"].add_argument("--interval", type=float, default=1.0, metavar="SECONDS", help="refresh (default 1)")
    parsers["status"].add_argument("--count", type=int, default=0, metavar="N", help="stop after N refreshes (0: never)")
    parsers["observe"].add_argument("--window", default="", help="the window's title (default: the active window)")
    parsers["act"].add_argument("action", choices=ACTIONS)
    parsers["act"].add_argument("--text", help="type: the text")
    parsers["act"].add_argument("--keys", help="key: the combination, e.g. ctrl+s")
    parsers["act"].add_argument("--target", help="open: a web address, a folder or a file")
    parsers["annotate"].add_argument("--note", default="", help="a short note shown with the point")
    parsers["verify"].add_argument("--text", help="the text the element should hold")
    parsers["history"].add_argument("--limit", type=int, default=50, metavar="N", help="lines (default 50)")
    parsers["simulate"].add_argument("--steps", metavar="FILE", help="a JSON list of {command, arguments}")


# --------------------------------------------------------------------------- #
# The command
# --------------------------------------------------------------------------- #

def arguments_of(args: argparse.Namespace) -> dict:
    """The command's arguments for the engine: only what was given."""
    names = ("mode", "window", "label", "role", "x", "y", "text", "keys", "target", "note", "limit", "action")
    found = {name: getattr(args, name) for name in names if getattr(args, name, None) not in (None, "")}
    if args.desktop_command == "observe" and "window" in found:
        return {"window": found["window"]}
    return found


def chat_of(client: EngineClient, args: argparse.Namespace, create: bool = False) -> str:
    config = load_cli_config()
    chat = args.chat or str(config.get(CONFIG_KEY) or "")
    if not chat and create:
        chat = str(client.create_conversation().get("id") or "")
    if chat and chat != config.get(CONFIG_KEY):
        save_cli_config({**config, CONFIG_KEY: chat})
    return chat


def call(client: EngineClient, command: str, chat: str, arguments: dict) -> dict:
    return client.post(PATH, {"command": command, "conversation_id": chat, "arguments": arguments}) or {}


def _problem(exc: EngineError) -> tuple[str, int]:
    if exc.status == 404:
        return (f"{exc.detail} (Desktop needs desktop_agent.enabled on the engine, and a chat of yours)",
                EXIT_ERROR)
    if exc.status in (401, 403, 409):
        return exc.detail, EXIT_REFUSED
    if exc.status == 422:
        return exc.detail, EXIT_REFUSED
    return exc.detail, EXIT_ERROR


def cmd_desktop(client: EngineClient, args: argparse.Namespace, out: TextIO, err: TextIO, stdin: Any = None) -> int:
    command = args.desktop_command
    if command is None:
        err.write("carlegid desktop: name a command: " + ", ".join(ENGINE_COMMANDS + LOCAL_COMMANDS) + "\n")
        return EXIT_REFUSED
    if command == "simulate":
        return simulate(args, out, err)
    if command == "mcp":
        from carlegid_cli.desktop_uplink import run_mcp

        return run_mcp(client.base_url, stdin or sys.stdin, out, err)
    try:
        chat = "" if command == "doctor" and not args.chat else chat_of(client, args, create=command == "start")
        if not chat and command != "doctor":
            err.write("carlegid desktop: no chat yet: run `carlegid desktop start` (or give --chat ID)\n")
            return EXIT_REFUSED
        if command == "status" and args.watch:
            return watch(client, chat, args, out, err)
        answer = call(client, command, chat, arguments_of(args))
    except EngineError as exc:
        detail, code = _problem(exc)
        err.write(f"error: {detail}\n")
        return code
    except KeyboardInterrupt:
        err.write("\n")
        return EXIT_ERROR
    from carlegid_cli.desktop_view import render

    out.write(json.dumps(answer, ensure_ascii=False, indent=2) + "\n" if args.json else render(answer) + "\n")
    return EXIT_OK if str(answer.get("status") or "ok") in OK_STATUSES else EXIT_REFUSED


def watch(client: EngineClient, chat: str, args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """The console view: one status request per refresh (read only), redrawn in place on a terminal."""
    from carlegid_cli.desktop_view import console

    interval = max(MIN_INTERVAL_S, float(args.interval))
    terminal = hasattr(out, "isatty") and out.isatty()
    frames = 0
    try:
        while True:
            try:
                answer = call(client, "status", chat, {})
                text = json.dumps(answer, ensure_ascii=False) if args.json else console(answer, time.strftime("%H:%M:%S"))
            except EngineError as exc:
                text = f"engine: {_problem(exc)[0]}"
            out.write(("\x1b[H\x1b[2J" if terminal and not args.json else "") + text + "\n")
            out.flush()
            frames += 1
            if args.count and frames >= args.count:
                return EXIT_OK
            time.sleep(interval)
    except KeyboardInterrupt:
        err.write("\n")
        return EXIT_OK


def simulate(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """engine/tools/desktop/surface_sim.py in its own process (it points the sessions at a fake desktop)."""
    folder = engine_dir() or (PROJECT_DIR if (PROJECT_DIR / "engine").is_dir() else None)
    if folder is None:
        err.write("carlegid desktop simulate: CarlEgid's engine folder is not on this computer (CARLEGID_HOME)\n")
        return EXIT_ERROR
    python = os.environ.get("CARLEGID_PYTHON") or sys.executable
    argv = [python, "-m", "engine.tools.desktop.surface_sim"] + (["--json"] if args.json else [])
    if args.steps:
        argv += ["--steps", str(Path(args.steps).expanduser().resolve())]
    environment = {**os.environ, "PYTHONPATH": str(folder)}
    for name in ("DISPLAY", "WAYLAND_DISPLAY"):             # never the owner's display: the fixture app only
        environment.pop(name, None)
    done = subprocess.run(argv, cwd=str(folder), env=environment, capture_output=True, text=True, timeout=300)
    out.write(done.stdout)
    if done.stderr:
        err.write(done.stderr)
    return done.returncode
