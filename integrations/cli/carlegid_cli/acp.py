"""
`carlegid acp`: CarlEgid as an Agent Client Protocol (ACP) agent, for Zed, JetBrains and the Neovim/Emacs plugins.

Transport: JSON-RPC 2.0 over stdio, one JSON message per line (UTF-8, no embedded newlines). stdout carries ONLY
protocol messages; diagnostics go to stderr. Implemented directly (standard library), protocol version 1:

  client -> agent
    initialize            {protocolVersion, clientCapabilities} -> {protocolVersion: 1, agentCapabilities, authMethods: [],
                          agentInfo}
    authenticate          -> {} (no methods: the engine authenticates this computer, or the CARLEGID_TOKEN of the CLI)
    session/new           {cwd, mcpServers} -> {sessionId, modes}: a new CarlEgid chat; cwd becomes its code folder and,
                          when cwd lies in the folder of a CarlEgid project, the chat belongs to that project.
                          The sessionId IS the chat id (it appears in CarlEgid's history). Client MCP servers are not
                          attached: CarlEgid's own connectors and permission policies apply.
                          `carlegid acp --remote TARGET` (or params._meta.carlegid.remote): the chat works on that
                          folder of another computer over SSH instead (carlegid_cli/remote_folder.py)
    session/load          {sessionId, cwd, mcpServers} -> {modes}: an existing chat replayed into the editor, then
                          the "/" commands announced (carlegid_cli/acp_sessions.py, which also answers /compact);
                          after both session/new and session/load the engine is asked to pre-warm the chat's model
                          (POST /api/editor/prewarm: it decides, residency.prewarm_on_open is off by default)
    session/set_mode      {sessionId, modeId: agent | plan} -> {}  ("plan" = Plan first: read-only, the answer is a plan)
    session/prompt        {sessionId, prompt: [ContentBlock]} -> {stopReason: end_turn | cancelled | refusal}
    session/cancel        notification {sessionId}: stops the turn on the engine; the prompt ends with "cancelled"
  agent -> client
    session/update        notifications: agent_message_chunk, agent_thought_chunk, tool_call, tool_call_update, plan
    session/request_permission   CarlEgid's permission dialogs, answered in the editor. The options are the
                          engine's decisions (allow_once, allow_always, deny; a destructive action offers only
                          "Yes, do it" = confirm_destructive and "No"). An unknown option, a "cancelled" outcome,
                          an error or NO answer within PERMISSION_TIMEOUT_S is a DENY: nothing runs without an
                          explicit choice of the user.

Mapping of the engine events (POST /api/chat, Server-Sent Events: engine/core/stream_events.py):
    token -> agent_message_chunk; thinking -> agent_thought_chunk; tool_call -> tool_call (kind from the tool name,
    locations from its path arguments); tool_result -> tool_call_update (completed / failed + the output);
    update_todos tool calls -> plan; error -> an agent message (the turn ends with end_turn).

Threads: the main thread reads stdin and dispatches; every request runs in its own worker thread (a prompt lasts
minutes and must not block session/cancel or the responses to our permission requests); writes to stdout are
serialized by a lock.
"""

from __future__ import annotations

import itertools
import json
import re
import sys
import threading
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, TextIO

from carlegid_cli import __version__, acp_sessions, remote_folder
from carlegid_cli.client import EngineClient, EngineError

PROTOCOL_VERSION = 1
PERMISSION_TIMEOUT_S = 300.0          # below the engine's own 600 s: the editor's silence is a refusal, ours first
MAX_TOOL_OUTPUT_CHARS = 4000
MODES = ({"id": "agent", "name": "Agent", "description": "CarlEgid works on the request with its tools"},
         {"id": "plan", "name": "Plan first", "description": "Read-only exploration; the answer is a plan to approve"})

# JSON-RPC error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603

ALLOW_ONCE, ALLOW_ALWAYS, DENY, CONFIRM_DESTRUCTIVE = "allow_once", "allow_always", "deny", "confirm_destructive"
NORMAL_OPTIONS = ({"optionId": ALLOW_ONCE, "name": "Allow once", "kind": "allow_once"},
                  {"optionId": ALLOW_ALWAYS, "name": "Always allow in this chat", "kind": "allow_always"},
                  {"optionId": DENY, "name": "Deny", "kind": "reject_once"})
DESTRUCTIVE_OPTIONS = ({"optionId": CONFIRM_DESTRUCTIVE, "name": "Yes, do it", "kind": "allow_once"},
                       {"optionId": DENY, "name": "No", "kind": "reject_once"})

TOOL_KINDS = {
    "read": {"read_file", "inspect_file", "file_outline", "list_directory", "read_document", "view_image"},
    "edit": {"write_file", "edit_file", "multi_edit", "apply_patch", "edit_symbol", "rename_symbol", "refactor"},
    "delete": {"delete_file", "delete_path"},
    "move": {"move_file", "rename_file", "move_path"},
    "search": {"search_code", "find_files", "web_search", "find_related", "references", "search_documents", "recall"},
    "execute": {"run_shell", "shell_session", "run_python", "python_session", "run_tests"},
    "fetch": {"fetch_webpage", "view_webpage", "download_file"},
    "think": {"update_todos"},
}
PATH_KEYS = ("path", "file_path", "file", "folder", "target")


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


def tool_kind(name: str) -> str:
    for kind, names in TOOL_KINDS.items():
        if name in names:
            return kind
    if name.startswith("git_"):
        return "execute"
    return "other"


def tool_title(name: str, arguments: dict) -> str:
    """A short title for the editor (the same descriptions the terminal client prints)."""
    from carlegid_cli.turn import describe_tool_call

    return describe_tool_call(name, arguments)


def tool_locations(arguments: dict, cwd: str) -> list[dict]:
    locations = []
    for key in PATH_KEYS:
        value = arguments.get(key) if isinstance(arguments, dict) else None
        if isinstance(value, str) and value.strip():
            path = Path(value).expanduser()
            location: dict[str, Any] = {"path": str(path if path.is_absolute() else Path(cwd) / path)}
            line = arguments.get("line") or arguments.get("start_line")
            if isinstance(line, int) and line > 0:
                location["line"] = line
            locations.append(location)
            break
    return locations


def plan_entries(arguments: dict) -> list[dict]:
    """update_todos items -> ACP plan entries (cancelled items are left out: the plan shows what is still meant)."""
    statuses = {"pending": "pending", "in_progress": "in_progress", "done": "completed"}
    entries = []
    for item in (arguments or {}).get("items") or []:
        if not isinstance(item, dict) or item.get("status") not in statuses:
            continue
        entries.append({"content": str(item.get("text") or ""), "priority": "medium", "status": statuses[item["status"]]})
    return entries


def prompt_text(blocks: list) -> str:
    """The ACP prompt (content blocks) as one CarlEgid message: text as is, resources as fenced blocks, links as paths."""
    parts: list[str] = []
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            parts.append(str(block.get("text") or ""))
        elif kind == "resource_link":
            parts.append(f"@{_uri_path(str(block.get('uri') or ''))}")
        elif kind == "resource":
            resource = block.get("resource") or {}
            uri = _uri_path(str(resource.get("uri") or ""))
            if isinstance(resource.get("text"), str):
                text = resource["text"]
                fence = "`" * max(3, max((len(run) for run in _backtick_runs(text)), default=0) + 1)
                parts.append(f"{uri}:\n{fence}\n{text}\n{fence}")
            else:
                parts.append(f"@{uri}")
        # image / audio blocks: not announced in promptCapabilities, ignored if a client sends them anyway
    return "\n\n".join(part for part in parts if part.strip()).strip()


def _uri_path(uri: str) -> str:
    """The path of a file:// URI (percent-escapes decoded: spaces, accents; a Windows drive without its leading /)."""
    if not uri.startswith("file://"):
        return uri
    parsed = urllib.parse.urlparse(uri)
    path = urllib.parse.unquote(parsed.path)
    if parsed.netloc and parsed.netloc != "localhost":
        path = f"//{parsed.netloc}{path}"                          # a network share (UNC path)
    if re.match(r"^/[A-Za-z]:[/\\]", path):
        path = path[1:]                                            # file:///C:/x -> C:/x
    return path


def _backtick_runs(text: str) -> list[str]:
    return re.findall(r"`+", text)


# --------------------------------------------------------------------------- #
# Sessions
# --------------------------------------------------------------------------- #

@dataclass
class Session:
    session_id: str                       # = the CarlEgid chat id
    cwd: str
    mode: str = "agent"
    remote: str = ""                      # ssh://... when the chat works on a remote folder (no editor locations)
    cancelled: bool = False
    running: bool = False
    streamed: bool = False                # this prompt's answer arrived as tokens
    tool_calls: dict[str, dict] = field(default_factory=dict)    # call_id -> {"name", "arguments", "done"}
    permission_requests: set = field(default_factory=set)       # ids of our pending session/request_permission


class PendingRequest:
    """One of our requests to the client (session/request_permission), waiting for its response."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: Any = None
        self.error: Any = None


class AcpServer:
    log_prefix = "carlegid acp"

    def __init__(self, client_factory: Callable[[], EngineClient], write: Callable[[str], None] | None = None,
                 err: TextIO | None = None, permission_timeout: float = PERMISSION_TIMEOUT_S):
        self._client_factory = client_factory
        self._client: EngineClient | None = None
        self._write_raw = write or self._stdout_write
        self._err = err or sys.stderr
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._pending: dict[int, PendingRequest] = {}
        self.sessions: dict[str, Session] = {}
        self.permission_timeout = permission_timeout
        self.remote, self.accept_host_key = "", ""   # carlegid acp --remote / --accept-host-key
        self.initialized = False
        self._threads: list[threading.Thread] = []
        self._state_lock = threading.Lock()          # session.running: checked and set by one worker at a time

    # -- output ---------------------------------------------------------------

    @staticmethod
    def _stdout_write(line: str) -> None:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()

    def send(self, message: dict) -> None:
        line = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._write_raw(line)

    def log(self, text: str) -> None:
        try:
            self._err.write(f"{self.log_prefix}: {text}\n")
            self._err.flush()
        except (OSError, ValueError):
            pass

    def notify(self, method: str, params: dict) -> None:
        self.send({"method": method, "params": params})

    def update(self, session: Session, update: dict) -> None:
        self.notify("session/update", {"sessionId": session.session_id, "update": update})

    def request(self, method: str, params: dict, timeout: float, track: set | None = None) -> Any:
        """
        Sends a request to the client and waits for its result (RpcError on an error, TimeoutError on silence).
        track: a set that holds the request id while it is pending (session/cancel answers it as "cancelled").
        """
        request_id = next(self._ids)
        pending = PendingRequest()
        self._pending[request_id] = pending
        if track is not None:
            track.add(request_id)
        try:
            self.send({"id": request_id, "method": method, "params": params})
            if not pending.event.wait(timeout):
                raise TimeoutError(method)
        finally:
            self._pending.pop(request_id, None)
            if track is not None:
                track.discard(request_id)
        if pending.error is not None:
            error = pending.error if isinstance(pending.error, dict) else {}
            raise RpcError(int(error.get("code", INTERNAL_ERROR)), str(error.get("message", "error")))
        return pending.result

    @property
    def client(self) -> EngineClient:
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    # -- input ----------------------------------------------------------------

    def handle_line(self, line: str) -> None:
        """One line of stdin: a request, a notification or a response to one of our requests."""
        line = line.strip()
        if not line:
            return
        try:
            message = json.loads(line)
        except ValueError:
            self.send({"id": None, "error": {"code": PARSE_ERROR, "message": "Parse error"}})
            return
        if isinstance(message, list) and self.handle_batch(message):
            return                                               # a JSON-RPC batch the protocol accepts (MCP)
        if not isinstance(message, dict):
            self.send({"id": None, "error": {"code": INVALID_REQUEST, "message": "Invalid request"}})
            return
        self.handle_message(message)

    def handle_message(self, message: dict, reply: Callable[[dict], None] | None = None) -> threading.Thread | None:
        """One request, notification or response; a request runs in its worker thread (returned), answered by reply."""
        if "method" not in message:
            self._on_response(message)
            return None
        method, params, request_id = message.get("method"), message.get("params") or {}, message.get("id")
        if not isinstance(params, dict):
            if request_id is not None:
                (reply or self.send)({"id": request_id, "error": {"code": INVALID_PARAMS,
                                                                  "message": "params must be an object"}})
            return None
        if request_id is None:                                   # notification
            self.notification(method, params)
            return None
        thread = threading.Thread(target=self._serve_request, args=(request_id, method, params, reply), daemon=True)
        self._threads = [worker for worker in self._threads if worker.is_alive()]     # a long session: no build-up
        self._threads.append(thread)
        thread.start()
        return thread

    def handle_batch(self, messages: list) -> bool:
        """A JSON-RPC batch: ACP has none (False = answered as an invalid request); carlegid mcp-serve overrides it."""
        return False

    def notification(self, method: str, params: dict) -> None:
        if method == "session/cancel":
            self.cancel(str(params.get("sessionId") or ""))

    def suppressed(self, request_id: Any) -> bool:
        """True when no response may be sent for this request (an MCP request the client cancelled)."""
        return False

    def _on_response(self, message: dict) -> None:
        pending = self._pending.get(message.get("id"))  # type: ignore[arg-type]
        if pending is None:
            return
        pending.result, pending.error = message.get("result"), message.get("error")
        pending.event.set()

    def handlers(self) -> dict[str, Callable[[dict], Any]]:
        """The methods of the protocol (carlegid_cli/mcp_serve.py reuses this server with its own)."""
        return {"initialize": self.initialize, "authenticate": lambda p: {}, "session/new": self.new_session,
                "session/prompt": self.prompt, "session/set_mode": self.set_mode,
                "session/load": lambda params: acp_sessions.load_session(self, params)}

    def _serve_request(self, request_id: Any, method: str, params: dict,
                       reply: Callable[[dict], None] | None = None) -> None:
        handler, then = self.handlers().get(method), None
        try:
            if handler is None:
                raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")
            result = handler(params)
            if isinstance(result, acp_sessions.AfterReply):      # a notification that must follow the response
                result, then = result.result, result.then
            response: dict = {"id": request_id, "result": result}
        except RpcError as exc:
            error = {"code": exc.code, "message": exc.message}
            if exc.data is not None:
                error["data"] = exc.data
            response = {"id": request_id, "error": error}
        except EngineError as exc:
            response = {"id": request_id, "error": {"code": INTERNAL_ERROR, "message": exc.detail}}
        except Exception as exc:                                  # noqa: BLE001 - never kill the server
            self.log(f"{method} failed: {exc!r}")
            response = {"id": request_id, "error": {"code": INTERNAL_ERROR, "message": str(exc) or type(exc).__name__}}
        if not self.suppressed(request_id):
            (reply or self.send)(response)
            if then is not None and "result" in response:
                then()

    def serve(self, stdin: TextIO) -> int:
        for line in stdin:
            self.handle_line(line)
        for session in list(self.sessions.values()):           # the editor closed the pipe: stop what is running
            if session.running:
                self.cancel(session.session_id)
        return 0

    def join(self, timeout: float = 5.0) -> None:
        """Waits for the worker threads (tests)."""
        for thread in list(self._threads):
            thread.join(timeout)

    # -- methods --------------------------------------------------------------

    def initialize(self, params: dict) -> dict:
        self.initialized = True
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "agentCapabilities": {
                "loadSession": True,
                "promptCapabilities": {"image": False, "audio": False, "embeddedContext": True},
                "mcpCapabilities": {"http": False, "sse": False},
            },
            "authMethods": [],
            "agentInfo": {"name": "carlegid", "title": "CarlEgid", "version": __version__},
        }

    def _session(self, params: dict) -> Session:
        session = self.sessions.get(str(params.get("sessionId") or ""))
        if session is None:
            raise RpcError(INVALID_PARAMS, f"Unknown session: {params.get('sessionId')}")
        return session

    def _project_for(self, cwd: Path) -> str | None:
        """The CarlEgid project whose code folder contains cwd (the deepest one)."""
        best: tuple[int, str] | None = None
        try:
            projects = self.client.list_projects()
        except EngineError:
            return None
        for project in projects:
            folder = project.get("folder")
            if not folder:
                continue
            try:
                Path(cwd).relative_to(Path(folder))
            except ValueError:
                continue
            depth = len(Path(folder).parts)
            if best is None or depth > best[0]:
                best = (depth, str(project.get("id")))
        return best[1] if best else None

    def new_session(self, params: dict) -> dict:
        cwd = str(params.get("cwd") or "")
        if not cwd or not Path(cwd).is_absolute():
            raise RpcError(INVALID_PARAMS, "cwd must be an absolute path")
        if params.get("mcpServers"):
            self.log("the client's MCP servers are not attached: CarlEgid uses its own connectors")
        folder, remote = Path(cwd), remote_folder.acp_target(self, params)
        conversation = self.client.create_conversation(project_id=None if remote else self._project_for(folder))
        session = Session(str(conversation["id"]), cwd)
        if remote:
            session.remote = remote_folder.acp_bind(self, session.session_id, remote)
        elif folder.is_dir():
            self.client.set_code_folder(session.session_id, str(folder.resolve()))
        self.sessions[session.session_id] = session
        return acp_sessions.AfterReply({"sessionId": session.session_id, "modes": {
            "currentModeId": session.mode, "availableModes": [dict(mode) for mode in MODES]}},
            lambda: acp_sessions.opened(self, session.session_id))

    def set_mode(self, params: dict) -> dict:
        session = self._session(params)
        mode = str(params.get("modeId") or "")
        if mode not in {m["id"] for m in MODES}:
            raise RpcError(INVALID_PARAMS, f"Unknown mode: {mode}")
        session.mode = mode
        return {}

    def cancel(self, session_id: str) -> None:
        session = self.sessions.get(session_id)
        if session is None or not session.running:
            return
        session.cancelled = True
        for request_id in list(session.permission_requests):      # a permission dialog still open: it is a refusal
            pending = self._pending.get(request_id)
            if pending is not None:
                pending.result = {"outcome": {"outcome": "cancelled"}}
                pending.event.set()
        try:
            self.client.stop(session.session_id)      # the engine also refuses its pending permission requests
        except EngineError as exc:
            self.log(f"could not stop the turn: {exc.detail}")

    def prompt(self, params: dict) -> dict:
        session = self._session(params)
        message = prompt_text(params.get("prompt") or [])
        if not message:
            raise RpcError(INVALID_PARAMS, "Empty prompt")
        with self._state_lock:                      # two prompts of one session sent together: only one runs
            if session.running:
                raise RpcError(INVALID_REQUEST, "A prompt is already running in this session")
            session.running, session.cancelled, session.streamed = True, False, False
        body: dict[str, Any] = {"conversation_id": session.session_id, "message": message, "model": None,
                                "effort": "normal", "computer_access": True,
                                "self_note": False}          # an editor: the person's inner life off (2026-11-06)
        if session.mode == "plan":
            body["plan_mode"] = True
        try:
            if acp_sessions.builtin(self, session, message):        # "/compact": answered without a turn
                return {"stopReason": "end_turn"}
            for event in self.client.stream_chat(body):
                self._on_event(session, event)
                if session.cancelled and event.get("type") == "done":
                    break
        except EngineError:
            if not session.cancelled:
                raise
            # the stream was cut while the cancelled turn stopped: the prompt simply ends as "cancelled"
        finally:
            session.running = False
        return {"stopReason": "cancelled" if session.cancelled else "end_turn"}

    # -- engine events -> ACP -------------------------------------------------

    def _on_event(self, session: Session, event: dict) -> None:
        kind = event.get("type")
        if kind == "token" and event.get("text"):
            self.update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": event["text"]}})
        elif kind == "thinking" and event.get("text"):
            self.update(session, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": event["text"]}})
        elif kind == "tool_call":
            self._tool_call(session, event)
        elif kind == "tool_result":
            self._tool_result(session, event)
        elif kind == "permission_request":
            self._permission(session, event)
        elif kind == "error":
            text = str(event.get("text") or "error")
            self.update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"\n\nError: {text}\n"}})
        elif kind == "message_end":
            message = event.get("message") or {}
            if message.get("content") and not session.streamed:
                # An answer delivered only at the end (e.g. a question of the agent): send it anyway
                self.update(session, {"sessionUpdate": "agent_message_chunk",
                                      "content": {"type": "text", "text": str(message["content"])}})
        if kind == "token" and event.get("text"):
            session.streamed = True

    def _tool_call(self, session: Session, event: dict) -> None:
        call_id = str(event.get("call_id") or f"call-{next(self._ids)}")
        name = str(event.get("name") or "")
        arguments = event.get("arguments") if isinstance(event.get("arguments"), dict) else {}
        session.tool_calls[call_id] = {"name": name, "arguments": arguments, "done": False}
        self.update(session, {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": tool_title(name, arguments),
                              "kind": tool_kind(name), "status": "in_progress",
                              "locations": [] if session.remote else tool_locations(arguments, session.cwd),
                              "rawInput": arguments})   # a remote path is not a file of the editor
        if name == "update_todos":
            entries = plan_entries(arguments)
            if entries:
                self.update(session, {"sessionUpdate": "plan", "entries": entries})

    def _tool_result(self, session: Session, event: dict) -> None:
        call_id = str(event.get("call_id") or "")
        if call_id in session.tool_calls:
            session.tool_calls[call_id]["done"] = True
        output = str(event.get("output") or "")
        if len(output) > MAX_TOOL_OUTPUT_CHARS:
            output = output[:MAX_TOOL_OUTPUT_CHARS] + f"\n… ({len(output) - MAX_TOOL_OUTPUT_CHARS} more characters)"
        update: dict[str, Any] = {"sessionUpdate": "tool_call_update", "toolCallId": call_id,
                                  "status": "completed" if event.get("ok", True) else "failed"}
        if output:
            update["content"] = [{"type": "content", "content": {"type": "text", "text": output}}]
        self.update(session, update)

    def _call_for_permission(self, session: Session, tool: str, arguments: dict) -> str | None:
        """The running tool call a permission request belongs to (same tool, same arguments when possible)."""
        open_calls = [(cid, call) for cid, call in session.tool_calls.items() if not call["done"] and call["name"] == tool]
        exact = [cid for cid, call in open_calls if call["arguments"] == arguments]
        if exact:
            return exact[-1]
        return open_calls[-1][0] if open_calls else None

    def _permission(self, session: Session, event: dict) -> None:
        request_id = str(event.get("request_id") or "")
        tool = str(event.get("tool") or "")
        arguments = event.get("arguments") if isinstance(event.get("arguments"), dict) else {}
        destructive = event.get("destructive")
        options = DESTRUCTIVE_OPTIONS if destructive else NORMAL_OPTIONS
        title = str(event.get("summary") or tool)
        if event.get("warning"):
            title = f"{title} — {event['warning']}"
        call_id = self._call_for_permission(session, tool, arguments) or f"permission-{request_id}"
        tool_call: dict[str, Any] = {"toolCallId": call_id, "title": title, "kind": tool_kind(tool), "status": "pending",
                                     "rawInput": arguments}
        if destructive:
            lines = []
            for item in (destructive.get("items") or [])[:6]:
                lines.append(f"! {item.get('title') or ''}")
                lines += [f"    {line}" for line in (item.get("lines") or [])[:12]]
            if lines:
                tool_call["content"] = [{"type": "content", "content": {"type": "text", "text": "\n".join(lines)}}]
        decision = DENY
        if not session.cancelled:
            try:
                result = self.request("session/request_permission",
                                      {"sessionId": session.session_id, "toolCall": tool_call,
                                       "options": [dict(option) for option in options]},
                                      timeout=self.permission_timeout, track=session.permission_requests)
                outcome = (result or {}).get("outcome") if isinstance(result, dict) else None
                if isinstance(outcome, dict) and outcome.get("outcome") == "selected":
                    chosen = str(outcome.get("optionId") or "")
                    if chosen in {option["optionId"] for option in options}:
                        decision = chosen
            except TimeoutError:
                self.log(f"no answer to the permission request for {tool}: denied")
            except RpcError as exc:
                self.log(f"permission request failed ({exc.message}): denied")
        try:
            self.client.resolve_permission(request_id, decision)
        except EngineError as exc:
            self.log(f"could not send the decision: {exc.detail}")


def run_acp(engine_url: str, token: str | None, stdin: TextIO | None = None, remote: str = "",
            accept: str = "") -> int:
    """Entry point of `carlegid acp`: serves the editor on stdin/stdout until it closes the pipe."""
    server = AcpServer(lambda: EngineClient(engine_url, token=token))
    server.remote, server.accept_host_key = remote, accept
    try:
        return server.serve(stdin or sys.stdin)
    except KeyboardInterrupt:
        return 0
