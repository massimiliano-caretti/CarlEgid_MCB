"""
`carlegid mcp-serve`: a chosen subset of CarlEgid's tools as a Model Context Protocol (MCP) server, for other MCP
clients (Claude Desktop, editors, other agents). It runs only when the user (or the client's configuration) starts it.

Transport: JSON-RPC 2.0 over stdio, one JSON message per line (the MCP stdio transport); stdout carries ONLY protocol
messages, diagnostics go to stderr. Implemented directly with the standard library (the `mcp` package is not needed),
on the JSON-RPC plumbing of `carlegid acp` (carlegid_cli/acp.py: worker thread per request, serialized writes, our
own requests to the client with a timeout).

Protocol versions (SUPPORTED_VERSIONS; the handshake revisions, checked against modelcontextprotocol.io/specification/
<version>/ on 2026-10-14): 2025-11-25, 2025-06-18, 2025-03-26, 2024-11-05. `initialize` answers the requested
version when supported, otherwise the latest one (2025-11-25 basic/lifecycle "Version Negotiation"). The stateless
revision 2026-07-28 (server/discover, per-request _meta, resultType, input_required instead of elicitation/create) is
served next to them by carlegid_cli/mcp_modern.py, with integrations.mcp_serve.revision_2026 on; off, server/discover
answers -32601, which a dual-era client reads as a handshake server and falls back to initialize (2026-07-28
basic/versioning, compatibility matrix "Dual-era | Legacy | Works"). Everything below is the handshake era.

  client -> server
    initialize       {protocolVersion, capabilities, clientInfo} -> {protocolVersion, capabilities: {tools:
                     {listChanged: false}, resources: {}, prompts: {listChanged: false}} (no list is ever announced as
                     changed: no notification is sent; no resource subscriptions), serverInfo, instructions}
    ping             -> {}
    tools/list       {cursor?} -> {tools, nextCursor?}: pages of PAGE_SIZE tools; an unknown cursor is -32602
                     (2025-11-25 server/utilities/pagination). Each descriptor keeps only the fields of the negotiated
                     version (TOOL_FIELDS: annotations from 2025-03-26, title and outputSchema from 2025-06-18). The
                     tools are the ones the engine offers (settings integrations.mcp_serve; default a read-only set, a
                     tool that can change something only when the owner allowed it by name; with
                     integrations.mcp_serve.ask_agent on, also ask_agent(agent, task) and, for its background runs,
                     ask_agent_status / ask_agent_stop)
    tools/call       {name, arguments} -> {content: [{type: text, text}...], structuredContent?, isError}
                       unknown tool, arguments not an object      -> JSON-RPC error -32602 (all versions)
                       arguments that do not match the input schema (the engine's one strict check, always on
                         for MCP; error_kind "invalid_input") ->
                         2025-11-25: a result with isError true ("Input validation errors" are Tool Execution Errors,
                         2025-11-25 server/tools "Error Handling"); earlier versions: JSON-RPC error -32602 (their
                         "Error Handling" lists "Invalid arguments" among the protocol errors)
                       anything else that fails                   -> a result with isError true and the text
                       a tool with an output schema (2025-06-18 and later): structuredContent (validated by the engine:
                         a missing or non-conforming payload is an isError result, never sent) plus its serialized
                         JSON as text content
                       a result with resource links (I213 M4, the fine-tuning results; result["resources"]):
                         from 2025-06-18 one resource_link item each (uri, name, title, mimeType, size), and a small
                         text result also as an embedded resource (all versions); model weights are links only
    resources/list   {cursor?} -> {resources}: the fine-tuning runs' results (GET /api/mcp-serve/resources)
    resources/read   {uri} -> {contents}: one of those results only (POST /api/mcp-serve/resource); anything else is
                     -32602 "Resource not found" (2025-11-25 server/resources)
    resources/templates/list -> {resourceTemplates: []}
    prompts/list     -> {prompts}: the owner's saved prompts (prompt-<name>, its {{variables}} as arguments) and custom
                     agents (agent-<name>, argument task) (GET /api/mcp-serve/prompts; integrations.mcp_serve.prompts)
    prompts/get      {name, arguments} -> {description, messages}; an unknown name or a missing required argument is
                     -32602 (2025-11-25 server/prompts "Error Handling")
    notifications/cancelled {requestId}: the call is stopped in the engine (POST /api/mcp-serve/cancel), a permission
                     question still open for it is withdrawn (a refusal), and no response is sent (2025-11-25
                     basic/utilities/cancellation)
    a JSON-RPC batch (an array) is accepted while the negotiated version is 2025-03-26, the one revision that requires
                     it ("MUST support receiving JSON-RPC batches", 2025-03-26 basic; removed in 2025-06-18): one array
                     of responses; with any other version an array is an invalid request
  server -> client
    notifications/progress  {progressToken, progress, message}: the engine's status lines of a tools/call whose
                     request carried _meta.progressToken (Progress; `message` from 2025-03-26)
    elicitation/create   CarlEgid's permission dialogs, only with 2025-06-18 or later (the revision that added
                     elicitation) and when the client declared the elicitation capability (form mode for 2025-11-25).
                     The choices are the engine's decisions (allow once, always allow in this chat, deny; a destructive
                     action offers only "Yes, do it" and "No"), as `enum` + `enumNames` for 2025-06-18 and as
                     `oneOf: [{const, title}]` for 2025-11-25 (its titled single-select enum). Anything else - no
                     elicitation, a decline, a cancel, an error or NO answer within PERMISSION_TIMEOUT_S - is a DENY:
                     nothing runs without an explicit choice.

Every call runs in the engine through the agent loop's own permission path (engine/integrations/mcp_server.py):
permission policies, path rules, the destructive guard, the deletion guard and the protected paths apply exactly as in
a chat turn. The calls of one session share one CarlEgid chat (its code folder = the folder the server was started in,
or --folder), created at the first call.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, TextIO

from carlegid_cli import __version__
from carlegid_cli.acp import (ALLOW_ALWAYS, ALLOW_ONCE, CONFIRM_DESTRUCTIVE, DENY, INVALID_PARAMS, INVALID_REQUEST,
                              PERMISSION_TIMEOUT_S, AcpServer, RpcError)
from carlegid_cli.client import EngineClient, EngineError
from carlegid_cli.mcp_modern import ModernEra, claims

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
LATEST_VERSION = SUPPORTED_VERSIONS[0]
BATCH_VERSION = "2025-03-26"
# The fields of a tool descriptor each version defines (its schema.ts Tool interface)
TOOL_FIELDS = {
    "2024-11-05": ("name", "description", "inputSchema"),
    "2025-03-26": ("name", "description", "inputSchema", "annotations"),
    "2025-06-18": ("name", "title", "description", "inputSchema", "outputSchema", "annotations"),
    "2025-11-25": ("name", "title", "description", "inputSchema", "outputSchema", "annotations"),
    "2026-07-28": ("name", "title", "description", "inputSchema", "outputSchema", "annotations"),
}
STRUCTURED_FROM = "2025-06-18"            # structuredContent and elicitation exist from this revision on
INPUT_ERRORS_AS_RESULTS_FROM = "2025-11-25"
PAGE_SIZE = 100
RESOURCE_METHODS = ("resources/list", "resources/read", "resources/templates/list")
PROMPT_METHODS = ("prompts/list", "prompts/get")
RESOURCE_NOT_FOUND = INVALID_PARAMS                  # 2025-11-25 server/resources: "Resource not found" is -32602
LINK_FIELDS = ("uri", "name", "title", "mimeType", "size")
NORMAL_CHOICES = ((ALLOW_ONCE, "Allow once"), (ALLOW_ALWAYS, "Always allow in this session"), (DENY, "Deny"))
DESTRUCTIVE_CHOICES = ((CONFIRM_DESTRUCTIVE, "Yes, do it"), (DENY, "No"))
PROGRESS_TEXT_CHARS = 300
# the capabilities of every revision (no list is ever announced as changed: no notification is sent)
CAPABILITIES = {"tools": {"listChanged": False}, "resources": {}, "prompts": {"listChanged": False}}
INSTRUCTIONS = ("Tools of CarlEgid, a local assistant. Every call follows CarlEgid's permission policies: an action "
                "that needs permission is asked to the user, and a refusal is final.")


def permission_message(event: dict) -> str:
    """The text of an elicitation for one permission request: summary, warning, what a destructive action loses."""
    lines = [str(event.get("summary") or event.get("tool") or "CarlEgid asks for permission")]
    if event.get("warning"):
        lines.append(f"Warning: {event['warning']}")
    destructive = event.get("destructive") or {}
    for item in (destructive.get("items") or [])[:6]:
        lines.append(f"! {item.get('title') or ''}")
        lines += [f"    {line}" for line in (item.get("lines") or [])[:12]]
    return "\n".join(lines)


def resource_content(resources: list, version: str) -> list[dict]:
    """The resource links of a result (from 2025-06-18) and the embedded small texts (every version)."""
    content: list[dict] = []
    for item in resources:
        if not isinstance(item, dict) or not item.get("uri"):
            continue
        if version >= STRUCTURED_FROM:
            content.append({"type": "resource_link", **{key: item[key] for key in LINK_FIELDS if key in item}})
        if isinstance(item.get("text"), str):
            content.append({"type": "resource", "resource": {"uri": item["uri"], "mimeType": item.get("mimeType"),
                                                             "text": item["text"]}})
    return content


def shaped_tool(tool: dict, version: str) -> dict:
    """A descriptor with only the fields of `version` (TOOL_FIELDS)."""
    allowed = TOOL_FIELDS.get(version, TOOL_FIELDS[LATEST_VERSION])
    return {key: value for key, value in tool.items() if key in allowed}


def decision_schema(choices: tuple, version: str) -> dict:
    """The elicitation's requestedSchema: one required single-select of the engine's decisions."""
    if version >= "2025-11-25":
        decision = {"type": "string", "title": "CarlEgid permission",
                    "oneOf": [{"const": value, "title": label} for value, label in choices]}
    else:
        decision = {"type": "string", "title": "CarlEgid permission", "enum": [value for value, _ in choices],
                    "enumNames": [label for _, label in choices]}
    return {"type": "object", "required": ["decision"], "properties": {"decision": decision}}


def encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"tools:{offset}".encode()).decode()


def decode_cursor(cursor: Any) -> int:
    try:
        kind, _, number = base64.urlsafe_b64decode(str(cursor).encode()).decode().partition(":")
        if kind == "tools" and number.isdigit():
            return int(number)
    except (ValueError, UnicodeDecodeError):
        pass
    raise RpcError(INVALID_PARAMS, "Invalid cursor")


class Progress:
    """
    notifications/progress of one tools/call (2025-11-25 basic/utilities/progress): when the request's _meta carries a
    progressToken, each status line of the engine (what the tool is doing now) is sent as one notification, numbered
    1, 2, 3... (always increasing; no total: a tool's length is not known), with its text as `message` from 2025-03-26
    (the revision that added it). Without a token nothing is sent.
    """

    def __init__(self, server: Any, params: dict, version: str):
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        token = meta.get("progressToken")
        self.token = token if isinstance(token, (str, int)) and not isinstance(token, bool) else None
        self.server, self.version, self.count = server, version, 0

    def status(self, event: dict) -> None:
        text = str(event.get("text") or "").strip()
        if self.token is None or not text:
            return
        self.count += 1
        update: dict[str, Any] = {"progressToken": self.token, "progress": self.count}
        if self.version >= "2025-03-26":
            update["message"] = text[:PROGRESS_TEXT_CHARS]
        self.server.notify("notifications/progress", update)


class CallState:
    """A tools/call in progress: its engine call id and our elicitation requests (for notifications/cancelled)."""

    def __init__(self) -> None:
        self.call_id = uuid.uuid4().hex
        self.cancelled = False
        self.elicitations: set = set()
        self.conversation_id: str | None = None          # a 2026-07-28 call: the chat of the modern requests


class McpServer(AcpServer):
    log_prefix = "carlegid mcp-serve"

    def __init__(self, client_factory: Callable[[], EngineClient], folder: str, write: Callable[[str], None] | None = None,
                 err: TextIO | None = None, permission_timeout: float = PERMISSION_TIMEOUT_S):
        super().__init__(client_factory, write=write, err=err, permission_timeout=permission_timeout)
        self.folder = folder
        self.protocol_version = LATEST_VERSION
        self.client_capabilities: dict = {}
        self.client_name = ""
        self.conversation_id: str | None = None
        self._conversation_lock = threading.Lock()
        self._calls: dict[Any, CallState] = {}           # request id of a running tools/call -> its state
        self._calls_lock = threading.Lock()
        self._request = threading.local()                   # the JSON-RPC id of the request this thread serves
        self.modern = ModernEra(self)                       # the 2026-07-28 requests (carlegid_cli/mcp_modern.py)

    def handlers(self) -> dict[str, Callable[[dict], Any]]:
        legacy = {"initialize": self.initialize, "ping": lambda params: {}, "tools/list": self.list_tools,
                  "tools/call": self.call_tool,
                  **{name: (lambda params, name=name: self.resource_method(name, params)) for name in RESOURCE_METHODS},
                  **{name: (lambda params, name=name: self.prompt_method(name, params)) for name in PROMPT_METHODS}}
        method = getattr(self._request, "modern_method", None)
        return legacy if method is None else {method: self.modern.route(method, legacy)}

    def serve(self, stdin: TextIO) -> int:
        try:
            return super().serve(stdin)
        finally:
            self.modern.close()                             # a 2026-07-28 call still waiting for an answer: refused

    # -- JSON-RPC: batches, cancellation ----------------------------------------

    def handle_batch(self, messages: list) -> bool:
        if not self.initialized or self.protocol_version != BATCH_VERSION:
            return False
        if not messages:
            return False                                   # an empty array is an invalid request (JSON-RPC 2.0)
        replies: list[dict] = []
        lock = threading.Lock()

        def reply(message: dict) -> None:
            with lock:
                replies.append({"jsonrpc": "2.0", **message})

        workers = []
        for message in messages:
            if not isinstance(message, dict):
                reply({"id": None, "error": {"code": INVALID_REQUEST, "message": "Invalid request"}})
                continue
            worker = self.handle_message(message, reply)
            if worker is not None:
                workers.append(worker)

        def finish() -> None:
            for worker in workers:
                worker.join()
            if replies:                                    # only notifications: nothing is sent
                line = json.dumps(replies, ensure_ascii=False, separators=(",", ":"))
                with self._lock:
                    self._write_raw(line)

        finisher = threading.Thread(target=finish, daemon=True)
        self._threads.append(finisher)
        finisher.start()
        return True

    def notification(self, method: str, params: dict) -> None:
        if method == "notifications/cancelled":
            self.cancel_call(params.get("requestId"), str(params.get("reason") or ""))

    def suppressed(self, request_id: Any) -> bool:
        with self._calls_lock:
            state = self._calls.get(request_id)
            if state is None or not state.cancelled:
                return False
            del self._calls[request_id]                    # answered by silence: forgotten
            return True

    def cancel_call(self, request_id: Any, reason: str = "") -> None:
        """notifications/cancelled: stop the call in the engine, withdraw its open question, send no response."""
        with self._calls_lock:
            state = self._calls.get(request_id)
            if state is None or state.cancelled:
                return                                     # unknown or finished: ignored (the spec allows it)
            state.cancelled = True
        self.log(f"request {request_id} cancelled by the client{': ' + reason if reason else ''}")
        for elicitation in list(state.elicitations):
            pending = self._pending.get(elicitation)
            if pending is not None:
                pending.result = {"action": "cancel"}
                pending.event.set()
            self.notify("notifications/cancelled", {"requestId": elicitation, "reason": "the call was cancelled"})
        conversation_id = state.conversation_id or self.conversation_id
        if conversation_id is not None:
            try:
                self.client.post("/api/mcp-serve/cancel", {"conversation_id": conversation_id,
                                                           "call_id": state.call_id})
            except EngineError as exc:
                self.log(f"could not stop the call: {exc.detail}")

    # -- methods --------------------------------------------------------------

    def initialize(self, params: dict) -> dict:
        requested = str(params.get("protocolVersion") or "")
        self.protocol_version = requested if requested in SUPPORTED_VERSIONS else LATEST_VERSION
        capabilities = params.get("capabilities")
        self.client_capabilities = capabilities if isinstance(capabilities, dict) else {}
        info = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
        self.client_name = str(info.get("name") or "")[:60]
        self.initialized = True
        return {"protocolVersion": self.protocol_version,
                "capabilities": CAPABILITIES,
                "serverInfo": {"name": "carlegid", "title": "CarlEgid", "version": __version__},
                "instructions": INSTRUCTIONS}

    def list_tools(self, params: dict, version: str | None = None) -> dict:
        start = decode_cursor(params["cursor"]) if params.get("cursor") is not None else 0
        tools = (self.client.get("/api/mcp-serve/tools") or {}).get("tools") or []
        if start > len(tools):
            raise RpcError(INVALID_PARAMS, "Invalid cursor")
        result: dict[str, Any] = {"tools": [shaped_tool(tool, version or self.protocol_version)
                                            for tool in tools[start:start + PAGE_SIZE]]}
        if start + PAGE_SIZE < len(tools):
            result["nextCursor"] = encode_cursor(start + PAGE_SIZE)
        return result

    def resource_method(self, method: str, params: dict) -> dict:
        """resources/list, resources/read, resources/templates/list (I213 M4: the fine-tuning results only)."""
        if method == "resources/templates/list":
            return {"resourceTemplates": []}
        if method == "resources/list":
            return {"resources": (self.client.get("/api/mcp-serve/resources") or {}).get("resources") or []}
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri:
            raise RpcError(INVALID_PARAMS, "resources/read needs a uri")
        try:
            return {"contents": (self.client.post("/api/mcp-serve/resource", {"uri": uri}) or {}).get("contents") or []}
        except EngineError as exc:
            if exc.status == 404:
                raise RpcError(RESOURCE_NOT_FOUND, exc.detail or "Resource not found", {"uri": uri}) from exc
            raise

    def prompt_method(self, method: str, params: dict) -> dict:
        """prompts/list, prompts/get: the owner's saved prompts and custom agents (engine/integrations/mcp_prompts.py)."""
        if method == "prompts/list":
            return {"prompts": (self.client.get("/api/mcp-serve/prompts") or {}).get("prompts") or []}
        name, arguments = params.get("name"), params.get("arguments") or {}
        if not isinstance(name, str) or not name or not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "prompts/get needs a prompt name and an arguments object")
        try:
            answer = self.client.post("/api/mcp-serve/prompt", {"name": name, "arguments": arguments}) or {}
        except EngineError as exc:
            if exc.status in (400, 404):                    # 2025-11-25 server/prompts: invalid name or arguments
                raise RpcError(INVALID_PARAMS, exc.detail or "Invalid prompt", {"name": name}) from exc
            raise
        return {key: answer[key] for key in ("description", "messages") if key in answer}

    def _conversation(self) -> str:
        """The CarlEgid chat of this session (created at the first call, in the project that holds the folder)."""
        with self._conversation_lock:
            if self.conversation_id is None:
                self.new_conversation(f"MCP: {self.client_name}" if self.client_name else "MCP",
                                      lambda created: setattr(self, "conversation_id", created))
            return self.conversation_id

    def new_conversation(self, title: str, created: Callable[[str], None]) -> str:
        """
        A new CarlEgid chat in the project that holds the folder, with the folder as its code folder. `created`
        receives its id at once (before the folder and the title are set), so a cancellation can already reach it.
        """
        folder = Path(self.folder)
        conversation_id = str(self.client.create_conversation(project_id=self._project_for(folder))["id"])
        created(conversation_id)
        if folder.is_dir():
            self.client.set_code_folder(conversation_id, str(folder.resolve()))
        try:
            self.client.patch(f"/api/conversations/{conversation_id}", {"title": title})
        except EngineError as exc:
            self.log(f"chat title not set: {exc.detail}")
        return conversation_id

    def call_tool(self, params: dict) -> dict:
        request_id = getattr(self._request, "id", None)
        name = params.get("name")
        arguments = params.get("arguments") if params.get("arguments") is not None else {}
        if not isinstance(name, str) or not name:
            raise RpcError(INVALID_PARAMS, "tools/call needs a tool name")
        if not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "arguments must be an object")
        state = CallState()
        with self._calls_lock:
            self._calls[request_id] = state
        try:
            body = {"conversation_id": self._conversation(), "name": name, "arguments": arguments,
                    "call_id": state.call_id}
            if state.cancelled:                             # cancelled before it reached the engine: never started
                return {"content": [], "isError": True}
            result: dict | None = None
            progress = Progress(self, params, self.protocol_version)
            for event in self.client.stream_chat(body, path="/api/mcp-serve/call"):
                kind = event.get("type")
                if kind == "permission_request":
                    self._permission(event, state)
                elif kind == "status":
                    progress.status(event)
                elif kind == "tool_result":
                    result = event
            return self._call_result(result)
        finally:
            with self._calls_lock:
                if not state.cancelled:                     # a cancelled id stays known: no late response
                    self._calls.pop(request_id, None)

    def _serve_request(self, request_id: Any, method: str, params: dict, reply=None) -> None:
        self._request.id = request_id                       # each request has its own worker thread
        self._request.modern_method = method if claims(method, params) else None
        super()._serve_request(request_id, method, params, reply)

    def _call_result(self, result: dict | None, version: str | None = None) -> dict:
        """The engine's tool_result event as the CallToolResult of the negotiated version (module docstring)."""
        version = version or self.protocol_version
        if result is None:
            return {"content": [{"type": "text", "text": "CarlEgid returned no result for this call"}], "isError": True}
        text = str(result.get("output") or "")
        kind = str(result.get("error_kind") or "")
        if not result.get("ok", False) and (kind == "protocol" or (
                kind == "invalid_input" and version < INPUT_ERRORS_AS_RESULTS_FROM)):
            raise RpcError(INVALID_PARAMS, text.removeprefix("ERROR: "))
        files = [str(path) for path in result.get("files") or []]
        if files:
            text = (text + "\n\nFiles: " + ", ".join(files)).strip()
        content = [{"type": "text", "text": text}]
        answer: dict[str, Any] = {"content": content, "isError": not result.get("ok", False)}
        if "structured" in result and version >= STRUCTURED_FROM:
            answer["structuredContent"] = result["structured"]
            serialized = json.dumps(result["structured"], ensure_ascii=False)
            if text.strip() != serialized:                  # "SHOULD also return the serialized JSON in a TextContent"
                content.append({"type": "text", "text": serialized})
        content += resource_content(result.get("resources") or [], version)
        return answer

    # -- permissions ----------------------------------------------------------

    def _elicitation_allowed(self) -> bool:
        capability = self.client_capabilities.get("elicitation")
        if not isinstance(capability, dict) or self.protocol_version < STRUCTURED_FROM:
            return False
        # 2025-11-25: an empty object means form mode; a client that lists modes must list "form"
        return self.protocol_version < "2025-11-25" or not capability or "form" in capability

    def _permission(self, event: dict, state: CallState | None = None) -> None:
        """One permission dialog of the engine -> an elicitation; anything but an explicit choice is a refusal."""
        request_id = str(event.get("request_id") or "")
        choices = DESTRUCTIVE_CHOICES if event.get("destructive") else NORMAL_CHOICES
        decision = DENY
        if state is not None and state.cancelled:
            self.log(f"the call was cancelled: {event.get('tool')} denied")
        elif not self._elicitation_allowed():
            self.log(f"the client cannot answer permission requests (no elicitation): {event.get('tool')} denied")
        else:
            try:
                answer = self.request("elicitation/create", {"message": permission_message(event),
                                                             "requestedSchema": decision_schema(choices,
                                                                                                self.protocol_version)},
                                      timeout=self.permission_timeout,
                                      track=state.elicitations if state is not None else None)
                if isinstance(answer, dict) and answer.get("action") == "accept":
                    chosen = str((answer.get("content") or {}).get("decision") or "")
                    if chosen in {value for value, _ in choices}:
                        decision = chosen
            except TimeoutError:
                self.log(f"no answer to the permission request for {event.get('tool')}: denied")
            except RpcError as exc:
                self.log(f"permission request failed ({exc.message}): denied")
        try:
            self.client.resolve_permission(request_id, decision)
        except EngineError as exc:
            self.log(f"could not send the decision: {exc.detail}")


def run_mcp_serve(engine_url: str, token: str | None, folder: str | None = None, stdin: TextIO | None = None,
                  http: str | None = None) -> int:
    """
    Entry point of `carlegid mcp-serve`: serves the MCP client on stdin/stdout until it closes the pipe; with --http
    (http = "" or "HOST:PORT") the Streamable HTTP transport instead (carlegid_cli/mcp_http.py).
    """
    if http is not None:
        from carlegid_cli.mcp_http import run_http
        return run_http(engine_url, token, folder or os.getcwd(), http)
    server = McpServer(lambda: EngineClient(engine_url, token=token), folder or os.getcwd())
    try:
        return server.serve(stdin or sys.stdin)
    except KeyboardInterrupt:
        return 0
