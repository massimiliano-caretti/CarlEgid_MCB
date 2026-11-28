"""
What a connected MCP server may ask CarlEgid back (the client features of the MCP standard, 2026-11-28; block C of the
MCP plan): roots, logging, sampling and elicitation. engine/integrations/mcp_bridge.py opens every session with
session_callbacks(connection); the SDK declares a capability only for the callbacks it is given.

  - roots: the folders a connector's `roots: [paths]` lists, as file:// URIs (no `roots` = the capability is not
    declared, the server sees none);
  - logging: notifications/message of the server go to the engine's log under its name, and its last LOG_LINES
    lines stay on the connection (connection.server_log, shown by McpBridge.describe());
  - sampling (sampling/createMessage): the server asks CarlEgid's model for a completion. Only during a call of one
    of its own tools (the call's chat and model answer it); "ask" = the user approves the request in the permission
    dialog every time (nothing pre-approves it), "auto" = answered without asking, "off" = not declared. The answer
    has at most SAMPLING_MAX_TOKENS tokens; a request with tools is refused (no tool use inside sampling);
  - elicitation (elicitation/create): the server asks the user for input, as a form (a flat JSON schema: the
    permission dialog shows it as a form, the answer is checked against the schema) or as an address to open (the
    dialog shows the address; allowing it = the user agrees to open it there). Only during a call of its tools;
    "ask" (the default) = asked, "off" = not declared. Never answered by itself: there is no "auto".

Both protocol eras: the handshake era's server-to-client requests reach the callbacks directly; at 2026-07-28 the
server returns input_required instead, and call_tool() answers through the same callbacks and sends the call again.

The policy is the connector's own key (`sampling:` / `elicitation:`) or else integrations.mcp_bridge's.
A request outside any call of the server's tools is refused: nobody could see the dialog, and no chat pays for it.
"""

from __future__ import annotations

import json
import logging
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess, PermissionsSandbox

logger = logging.getLogger(__name__)

LOG_LINES = 20                  # last log lines of a server kept on its connection
LOG_TEXT_CHARS = 500
SAMPLING_MAX_TOKENS = 2048      # longest completion a server gets from sampling
SAMPLING_PREVIEW_CHARS = 1200   # of the request, shown in the dialog
POLICIES = ("off", "ask", "auto")
DEFAULT_POLICIES = {"sampling": "ask", "elicitation": "ask"}
USER_REJECTED = -1              # the error code of the standard for a request the user refused
LEVELS = {"debug": logging.DEBUG, "info": logging.INFO, "notice": logging.INFO, "warning": logging.WARNING,
          "error": logging.ERROR, "critical": logging.CRITICAL, "alert": logging.CRITICAL, "emergency": logging.CRITICAL}
FORM_TYPES = {"string", "number", "integer", "boolean"}


# --------------------------------------------------------------------------- #
# The calls running now (who answers a server's request)
# --------------------------------------------------------------------------- #

@contextmanager
def calling(connection: Any, context: Any, alive: dict | None = None):
    """
    Around one tool call of the connection: its requests back are answered in this call's chat. alive = the call's
    sign of life (mcp_remote_tool.until_quiet): while the user answers a dialog the call is never "silent".
    """
    calls = connection.__dict__.setdefault("_running_calls", [])
    entry = (context, alive if alive is not None else {})
    calls.append(entry)
    try:
        yield
    finally:
        calls.remove(entry)


def current_call(connection: Any) -> Any:
    """The ToolContext of the latest call of this connection still running (None = no call)."""
    calls = getattr(connection, "_running_calls", None) or []
    return calls[-1][0] if calls else None


@contextmanager
def answering(connection: Any):
    """While CarlEgid answers the server (a dialog, the model): the running call does not time out for silence."""
    calls = getattr(connection, "_running_calls", None) or []
    alive = calls[-1][1] if calls else {}
    alive["at"] = float("inf")
    try:
        yield
    finally:
        alive["at"] = time.monotonic()


def policy(connection: Any, key: str) -> str:
    """off | ask | auto ("auto" never applies to elicitation: the user always answers)."""
    value = str((getattr(connection, "config", None) or {}).get(key)
                or (getattr(connection, "options", None) or {}).get(key) or DEFAULT_POLICIES[key]).lower()
    if value not in POLICIES or (key == "elicitation" and value == "auto"):
        value = "ask" if value == "auto" else "off"
    return value


def session_callbacks(connection: Any) -> dict:
    """The ClientSession keyword arguments for this connection's features."""
    callbacks: dict[str, Any] = {"logging_callback": _logger_for(connection)}
    if roots_of(connection):
        async def list_roots(context):
            import mcp.types as types
            return types.ListRootsResult(roots=[types.Root(uri=uri, name=name) for uri, name in roots_of(connection)])
        callbacks["list_roots_callback"] = list_roots
    if policy(connection, "sampling") != "off":
        async def sampling(context, params):
            return await sample(connection, params)
        callbacks["sampling_callback"] = sampling
    if policy(connection, "elicitation") != "off":
        async def elicitation(context, params):
            return await elicit(connection, params)
        callbacks["elicitation_callback"] = elicitation
    return callbacks


def _refusal(message: str, code: int = USER_REJECTED):
    import mcp.types as types
    return types.ErrorData(code=code, message=message)


async def call_tool(session: Any, name: str, arguments: dict, **extra) -> Any:
    """
    tools/call that also answers the server's questions of the stateless revision (2026-07-28, SEP-2322): there a
    server asks for sampling, elicitation or roots by returning input_required; its requests go through the same
    callbacks as the handshake era's server-to-client requests, and the call is sent again with the answers (the
    SDK's own driver, at most its 10 rounds). A refused request ends the call with the server's error.
    """
    if not _takes_input_required(session):              # an older SDK (or a stand-in): the plain call
        return await session.call_tool(name, arguments, **extra)
    import mcp.types as types
    first = await session.call_tool(name, arguments, allow_input_required=True, **extra)
    if not isinstance(first, types.InputRequiredResult):
        return first
    from mcp.client._input_required import run_input_required_driver
    from mcp.client.session import ClientRequestContext

    async def dispatch(key: str, request: Any) -> Any:
        meta = request.params.meta if getattr(request, "params", None) else None
        return await session.dispatch_input_request(ClientRequestContext(session=session, request_id=key, meta=meta),
                                                    request)

    async def retry(responses: Any, state: str | None) -> Any:
        return await session.call_tool(name, arguments, input_responses=responses, request_state=state,
                                       allow_input_required=True, **extra)
    return await run_input_required_driver(first, dispatch=dispatch, retry=retry)


def _takes_input_required(session: Any) -> bool:
    import inspect
    try:
        return "allow_input_required" in inspect.signature(session.call_tool).parameters
    except (TypeError, ValueError):
        return False


# --------------------------------------------------------------------------- #
# Roots and logging
# --------------------------------------------------------------------------- #

def roots_of(connection: Any) -> list[tuple[str, str]]:
    """(file URI, name) of the folders the connector lists in `roots` (missing folders left out)."""
    found = []
    for item in (getattr(connection, "config", None) or {}).get("roots") or []:
        path = Path(str(item)).expanduser()
        if path.is_dir():
            path = path.resolve()
            found.append((path.as_uri(), path.name or str(path)))
    return found


def _logger_for(connection: Any):
    lines = connection.__dict__.setdefault("server_log", deque(maxlen=LOG_LINES))

    async def log(params) -> None:
        level = str(getattr(params, "level", "info"))
        data = getattr(params, "data", None)
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, default=str)
        text = text[:LOG_TEXT_CHARS]
        source = getattr(params, "logger", None) or ""
        lines.append({"at": time.time(), "level": level, "logger": source, "text": text})
        logger.log(LEVELS.get(level, logging.INFO), "MCP server %s%s: %s", connection.name,
                   f" ({source})" if source else "", text)
    return log


# --------------------------------------------------------------------------- #
# Sampling
# --------------------------------------------------------------------------- #

def _sampling_messages(params) -> list[dict]:
    """The request as the model's messages (text and images; audio is described, never sent)."""
    messages = [{"role": "system", "content": params.system_prompt}] if getattr(params, "system_prompt", None) else []
    for message in params.messages:
        blocks = message.content if isinstance(message.content, list) else [message.content]
        texts, images = [], []
        for block in blocks:
            kind = getattr(block, "type", "")
            if kind == "text":
                texts.append(block.text)
            elif kind == "image":
                images.append(block.data)
            elif kind == "audio":
                texts.append("[audio not supported]")
        entry = {"role": "assistant" if message.role == "assistant" else "user", "content": "\n".join(texts)}
        if images:
            entry["images"] = images
        messages.append(entry)
    return messages


def _preview(messages: list[dict]) -> str:
    text = "\n\n".join(f"{m['role']}: {m['content']}" + (f" [+{len(m['images'])} image(s)]" if m.get("images") else "")
                       for m in messages)
    return text if len(text) <= SAMPLING_PREVIEW_CHARS else text[:SAMPLING_PREVIEW_CHARS] + " …"


async def sample(connection: Any, params) -> Any:
    """sampling/createMessage answered by the chat model of the running call."""
    if current_call(connection) is None:
        return _refusal("CarlEgid answers sampling only during a call of this server's tools")
    with answering(connection):
        return await _sample(connection, current_call(connection), params)


async def _sample(connection: Any, context: Any, params) -> Any:
    import mcp.types as types
    if getattr(params, "tools", None):
        return _refusal("CarlEgid does not offer tools inside sampling", code=-32602)
    messages = _sampling_messages(params)
    limit = max(1, min(int(getattr(params, "max_tokens", 0) or SAMPLING_MAX_TOKENS), SAMPLING_MAX_TOKENS))
    if policy(connection, "sampling") == "ask":
        summary = msg("The MCP server {server} asks the model for an answer (at most {tokens} tokens) to:\n\n{request}",
                      server=connection.name, tokens=limit, request=_preview(messages))
        guard: PermissionsSandbox = context.services
        allowed = await guard.permissions.request(
            context.conversation_id, f"mcp__{connection.name}__sampling", {"max_tokens": limit}, summary,
            context.emit, always_ask=True)
        if not allowed:
            return _refusal("The user declined the sampling request")
    options: dict[str, Any] = {"num_predict": limit}
    if getattr(params, "temperature", None) is not None:
        options["temperature"] = params.temperature
    if getattr(params, "stop_sequences", None):
        options["stop"] = list(params.stop_sequences)
    try:
        models: ModelAccess = context.services
        reply = await models.ollama.chat(context.model_name, messages, None, False, options)
    except Exception as exc:  # noqa: BLE001 - the model server down: the server gets an error, the call goes on
        logger.warning("MCP sampling for %s failed: %s", connection.name, exc)
        return _refusal(f"The model could not answer: {type(exc).__name__}", code=-32603)
    text = (reply or {}).get("content") or ""
    stop = "maxTokens" if (reply or {}).get("done_reason") == "length" else "endTurn"
    return types.CreateMessageResult(role="assistant", content=types.TextContent(type="text", text=text),
                                     model=context.model_name, stop_reason=stop)


# --------------------------------------------------------------------------- #
# Elicitation
# --------------------------------------------------------------------------- #

def form_fields(schema: dict) -> list[dict]:
    """The fields of a flat form schema the dialog can show ([] = not a form the standard allows)."""
    fields = []
    required = set(schema.get("required") or [])
    for name, spec in (schema.get("properties") or {}).items():
        if not isinstance(spec, dict):
            return []
        kind = spec.get("type")
        choices = spec.get("enum") or [one.get("const") for one in spec.get("oneOf") or [] if isinstance(one, dict)]
        if kind not in FORM_TYPES and not (kind == "array" and isinstance(spec.get("items"), dict)):
            return []
        fields.append({"name": name, "type": kind, "title": spec.get("title") or name,
                       "description": spec.get("description") or "", "required": name in required,
                       "default": spec.get("default"), "enum": [c for c in choices if c is not None],
                       "format": spec.get("format") or "",
                       "items": (spec.get("items") or {}).get("enum") or [
                           one.get("const") for one in (spec.get("items") or {}).get("anyOf") or [] if isinstance(one, dict)]})
    return fields


def checked_content(fields: list[dict], content: Any) -> dict | None:
    """The user's answer converted to the schema's types; None when a required field is missing or a value is wrong."""
    if not isinstance(content, dict):
        return None
    answer = {}
    for spec in fields:
        value = content.get(spec["name"])
        if value is None or value == "":
            if spec["required"]:
                return None
            continue
        try:
            if spec["type"] == "boolean":
                value = value if isinstance(value, bool) else str(value).lower() in {"true", "1", "yes", "on"}
            elif spec["type"] == "integer":
                value = int(value)
            elif spec["type"] == "number":
                value = float(value)
            elif spec["type"] == "array":
                value = [str(one) for one in (value if isinstance(value, list) else [value])]
                if spec["items"] and any(one not in spec["items"] for one in value):
                    return None
            else:
                value = str(value)
        except (TypeError, ValueError):
            return None
        if spec["enum"] and spec["type"] != "array" and value not in spec["enum"]:
            return None
        answer[spec["name"]] = value
    return answer


async def elicit(connection: Any, params) -> Any:
    """elicitation/create: the user answers in the permission dialog of the running call's chat."""
    if current_call(connection) is None:
        return _refusal("CarlEgid asks the user only during a call of this server's tools")
    with answering(connection):
        return await _elicit(connection, current_call(connection), params)


async def _elicit(connection: Any, context: Any, params) -> Any:
    import mcp.types as types
    tool = f"mcp__{connection.name}__elicitation"
    guard: PermissionsSandbox = context.services
    message = getattr(params, "message", "") or ""
    report: dict = {}
    if getattr(params, "mode", "form") == "url":
        url = str(getattr(params, "url", "") or "")
        if not url.startswith(("https://", "http://")):
            return _refusal("Only http(s) addresses are opened", code=-32602)
        summary = msg("The MCP server {server} asks you to open this address:\n{url}\n\n{message}",
                      server=connection.name, url=url, message=message)
        allowed = await guard.permissions.request(
            context.conversation_id, tool, {"url": url}, summary, context.emit, always_ask=True,
            extra={"elicitation": {"mode": "url", "url": url, "message": message, "server": connection.name}},
            report=report)
        return types.ElicitResult(action="accept" if allowed else "decline" if report.get("answered") else "cancel")
    fields = form_fields(getattr(params, "requested_schema", None) or {})
    if not fields:
        return _refusal("The requested form is not a flat schema of strings, numbers, booleans and choices", code=-32602)
    summary = msg("The MCP server {server} asks you: {message}", server=connection.name, message=message)
    allowed = await guard.permissions.request(
        context.conversation_id, tool, {"fields": [spec["name"] for spec in fields]}, summary, context.emit,
        always_ask=True, extra={"elicitation": {"mode": "form", "message": message, "fields": fields,
                                                "server": connection.name}}, report=report)
    if not allowed:
        return types.ElicitResult(action="decline" if report.get("answered") else "cancel")
    content = checked_content(fields, report.get("content"))
    if content is None:
        return types.ElicitResult(action="decline")
    return types.ElicitResult(action="accept", content=content)


__all__ = ["DEFAULT_POLICIES", "LOG_LINES", "SAMPLING_MAX_TOKENS", "answering", "call_tool", "calling", "checked_content", "current_call",
           "elicit", "form_fields", "policy", "roots_of", "sample", "session_callbacks"]
