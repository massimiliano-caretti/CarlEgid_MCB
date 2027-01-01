"""
An MCP server that speaks ONLY the stateless revision 2026-07-28, written with the standard library (stdio, one
JSON-RPC message per line), for the bridge tests (tests/unit/integrations/test_mcp_bridge_protocol.py). Every request
must carry the per-request _meta (protocolVersion 2026-07-28 and clientCapabilities), otherwise -32602; another
version is -32022 with the supported list; initialize is refused naming the versions it speaks ("A server that
supports only modern versions SHOULD name the protocol versions it supports in any error it returns to an initialize
request", 2026-07-28 basic/versioning).

  server/discover  {supportedVersions: ["2026-07-28"], capabilities: {tools: {}}, ttlMs, cacheScope}
  tools/list       echo
  tools/call       echo -> its "text" argument
Every request is also logged to the file named by the first argument (one JSON object per line), so a test can check
what the client sent.
"""

from __future__ import annotations

import json
import sys

VERSION = "2026-07-28"
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
LOG = sys.argv[1] if len(sys.argv) > 1 else None
ECHO = {"name": "echo", "description": "Echoes the text back.",
        "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}
CACHE = {"ttlMs": 0, "cacheScope": "public"}


class Refusal(Exception):
    def __init__(self, code: int, message: str, data=None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


def answer(method: str, params: dict) -> dict:
    if method == "initialize":
        raise Refusal(-32022, f"this server speaks only {VERSION}",
                      {"supported": [VERSION], "requested": str(params.get("protocolVersion") or "")})
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    if META_VERSION not in meta or META_CAPABILITIES not in meta:
        raise Refusal(-32602, "params._meta is missing the required fields")
    if meta[META_VERSION] != VERSION:
        raise Refusal(-32022, "Unsupported protocol version", {"supported": [VERSION], "requested": meta[META_VERSION]})
    if method == "server/discover":
        return {"resultType": "complete", "supportedVersions": [VERSION], "capabilities": {"tools": {}}, **CACHE,
                "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "modern-only", "version": "1.0"}}}
    if method == "tools/list":
        return {"resultType": "complete", "tools": [ECHO], **CACHE}
    if method == "tools/call" and params.get("name") == "echo":
        text = str((params.get("arguments") or {}).get("text", ""))
        return {"resultType": "complete", "content": [{"type": "text", "text": text}], "isError": False}
    if method == "tools/call":
        raise Refusal(-32602, f"Unknown tool: {params.get('name')}")
    raise Refusal(-32601, f"Method not found: {method}")


def main() -> int:
    for line in sys.stdin:
        if not line.strip():
            continue
        message = json.loads(line)
        if LOG:
            with open(LOG, "a", encoding="utf-8") as log:
                log.write(json.dumps(message) + "\n")
        if "id" not in message or "method" not in message:
            continue                                  # notifications (none is defined client -> server but cancelled)
        try:
            reply = {"jsonrpc": "2.0", "id": message["id"], "result": answer(message["method"], message.get("params") or {})}
        except Refusal as exc:
            error = {"code": exc.code, "message": exc.message}
            if exc.data is not None:
                error["data"] = exc.data
            reply = {"jsonrpc": "2.0", "id": message["id"], "error": error}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
