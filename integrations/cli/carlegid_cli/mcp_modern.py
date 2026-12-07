"""
`carlegid mcp-serve`, protocol revision 2026-07-28 (the stateless "modern" era), next to the handshake revisions of
carlegid_cli/mcp_serve.py. Checked against modelcontextprotocol.io/specification/2026-07-28/ (basic, basic/versioning,
basic/patterns/mrtr, basic/transports/stdio, server/discover, server/tools) and its schema.ts on 2026-10-15.

Behind integrations.mcp_serve.revision_2026 (the engine says it in GET /api/mcp-serve/tools; an engine that does not
say = off). Off: every request is served exactly as before (server/discover answers -32601, a request with the
per-request _meta goes to the handshake handlers). The setting is read once per process, at the first request that
carries the modern envelope.

Which era a request belongs to: "A request carrying modern per-request `_meta` is served statelessly according to this
revision. An `initialize` request selects legacy semantics" (basic/versioning, "A dual-era server selects its behavior
from how the client opens"). Here a request whose params._meta holds `io.modelcontextprotocol/protocolVersion`, or
the method server/discover, is modern; initialize never is. Both eras are served on the same stdio process ("A
dual-era server MAY serve both eras concurrently on the same endpoint or process").

  every modern request  params._meta must hold protocolVersion and clientCapabilities, otherwise -32602 ("A request
                        missing any required field is malformed; the server MUST reject it with JSON-RPC error code
                        -32602", basic "Per-request protocol fields"). A version other than 2026-07-28 is -32022 with
                        data {supported, requested} ("If the server does not implement the requested version ... it
                        MUST respond with an UnsupportedProtocolVersionError listing the versions it does support",
                        basic/versioning). `supported` names 2026-07-28 and the handshake revisions (reachable through
                        initialize), as the spec's own example does, so a dual-era client without 2026-07-28 falls
                        back to initialize. Methods other than server/discover, tools/list, tools/call,
                        resources/list, resources/read, resources/templates/list and the tasks extension's tasks/get,
                        tasks/update, tasks/cancel (carlegid_cli/mcp_tasks.py) are -32601 (ping is not a 2026-07-28
                        request). Every result carries "resultType": "complete" ("Servers
                        implementing this protocol version MUST include this field", schema.ts Result) and
                        _meta["io.modelcontextprotocol/serverInfo"] ("Servers SHOULD include ... in every result's
                        _meta").
  server/discover       {supportedVersions: ["2026-07-28"], capabilities: {tools: {listChanged: false}, resources: {},
                        extensions: {"io.modelcontextprotocol/tasks": {}}}, instructions,
                        ttlMs, cacheScope} ("Servers MUST implement server/discover"; DiscoverResult extends
                        CacheableResult, whose ttlMs and cacheScope are required). ttlMs 0 ("The response SHOULD be
                        considered immediately stale": the owner's settings can change the offer) and cacheScope
                        "private" (the list is the owner's).
  tools/list            the handshake pages and cursor, descriptors with the 2025-11-25 fields (schema.ts Tool: name,
                        title, description, inputSchema, outputSchema, annotations; CarlEgid has no icons), plus
                        ttlMs 0 and cacheScope "private" (ListToolsResult extends CacheableResult).
  tools/call            the CallToolResult of 2025-11-25 (input validation errors are isError results, structured
                        content with its serialized JSON) plus resultType. A permission dialog is a Multi Round-Trip
                        Request (basic/patterns/mrtr): when the request's clientCapabilities declare elicitation (form
                        mode: an empty object or one that lists "form"), the answer is an InputRequiredResult
                        {resultType: "input_required", inputRequests: {"permission": {method: "elicitation/create",
                        params: {mode: "form", message, requestedSchema}}}, requestState}; the client retries tools/call
                        with the same name and arguments plus inputResponses and requestState ("clients include
                        inputResponses and, if provided by the server, requestState in the request parameters",
                        server/tools). Without the capability the question is denied ("Servers MUST NOT send an
                        inputRequests that the client has not declared support for in its capabilities", mrtr) and the
                        call reports the refusal, as for the handshake revisions without elicitation.

requestState: the call keeps running in the engine, suspended at its permission dialog, while the client asks the user;
the state names it. It is "attacker-controlled input" that here decides which waiting call an answer resolves, so it
is integrity-protected ("servers MUST protect its integrity (e.g. HMAC or AEAD) and MUST reject state that fails
verification", mrtr): HMAC-SHA256 with a key made at the start of the process, over the call's handle, the tool name,
a digest of the arguments and an expiry (the permission timeout: "a short expiry (TTL)" and "an identifier for the
originating request ... a digest of its salient parameters", mrtr). State that fails verification, has expired, names
another tool or other arguments, or a call that is no longer waiting is -32602. A retry without the answer is asked
again ("the server SHOULD respond with a new InputRequiredResult requesting the missing information again"). A call
whose client never retries ("Servers MUST NOT assume that clients will fulfill the inputRequests or retry") is denied
after the permission timeout, and when the client closes stdin. Stdio has no authenticated principal to bind.

Chat (state across requests): "Servers MUST NOT rely on prior requests over the same connection to establish context"
(basic "Statelessness"). The modern requests of a process share ONE CarlEgid chat of their own (never the handshake
session's): it holds the audit entries, the folder the server was started in and the history, i.e. configuration of
this process, not context set by a request. No choice made in one request reaches another: the dialog offers "Allow
once" and "Deny" only (no "always allow in this session", a session the protocol no longer has), and every call starts
its own turn grants in the engine (engine/integrations/mcp_server.py run_call: permissions.begin_turn).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from typing import TYPE_CHECKING, Any, Callable

from carlegid_cli import __version__
from carlegid_cli.acp import (ALLOW_ONCE, CONFIRM_DESTRUCTIVE, DENY, INVALID_PARAMS, METHOD_NOT_FOUND, RpcError)
from carlegid_cli.client import BackgroundStream, EngineError
from carlegid_cli.mcp_tasks import TASK_METHODS, TASKS_EXTENSION, TaskBridge

if TYPE_CHECKING:
    from carlegid_cli.mcp_serve import CallState, McpServer

MODERN_VERSION = "2026-07-28"
MODERN_VERSIONS = (MODERN_VERSION,)
UNSUPPORTED_PROTOCOL_VERSION = -32022           # schema.ts UNSUPPORTED_PROTOCOL_VERSION
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"
SERVER_INFO = {"name": "carlegid", "title": "CarlEgid", "version": __version__}
CACHE_HINTS = {"ttlMs": 0, "cacheScope": "private"}
INPUT_KEY = "permission"                        # the key of our one input request
RESOURCE_METHODS = ("resources/list", "resources/read", "resources/templates/list")
PROMPT_METHODS = ("prompts/list", "prompts/get")
# No "always allow in this session": nothing chosen in one request may reach another (module docstring)
MODERN_CHOICES = ((ALLOW_ONCE, "Allow once"), (DENY, "Deny"))
MODERN_DESTRUCTIVE_CHOICES = ((CONFIRM_DESTRUCTIVE, "Yes, do it"), (DENY, "No"))


def claims(method: str, params: dict) -> bool:
    """True when the request opens in the 2026-07-28 era (server/discover, or the per-request version in _meta)."""
    if method == "initialize":
        return False
    meta = params.get("_meta")
    return method == "server/discover" or (isinstance(meta, dict) and META_VERSION in meta)


def envelope(params: dict, supported: tuple[str, ...]) -> tuple[str, dict, dict]:
    """(version, client capabilities, client info) of a modern request, or the -32602 / -32022 error."""
    meta = params.get("_meta")
    if not isinstance(meta, dict):
        raise RpcError(INVALID_PARAMS, f"params._meta must carry {META_VERSION} and {META_CAPABILITIES}")
    missing = [key for key in (META_VERSION, META_CAPABILITIES) if key not in meta]
    if missing:
        raise RpcError(INVALID_PARAMS, f"params._meta is missing the required field(s): {', '.join(missing)}")
    version, capabilities = meta[META_VERSION], meta[META_CAPABILITIES]
    if not isinstance(version, str) or not isinstance(capabilities, dict):
        raise RpcError(INVALID_PARAMS, "the protocol version must be a string and the client capabilities an object")
    if version not in MODERN_VERSIONS:
        raise RpcError(UNSUPPORTED_PROTOCOL_VERSION, "Unsupported protocol version",
                       {"supported": [*MODERN_VERSIONS, *supported], "requested": version})
    info = meta.get(META_CLIENT_INFO)
    return version, capabilities, info if isinstance(info, dict) else {}


def complete(result: dict) -> dict:
    """A final result of this revision: resultType and the server's identity in _meta."""
    return {**result, "resultType": "complete", "_meta": {META_SERVER_INFO: dict(SERVER_INFO)}}


def elicitation_allowed(capabilities: dict) -> bool:
    """Form-mode elicitation declared in this request (an empty object means form mode, as in 2025-11-25)."""
    capability = capabilities.get("elicitation")
    return isinstance(capability, dict) and (not capability or "form" in capability)


def decision_from(answer: Any, choices: tuple) -> str:
    """The engine decision of an ElicitResult; anything but an accepted, offered choice is a refusal."""
    if isinstance(answer, dict) and answer.get("action") == "accept":
        chosen = str((answer.get("content") or {}).get("decision") or "")
        if chosen in {value for value, _ in choices}:
            return chosen
    return DENY


def arguments_digest(name: str, arguments: dict) -> str:
    canonical = json.dumps({"name": name, "arguments": arguments}, sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class StateSigner:
    """requestState = base64url(payload).base64url(HMAC-SHA256(payload)), with a key that lives as long as the process."""

    def __init__(self, key: bytes | None = None):
        self._key = key or secrets.token_bytes(32)

    def _mac(self, payload: bytes) -> bytes:
        return hmac.new(self._key, payload, hashlib.sha256).digest()

    def sign(self, handle: str, name: str, arguments: dict, ttl: float) -> str:
        payload = json.dumps({"h": handle, "d": arguments_digest(name, arguments), "e": time.time() + ttl},
                             separators=(",", ":")).encode()
        return f"{base64.urlsafe_b64encode(payload).decode()}.{base64.urlsafe_b64encode(self._mac(payload)).decode()}"

    def verify(self, state: Any, name: str, arguments: dict) -> str:
        """The handle of a valid state for this very call; -32602 otherwise."""
        try:
            encoded, _, mac = str(state).partition(".")
            payload = base64.urlsafe_b64decode(encoded.encode())
            valid = hmac.compare_digest(base64.urlsafe_b64decode(mac.encode()), self._mac(payload))
            data = json.loads(payload) if valid else {}
        except (ValueError, TypeError):
            valid, data = False, {}
        if not valid or not isinstance(data, dict):
            raise RpcError(INVALID_PARAMS, "requestState failed verification")
        if float(data.get("e") or 0) < time.time():
            raise RpcError(INVALID_PARAMS, "requestState has expired: call the tool again")
        if data.get("d") != arguments_digest(name, arguments):
            raise RpcError(INVALID_PARAMS, "requestState belongs to another tool call")
        return str(data.get("h") or "")


class ModernCall:
    """One tools/call in the engine across its round trips: its event stream and the dialog it waits on."""

    def __init__(self, stream: BackgroundStream, state: "CallState", name: str, arguments: dict):
        self.stream, self.state, self.name, self.arguments = stream, state, name, arguments
        self.progress: Any = None                     # mcp_serve.Progress of the round being served
        self.question: dict | None = None             # the permission_request waiting for the client's answer
        self.choices: tuple = ()
        self.expiry: threading.Timer | None = None


class ModernEra:
    """The 2026-07-28 methods of one McpServer (module docstring)."""

    def __init__(self, server: "McpServer"):
        self.server = server
        self.signer = StateSigner()
        self._enabled: bool | None = None
        self._waiting: dict[str, ModernCall] = {}     # handle -> a call suspended at a permission dialog
        self._lock = threading.Lock()
        self.conversation_id: str | None = None
        self.tasks = TaskBridge(self)                 # the tasks extension (I213 M3)

    def enabled(self) -> bool:
        """integrations.mcp_serve.revision_2026, asked once (an engine that does not say it = off)."""
        if self._enabled is None:
            answer = self.server.client.get("/api/mcp-serve/tools") or {}
            self._enabled = bool(answer.get("revision_2026"))
        return self._enabled

    def route(self, method: str, legacy: dict[str, Callable[[dict], Any]]) -> Callable[[dict], Any]:
        """The handler of a request that claims the modern era; with the setting off, exactly the old behaviour."""
        def handle(params: dict) -> Any:
            if not self.enabled():
                if method not in legacy:
                    raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")
                return legacy[method](params)
            from carlegid_cli.mcp_serve import SUPPORTED_VERSIONS
            version, capabilities, info = envelope(params, SUPPORTED_VERSIONS)
            if method == "server/discover":
                return self.discover()
            if method == "tools/list":
                return complete({**self.server.list_tools(params, version), **CACHE_HINTS})
            if method == "tools/call":
                return self.call_tool(params, version, capabilities, info)
            if method in TASK_METHODS:
                return self.tasks.handle(method, params, capabilities, info)
            if method in PROMPT_METHODS:
                listing = CACHE_HINTS if method == "prompts/list" else {}
                return complete({**self.server.prompt_method(method, params), **listing})
            if method in RESOURCE_METHODS:
                listing = CACHE_HINTS if method != "resources/read" else {}        # CacheableResult lists
                return complete({**self.server.resource_method(method, params), **listing})
            raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")
        return handle

    def discover(self) -> dict:
        from carlegid_cli.mcp_serve import INSTRUCTIONS
        from carlegid_cli.mcp_serve import CAPABILITIES
        capabilities = {**CAPABILITIES, "extensions": {TASKS_EXTENSION: {}}}
        return complete({"supportedVersions": list(MODERN_VERSIONS), "capabilities": capabilities,
                         "instructions": INSTRUCTIONS, **CACHE_HINTS})

    def _conversation(self, info: dict) -> str:
        """The chat of this process's modern requests (its own, never the handshake session's)."""
        with self._lock:
            if self.conversation_id is None:
                name = str(info.get("name") or "")[:60]
                self.server.new_conversation(f"MCP {MODERN_VERSION}: {name}" if name else f"MCP {MODERN_VERSION}",
                                             lambda created: setattr(self, "conversation_id", created))
            return self.conversation_id

    # -- tools/call -----------------------------------------------------------

    def call_tool(self, params: dict, version: str, capabilities: dict, info: dict) -> dict:
        from carlegid_cli.mcp_serve import CallState

        name = params.get("name")
        arguments = params.get("arguments") if params.get("arguments") is not None else {}
        if not isinstance(name, str) or not name:
            raise RpcError(INVALID_PARAMS, "tools/call needs a tool name")
        if not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "arguments must be an object")
        if params.get("requestState") is not None:
            call = self._resume(params, name, arguments)
            if call.question is not None:                  # the answer is missing: asked again
                return self._suspend(call, version)
        else:
            state = CallState()
            state.conversation_id = self._conversation(info)
            body = {"conversation_id": state.conversation_id, "name": name, "call_id": state.call_id,
                    "arguments": self.tasks.engine_arguments(name, arguments, capabilities)}   # ask_agent: a task
            call = ModernCall(BackgroundStream(self.server.client.stream_chat(body, path="/api/mcp-serve/call")),
                              state, name, arguments)
        from carlegid_cli.mcp_serve import Progress
        progress = Progress(self.server, params, version)
        if call.progress is not None and progress.token == call.progress.token:
            progress.count = call.progress.count            # the same token across round trips: still increasing
        call.progress = progress
        request_id = getattr(self.server._request, "id", None)
        with self.server._calls_lock:
            self.server._calls[request_id] = call.state     # notifications/cancelled reaches this round
        try:
            return self._advance(call, version, capabilities)
        finally:
            with self.server._calls_lock:
                if not call.state.cancelled:
                    self.server._calls.pop(request_id, None)

    def _resume(self, params: dict, name: str, arguments: dict) -> ModernCall:
        handle = self.signer.verify(params["requestState"], name, arguments)
        with self._lock:
            call = self._waiting.pop(handle, None)
        if call is None:
            raise RpcError(INVALID_PARAMS, "requestState names no call waiting for an answer: call the tool again")
        if call.expiry is not None:
            call.expiry.cancel()
        responses = params.get("inputResponses")
        answer = responses.get(INPUT_KEY) if isinstance(responses, dict) else None
        if answer is not None and call.question is not None:
            self._decide(call, decision_from(answer, call.choices))
        return call

    def _advance(self, call: ModernCall, version: str, capabilities: dict) -> dict:
        """Reads the call's events until its result, or until a dialog the client is asked to answer."""
        result: dict | None = None
        while True:
            try:
                event = call.stream.next(timeout=0.5)
            except StopIteration:
                break
            if event is None:
                continue
            kind = event.get("type")
            if kind == "permission_request":
                call.question = event
                call.choices = MODERN_DESTRUCTIVE_CHOICES if event.get("destructive") else MODERN_CHOICES
                if call.state.cancelled:
                    self._decide(call, DENY)
                elif not elicitation_allowed(capabilities):
                    self.server.log(f"the request declares no elicitation: {event.get('tool')} denied")
                    self._decide(call, DENY)
                else:
                    return self._suspend(call, version)
            elif kind == "status" and call.progress is not None:
                call.progress.status(event)
            elif kind == "tool_result":
                result = event
        if call.stream.failure is not None:
            raise call.stream.failure
        answer = self.server._call_result(result, version)
        return self.tasks.as_task(call.name, call.arguments, result, capabilities) or complete(answer)

    def _suspend(self, call: ModernCall, version: str) -> dict:
        """The InputRequiredResult of the dialog the call waits on; the call stays in the engine until answered."""
        from carlegid_cli.mcp_serve import decision_schema, permission_message

        handle = secrets.token_urlsafe(16)
        timeout = self.server.permission_timeout
        call.expiry = threading.Timer(timeout, self._expire, args=(handle,))
        call.expiry.daemon = True
        with self._lock:
            self._waiting[handle] = call
        call.expiry.start()
        question = call.question or {}
        request = {"method": "elicitation/create",
                   "params": {"mode": "form", "message": permission_message(question),
                              "requestedSchema": decision_schema(call.choices, version)}}
        return {"resultType": "input_required", "inputRequests": {INPUT_KEY: request},
                "requestState": self.signer.sign(handle, call.name, call.arguments, timeout),
                "_meta": {META_SERVER_INFO: dict(SERVER_INFO)}}

    def _decide(self, call: ModernCall, decision: str) -> None:
        question, call.question = call.question or {}, None
        try:
            self.server.client.resolve_permission(str(question.get("request_id") or ""), decision)
        except EngineError as exc:
            self.server.log(f"could not send the decision: {exc.detail}")

    def _expire(self, handle: str) -> None:
        """No retry within the permission timeout: the question is a refusal (nothing runs without a choice)."""
        with self._lock:
            call = self._waiting.pop(handle, None)
        if call is not None:
            self.server.log(f"no answer to the permission request for {call.name}: denied")
            self._decide(call, DENY)
            self._drain(call)

    def _drain(self, call: ModernCall) -> None:
        """Reads a call nobody waits for to its end (in the background), refusing any further dialog."""
        def run() -> None:
            while True:
                try:
                    event = call.stream.next(timeout=1.0)
                except StopIteration:
                    return
                if event is not None and event.get("type") == "permission_request":
                    call.question = event
                    self._decide(call, DENY)
        threading.Thread(target=run, daemon=True).start()

    def close(self) -> None:
        """The client closed stdin: every call still waiting for an answer is refused."""
        self.tasks.close()
        with self._lock:
            waiting, self._waiting = list(self._waiting.values()), {}
        for call in waiting:
            if call.expiry is not None:
                call.expiry.cancel()
            self._decide(call, DENY)
            self._drain(call)
