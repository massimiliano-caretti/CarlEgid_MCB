"""
The `carlegid-sdk` command (pyproject [project.scripts]; also `python -m carlegid_sdk`):

    carlegid-sdk tool new <name> [--lang python|typescript] [--dir PARENT]     an MCP server skeleton (scaffold.py)
    carlegid-sdk tool register <dir> [--project FOLDER] [--name N] [--yes] [--replace]
                                                                               into that folder's .mcp.json, approved
    carlegid-sdk tool register [<dir>] --url URL [--name N]                    a running HTTP server as a connector
    carlegid-sdk version                                                       the SDK's version

Nothing is installed by any of them: a command that would download packages is printed for the owner.
Exit code 0 on success, 1 on a refused or failed step (the reason on stderr), 2 for a wrong command line.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Callable

from carlegid_sdk.version import __version__


def _ask(question: str) -> bool:
    if not sys.stdin.isatty():
        return False
    return input(question + " [y/N] ").strip().lower() in ("y", "yes", "s", "si")


def parser() -> argparse.ArgumentParser:
    main = argparse.ArgumentParser(prog="carlegid-sdk", description="carlegid-sdk: own tools for CarlEgid and more.")
    commands = main.add_subparsers(dest="command", required=True)
    commands.add_parser("version", help="the SDK's version")
    tool = commands.add_parser("tool", help="own tools (MCP servers) for CarlEgid").add_subparsers(dest="action", required=True)
    new = tool.add_parser("new", help="write an MCP server skeleton, its test and its instructions")
    new.add_argument("name")
    new.add_argument("--lang", choices=["python", "typescript"], default="python")
    new.add_argument("--dir", default=".", help="the folder that gets the tool's folder (default: here)")
    register = tool.add_parser("register", help="register a tool in CarlEgid")
    register.add_argument("folder", nargs="?", default=None, help="the tool's folder (with carlegid-tool.json)")
    register.add_argument("--project", default=None, help="the code folder whose chats get its tools (default: here)")
    register.add_argument("--url", default=None, help="instead: the address of an MCP server over HTTP kept running")
    register.add_argument("--name", default=None, help="its name in CarlEgid (default: the manifest's)")
    register.add_argument("--yes", action="store_true", help="approve the project's server list without asking")
    register.add_argument("--replace", action="store_true", help="replace a different server of the same name")
    register.add_argument("--engine", default=None, help="the engine (default: CARLEGID_URL / this computer's)")
    register.add_argument("--token", default=None, help="an owner's token (default: CARLEGID_TOKEN; none on loopback)")
    return main


def _transport(args: argparse.Namespace) -> Any:
    from carlegid_client import CarlEgidClient
    return CarlEgidClient(args.engine, token=args.token)


def main(argv: list[str] | None = None, transport: Any = None, confirm: Callable[[str], bool] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "version":
        print(__version__)
        return 0
    from carlegid_client import CarlEgidError
    from carlegid_sdk.register import RegisterError, register_project, register_url
    from carlegid_sdk.scaffold import new_tool
    try:
        if args.action == "new":
            print(new_tool(args.name, args.lang, args.dir).summary())
            return 0
        folder = Path(args.folder).expanduser().resolve() if args.folder else None
        if args.url:
            result = register_url(transport or _transport(args), folder, args.url, name=args.name)
        elif folder is None:
            raise RegisterError("give the tool's folder (or --url for a server over HTTP)")
        else:
            project = Path(args.project or ".").expanduser().resolve()
            result = register_project(transport or _transport(args), folder, project, name=args.name, yes=args.yes,
                                      replace=args.replace, confirm=confirm or _ask)
        print(result.summary())
        return 0
    except (ValueError, FileExistsError, RegisterError) as exc:
        print(f"carlegid-sdk: {exc}", file=sys.stderr)
        return 1
    except CarlEgidError as exc:
        reason = "CarlEgid is not reachable" if exc.status == 0 else f"the engine refused it: {exc}"
        print(f"carlegid-sdk: {reason}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
