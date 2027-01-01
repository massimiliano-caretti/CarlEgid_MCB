"""
The engine's listening sockets: its own port (server.engine_port) and the artifacts origin (server.artifacts_port,
docs/ARTIFACTS.md §2), one uvicorn server on both.

The artifacts origin is a second socket of the same process rather than a separate server: the request is told
apart by the socket it reached (the ASGI scope's "server" port, engine/api/artifacts_origin.py), which no client can
forge, the network gate / Host check / TLS certificate are the engine's own, and no launcher (Linux, macOS, Windows)
has a process more to start. A port that cannot be opened is logged and the engine runs without it.
"""

from __future__ import annotations

import logging
import socket

import uvicorn

from engine.core.log_context import mask_server_addresses

logger = logging.getLogger(__name__)


def _bind(host: str, port: int) -> socket.socket:
    """A listening socket bound the way uvicorn binds its own (SO_REUSEADDR off Windows, IPv6 hosts too)."""
    return uvicorn.Config(app=None, host=host, port=port).bind_socket()


def sockets(host: str, engine_port: int, artifacts_port: int) -> list[socket.socket]:
    """The engine's socket (a failure is fatal, as before), then the artifacts' one when configured and free."""
    opened = [_bind(host, engine_port)]
    if artifacts_port and artifacts_port != engine_port:
        try:
            opened.append(_bind(host, artifacts_port))
        except (OSError, SystemExit) as error:          # uvicorn exits on a busy port
            logger.error("The artifacts origin could not listen on port %s (%s): artifact pages will not open "
                         "until it is free (server.artifacts_port)", artifacts_port, error)
    return opened


def serve(app, host: str, engine_port: int, artifacts_port: int, **options) -> None:
    """uvicorn.run on both sockets (options: log_level, proxy_headers, ssl_certfile, ssl_keyfile...)."""
    config = uvicorn.Config(app, host=host, port=engine_port, **options)
    mask_server_addresses()                              # no sign-in of an address in the log
    uvicorn.Server(config).run(sockets=sockets(host, engine_port, artifacts_port))
