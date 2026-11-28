"""
`carlegid mcp list | get | add | remove`: CarlEgid's MCP connectors from the terminal, the way `claude mcp` manages
Claude Code's (2026-11-28, MCP plan block D). Every command goes through the running engine's owner routes
(GET / POST / DELETE /api/mcp/servers...): the same checks, the same 0600 store, the connector starts at once and its
tools become CarlEgid's (with the permission chosen: ask before every use, or auto).

    carlegid mcp list [--json]
    carlegid mcp get NAME [--json]
    carlegid mcp add NAME URL [-H "Authorization: Bearer ..."] [--permission ask|auto]
    carlegid mcp add NAME [-e KEY=VALUE]... [--root DIR]... -- COMMAND [ARGS...]
    carlegid mcp remove NAME

A URL (http:// or https://) is a Streamable HTTP server; anything else is a program started over stdio (found on the
PATH or an absolute path; never a shell line). Secrets (-e, -H) are stored by the engine and shown masked.
"""

from __future__ import annotations

import argparse
import json
from typing import Any, TextIO

COMMAND = "mcp"
ACTIONS = ("list", "get", "add", "remove")
EXIT_OK, EXIT_ERROR = 0, 1
SERVERS = "/api/mcp/servers"


def add_parsers(commands) -> None:
    mcp = commands.add_parser(COMMAND, help="list, add or remove CarlEgid's MCP connectors (like `claude mcp`)",
                              description=__doc__.split("\n\n")[1].strip())
    mcp.set_defaults(engine=None, json=False)
    actions = mcp.add_subparsers(dest="mcp_action", metavar="ACTION")
    for name, text in (("list", "the connectors, their status and tools"), ("get", "one connector, masked"),
                       ("add", "add a connector and start it"), ("remove", "remove a connector added here")):
        action = actions.add_parser(name, help=text, description=text)
        action.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")
        action.add_argument("--json", action="store_true", help="the engine's answer as JSON")
        if name in ("get", "add", "remove"):
            action.add_argument("name", help="the connector's name (lowercase letters, digits, - and _)")
        if name == "add":
            action.add_argument("-e", "--env", action="append", default=[], metavar="KEY=VALUE",
                                help="an environment variable of a stdio server (repeatable)")
            action.add_argument("-H", "--header", action="append", default=[], metavar="'NAME: VALUE'",
                                help="a request header of an HTTP server (repeatable)")
            action.add_argument("--permission", choices=("ask", "auto"), default="ask",
                                help="ask before every use (default) or auto")
            action.add_argument("--root", action="append", default=[], metavar="DIR",
                                help="a folder the server may work in (MCP roots; repeatable)")
            action.add_argument("target", nargs="*",       # after --: the command and its own options
                                help="the server's URL, or -- COMMAND [ARGS...]")


def custom_body(args: argparse.Namespace) -> dict[str, Any]:
    """The POST /api/mcp/servers/custom body of `carlegid mcp add` (ValueError on a malformed value)."""
    target = list(args.target or [])
    if target and target[0] == "--":
        target = target[1:]
    if not target:
        raise ValueError("give the server's URL, or -- COMMAND [ARGS...]")
    body: dict[str, Any] = {"name": args.name, "permission": args.permission, "roots": list(args.root)}
    if target[0].startswith(("http://", "https://")):
        if len(target) > 1 or args.env:
            raise ValueError("an HTTP server takes only its URL (headers with -H)")
        body["url"] = target[0]
    else:
        if args.header:
            raise ValueError("headers (-H) are only for an HTTP server")
        body["command"], body["args"] = target[0], target[1:]
    env, headers = {}, {}
    for item in args.env:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise ValueError(f"-e needs KEY=VALUE, not {item!r}")
        env[key] = value
    for item in args.header:
        key, sep, value = item.partition(":")
        if not sep or not key.strip():
            raise ValueError(f"-H needs 'NAME: VALUE', not {item!r}")
        headers[key.strip()] = value.strip()
    if env:
        body["env"] = env
    if headers:
        body["headers"] = headers
    return body


def _line(server: dict) -> str:
    tools = server.get("tools") or []
    mark = "" if server.get("removable") else "  (settings / plugin)"
    error = f" - {server['error']}" if server.get("error") else ""
    return f"{server['name']}: {server.get('status', '?')}{error}, {len(tools)} tool(s){mark}"


def run_command(client, args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from carlegid_cli.client import EngineError

    action = getattr(args, "mcp_action", None)
    if action not in ACTIONS:
        err.write("usage: carlegid mcp {list,get,add,remove} ...\n")
        return EXIT_ERROR
    try:
        if action == "add":
            answer = client.post(f"{SERVERS}/custom", custom_body(args))
        elif action == "remove":
            answer = client.request("DELETE", f"{SERVERS}/{args.name}")
        else:
            answer = client.get(SERVERS)
    except ValueError as exc:
        err.write(f"error: {exc}\n")
        return EXIT_ERROR
    except EngineError as exc:
        err.write(f"error: {exc.detail if exc.status else 'the engine is not running: carlegid start'}\n")
        return EXIT_ERROR
    servers = answer if isinstance(answer, list) else []
    if action == "get":
        found = next((server for server in servers if server.get("name") == args.name), None)
        if found is None:
            err.write(f"error: no connector named {args.name}\n")
            return EXIT_ERROR
        out.write(json.dumps(found, ensure_ascii=False, indent=2) + "\n" if args.json else
                  _line(found) + "\n" + "".join(f"  - {tool['name']}: {tool.get('description') or ''}\n"
                                                for tool in found.get("tools") or []))
        return EXIT_OK
    if args.json:
        out.write(json.dumps(servers, ensure_ascii=False, indent=2) + "\n")
    elif action == "list":
        out.write("".join(_line(server) + "\n" for server in servers) or "no MCP connector\n")
    else:
        verb = "added" if action == "add" else "removed"
        shown = next((server for server in servers if server.get("name") == args.name), None)
        out.write(f"{args.name} {verb}" + (f": {_line(shown)}" if shown else "") + "\n")
    return EXIT_OK


__all__ = ["COMMAND", "add_parsers", "custom_body", "run_command"]
