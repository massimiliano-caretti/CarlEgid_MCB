"""
`carlegid start | stop | open | status | rotate-key | update`: the engine's launchers from the terminal (update:
carlegid_cli/update.py, FEAT-2). `carlegid start AGENT` starts an
installed coding agent on the running engine's endpoint instead (carlegid_cli/agents.py).

The CLI can be installed without the engine, so the engine folder comes from CARLEGID_HOME or the "engine_dir" key of
~/.config/carlegid/cli.json (written by scripts/install/install_cli.sh of that folder). On Linux and macOS the command
runs LINUX/<command>_carlegid.sh of the engine folder; `status` (no shell script) and every command on
Windows run `python -m engine.launch <command>` there. Extra arguments are passed on unchanged (e.g. --no-browser).

Exit codes: the launcher's own, 1 when the engine folder is unknown or not an engine folder.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Mapping, TextIO

from carlegid_cli.client import load_cli_config

LAUNCHERS = ("start", "stop", "open", "status", "rotate-key")
COMMANDS = (*LAUNCHERS, "login", "logout", "update")  # login / logout: account.py; update: update.py (FEAT-2)
SHELL_SCRIPTS = ("start", "stop", "open")             # <folder of SCRIPT_FOLDERS>/<command>_carlegid.sh
SCRIPT_FOLDERS = ("LINUX", "scripts/launch")          # the second: an engine folder of before 0828, or gone back to it
AGENT_NAMES = ("claude", "opencode", "pi", "codex", "aider", "qwen")   # carlegid_cli/agents.py AGENTS (loaded on use)
EXIT_ERROR = 1


# --------------------------------------------------------------------------- #
# Arguments
# --------------------------------------------------------------------------- #

def add_parsers(commands) -> None:
    helps = {"start": "start the engine and the web interface (in the background), or AGENT: a coding agent on it",
             "stop": "stop the engine and the web interface",
             "open": "start CarlEgid when needed and open it in an app window",
             "status": "which CarlEgid processes run, and the address",
             "rotate-key": "a new local owner key (server.local_owner_proof): every browser opens CarlEgid again "
                           "with its launcher"}
    for name in LAUNCHERS:
        command = commands.add_parser(name, help=helps[name],
                                      description=f"{helps[name][0].upper()}{helps[name][1:]}. The engine folder: "
                                                  "CARLEGID_HOME, else engine_dir of ~/.config/carlegid/cli.json "
                                                  "(set by scripts/install/install_cli.sh). Other arguments are "
                                                  "passed on to the launcher."
                                                  + (" With AGENT, that installed coding agent starts in this folder on "
                                                     "the running engine's endpoint (nothing is installed); arguments "
                                                     "after -- go to the agent." if name == "start" else ""))
        if name == "start":
            command.add_argument("--no-browser", action="store_true", help="do not open the browser")
            add_agent_arguments(command)
    from carlegid_cli.account import add_parsers as add_account_parsers
    add_account_parsers(commands)
    from carlegid_cli.update import add_parser as add_update_parser
    add_update_parser(commands)


def add_agent_arguments(start) -> None:
    """The agent form of `carlegid start` (carlegid_cli/agents.py runs it)."""
    start.add_argument("agent", nargs="?", help=f"a coding agent to start on CarlEgid's endpoint: {', '.join(AGENT_NAMES)}")
    start.add_argument("--model", help="agent form: the model (default: the installed coding model; carlegid = the "
                                       "full CarlEgid agent)")
    start.add_argument("--engine", metavar="URL", help="agent form: engine address (default: from config/settings.yaml)")
    start.add_argument("--list-agents", action="store_true", help="which coding agents are installed here")


# --------------------------------------------------------------------------- #
# Engine folder and launcher command
# --------------------------------------------------------------------------- #

def script_folder(folder: Path) -> Path | None:
    """Where this engine folder keeps its shell launchers."""
    return next((folder / name for name in SCRIPT_FOLDERS if (folder / name).is_dir()), None)


def is_engine_folder(folder: Path) -> bool:
    return (folder / "engine" / "launch.py").is_file() and script_folder(folder) is not None


def engine_folder(environ: Mapping[str, str] | None = None, config: Mapping | None = None) -> Path | None:
    """CARLEGID_HOME, else engine_dir of the CLI configuration; None when neither is set."""
    environ = os.environ if environ is None else environ
    config = load_cli_config() if config is None else config
    configured = environ.get("CARLEGID_HOME") or str(config.get("engine_dir") or "")
    return Path(configured).expanduser() if configured else None


def launcher_command(folder: Path, command: str, extra: list[str], *, platform: str | None = None,
                     python: str | None = None) -> list[str]:
    """The program and arguments that run `command` in the engine folder on this operating system."""
    platform = platform or sys.platform
    if command in SHELL_SCRIPTS and platform != "win32":
        return [str((script_folder(folder) or folder / SCRIPT_FOLDERS[0]) / f"{command}_carlegid.sh"), *extra]
    python = python or os.environ.get("CARLEGID_PYTHON") or sys.executable
    return [python, "-m", "engine.launch", command, *extra]


# --------------------------------------------------------------------------- #
# Command
# --------------------------------------------------------------------------- #

def cmd_launch(args: argparse.Namespace, extra: list[str], stderr: TextIO, *, runner=subprocess.call,
               environ: Mapping[str, str] | None = None, config: Mapping | None = None) -> int:
    if args.command == "update":                      # FEAT-2: the engine folder fast-forwarded (update.py)
        folder = engine_folder(environ, config)
        if extra:
            stderr.write(f"error: unrecognized arguments: {' '.join(extra)}\n")
            return EXIT_ERROR
        if folder is None or not is_engine_folder(folder):
            stderr.write("error: the engine folder is unknown or not an engine folder: run "
                         "scripts/install/install_cli.sh in it, or set CARLEGID_HOME\n")
            return EXIT_ERROR
        from carlegid_cli.update import cmd_update
        return cmd_update(args, folder, sys.stdout, stderr)
    if args.command not in LAUNCHERS:                 # login / logout
        from carlegid_cli.account import cmd_account
        if extra:
            stderr.write(f"error: unrecognized arguments: {' '.join(extra)}\n")
            return EXIT_ERROR
        return cmd_account(args, sys.stdout, stderr)
    if getattr(args, "agent", None) or getattr(args, "list_agents", False):
        from carlegid_cli.agents import cmd_start_agent
        return cmd_start_agent(args, extra, sys.stdout, stderr)
    if getattr(args, "model", None) or getattr(args, "engine", None):
        stderr.write("error: --model and --engine go with an agent: carlegid start AGENT --model NAME\n")
        return EXIT_ERROR
    folder = engine_folder(environ, config)
    if folder is None:
        stderr.write("error: the engine folder is unknown: run scripts/install/install_cli.sh in the engine folder, "
                     "or set CARLEGID_HOME\n")
        return EXIT_ERROR
    if not is_engine_folder(folder):
        stderr.write(f"error: {folder} is not a CarlEgid engine folder (no engine/ and LINUX/)\n")
        return EXIT_ERROR
    if getattr(args, "no_browser", False):
        extra = ["--no-browser", *extra]
    try:
        return runner(launcher_command(folder, args.command, extra), cwd=str(folder))
    except OSError as exc:                            # not executable, missing interpreter...
        stderr.write(f"error: could not run the launcher: {exc}\n")
        return EXIT_ERROR
