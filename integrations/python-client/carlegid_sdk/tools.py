"""
Custom tools written in the script, offered to CarlEgid's agent through a small MCP server hosted by the SDK.

    @tool("add", "Add two numbers", {"a": float, "b": float})
    def add(args):
        return str(args["a"] + args["b"])

    calc = create_mcp_server("calc", [add])             # served on 127.0.0.1 when a turn uses it
    options = CarlEgidOptions(mcp_servers={"calc": calc}, allowed_tools=["mcp__calc__add"])

The server speaks MCP's Streamable HTTP transport with JSON answers (initialize, ping, tools/list, tools/call;
server/discover answered "method not found", so the engine's bridge falls back to the initialize handshake), on a
random loopback port, with a random bearer token in the Authorization header (another program of the computer
cannot call it). The chat request registers it for THAT chat only (engine/integrations/mcp_chat.py); the tools are
named mcp__<server>__<tool> and every call asks, so allowed_tools or can_use_tool answer it (or the owner).
Standard library only; a handler is a plain function or a coroutine function taking the arguments dict and
returning text, a JSON-able value or an MCP result {"content": [...]}; an exception becomes an error result.
The same server also runs on its own over stdio (serve_stdio): a tool of the owner's registered in CarlEgid for
good (`carlegid-sdk tool new / register`, scaffold.py and register.py).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import secrets
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = "2025-06-18"
METHOD_NOT_FOUND, INVALID_PARAMS, PARSE_ERROR = -32601, -32602, -32700
MAX_BODY = 8 * 1024 * 1024
PYTHON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}


# --------------------------------------------------------------------------- #
# Tool definitions
# --------------------------------------------------------------------------- #

@dataclass
class SdkTool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict], Any]

    def definition(self) -> dict:
        return {"name": self.name, "description": self.description, "inputSchema": self.input_schema}


def schema_of(spec: dict | None) -> dict:
    """A JSON schema as given, or one built from {"param": python type} (every parameter required)."""
    if not spec:
        return {"type": "object", "properties": {}}
    if spec.get("type") == "object" or "properties" in spec:
        return dict(spec)
    properties = {name: {"type": PYTHON_TYPES.get(kind, "string")} if isinstance(kind, type) else dict(kind)
                  for name, kind in spec.items()}
    return {"type": "object", "properties": properties, "required": list(properties)}


def tool(name: str, description: str, input_schema: dict | None = None) -> Callable[[Callable], SdkTool]:
    """Decorator: the function becomes an SdkTool of that name, description and input schema."""
    def wrap(handler: Callable) -> SdkTool:
        return SdkTool(name, description, schema_of(input_schema), handler)
    return wrap


def _content(value: Any) -> dict:
    if isinstance(value, dict) and isinstance(value.get("content"), list):
        return value
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return {"content": [{"type": "text", "text": text}], "isError": False}


def run_handler(handler: Callable[[dict], Any], arguments: dict) -> dict:
    """The MCP result of one call (a coroutine handler runs in its own event loop, in the server's thread)."""
    try:
        value = handler(arguments)
        if inspect.isawaitable(value):
            value = asyncio.run(_awaited(value))
        return _content(value)
    except Exception as exc:                                # the tool's failure is the agent's information
        return {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True}


async def _awaited(value: Any) -> Any:
    return await value


# --------------------------------------------------------------------------- #
# The JSON-RPC side (no I/O: tested on its own)
# --------------------------------------------------------------------------- #

def _error(ident: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


class SdkMcpServer:
    def __init__(self, name: str, tools: list[SdkTool], version: str = "1.0.0"):
        self.name, self.version = name, version
        self.tools = {item.name: item for item in tools}
        if len(self.tools) != len(tools):
            raise ValueError(f"MCP server {name}: two tools share a name")
        self.token = secrets.token_urlsafe(24)
        self.calls: list[tuple[str, dict]] = []           # every tools/call received (name, arguments)
        self._http: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def handle(self, message: Any) -> Any:
        """The answer to one JSON-RPC message (or batch); None for a notification."""
        if isinstance(message, list):
            answers = [answer for answer in map(self.handle, message) if answer is not None]
            return answers or None
        if not isinstance(message, dict) or "method" not in message:
            return _error(None, PARSE_ERROR, "not a JSON-RPC request")
        ident, method, params = message.get("id"), str(message["method"]), message.get("params") or {}
        if "id" not in message:
            return None                                     # notifications/initialized and the like
        if method == "initialize":
            wanted = str(params.get("protocolVersion") or "")
            return {"jsonrpc": "2.0", "id": ident, "result": {
                "protocolVersion": wanted if wanted in PROTOCOL_VERSIONS else DEFAULT_PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.name, "version": self.version}}}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": ident, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": ident, "result": {"tools": [t.definition() for t in self.tools.values()]}}
        if method == "tools/call":
            item = self.tools.get(str(params.get("name") or ""))
            if item is None:
                return _error(ident, INVALID_PARAMS, f"unknown tool: {params.get('name')}")
            arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            self.calls.append((item.name, arguments))
            return {"jsonrpc": "2.0", "id": ident, "result": run_handler(item.handler, arguments)}
        return _error(ident, METHOD_NOT_FOUND, f"method not found: {method}")

    # -- the HTTP server ----------------------------------------------------

    @property
    def url(self) -> str:
        if self._http is None:
            raise RuntimeError(f"MCP server {self.name} is not started")
        return f"http://127.0.0.1:{self._http.server_address[1]}/mcp"

    def start(self) -> str:
        """Serves on a random loopback port (idempotent); returns the address."""
        if self._http is None:
            self._http = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(self))
            self._http.daemon_threads = True
            self._thread = threading.Thread(target=self._http.serve_forever, name=f"mcp-{self.name}", daemon=True)
            self._thread.start()
        return self.url

    def stop(self) -> None:
        if self._http is not None:
            self._http.shutdown()
            self._http.server_close()
            self._http = self._thread = None

    def config(self) -> dict:
        """The entry of the chat request's mcp_servers (the server started first)."""
        return {"url": self.start(), "headers": {"Authorization": f"Bearer {self.token}"}}

    # -- the stdio side (a tool of its own, registered in CarlEgid: `carlegid-sdk tool new`) --------------------

    def serve_stdio(self, stdin: Any = None, stdout: Any = None) -> None:
        """
        MCP's stdio transport until stdin closes: one JSON-RPC message per line in, one answer per line out
        (nothing else is ever written on stdout; a broken line is answered with a parse error).
        """
        import sys
        source, sink = stdin or sys.stdin, stdout or sys.stdout
        for line in source:
            if not line.strip():
                continue
            try:
                answer = self.handle(json.loads(line))
            except ValueError:
                answer = _error(None, PARSE_ERROR, "invalid JSON")
            if answer is not None:
                sink.write(json.dumps(answer, ensure_ascii=False) + "\n")
                sink.flush()

    def __enter__(self) -> "SdkMcpServer":
        self.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.stop()


def create_mcp_server(name: str, tools: list[SdkTool], version: str = "1.0.0") -> SdkMcpServer:
    return SdkMcpServer(name, tools, version)


def _handler_for(server: SdkMcpServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:              # nothing on the script's stderr
            pass

        def _send(self, status: int, body: Any = None) -> None:
            raw = b"" if body is None else json.dumps(body).encode("utf-8")
            self.send_response(status)
            if body is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _authorized(self) -> bool:
            given = self.headers.get("Authorization") or ""
            return secrets.compare_digest(given.encode(), f"Bearer {server.token}".encode())

        def do_POST(self) -> None:
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._send(413, {"error": "too large"})
            try:
                message = json.loads(self.rfile.read(length) or b"null")
            except ValueError:
                return self._send(400, _error(None, PARSE_ERROR, "invalid JSON"))
            answer = server.handle(message)
            return self._send(202) if answer is None else self._send(200, answer)

        def do_GET(self) -> None:                           # no server-initiated stream
            self._send(405 if self._authorized() else 401)

        def do_DELETE(self) -> None:                        # end of a session: nothing kept per session
            self._send(200 if self._authorized() else 401)

    return Handler
