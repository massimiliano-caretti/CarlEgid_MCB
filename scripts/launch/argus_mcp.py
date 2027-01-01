"""
Argus's standalone MCP server (engine/domains/humanities/argus/server.py; docs/ARGUS.md).

    python scripts/launch/argus_mcp.py [--http] [--host 127.0.0.1] [--port 8790] [--root DIR ...] [--user ID] [--model M]

stdio by default (an MCP client starts it; stdout belongs to the protocol, logs go to stderr). It uses CarlEgid's
settings (config/settings.yaml + settings.local.yaml), its Ollama and its speech recogniser; the analyses are saved
in <data>/argus/<user>/ (user "local" by default). Files are read only inside the --root folders (default: the
current folder). Run it with CarlEgid's Python environment.

Client configuration (e.g. Claude Desktop / an editor):
    {"mcpServers": {"argus": {"command": "<carlegid python>", "args": ["<carlegid>/scripts/launch/argus_mcp.py",
                                                                        "--root", "<your documents>"]}}}
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Argus MCP server (manipulation and propaganda analysis)")
    parser.add_argument("--http", action="store_true", help="streamable HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--root", action="append", default=[], help="a folder whose files may be read (repeatable)")
    parser.add_argument("--user", default="", help="the saved-analyses folder's user (default: local)")
    parser.add_argument("--model", default="", help="Ollama model (default: argus.model, else ollama.default_model)")
    parser.add_argument("--config", default=None, help="settings file (default: CarlEgid's)")
    args = parser.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)

    from engine.core.settings import get_settings
    from engine.domains.humanities.argus.server import build_server, service_from_settings

    settings = get_settings(args.config)
    roots = [Path(root) for root in args.root] or [Path.cwd()]
    server = build_server(service_from_settings(settings, args.user, args.model), roots)
    if args.http:
        server.run("streamable-http", host=args.host, port=args.port)
    else:
        server.run("stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
