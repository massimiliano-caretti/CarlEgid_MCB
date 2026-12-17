"""
Shared pieces of the client-compatible APIs under /v1 (OpenAI chat completions, OpenAI Responses,
Anthropic Messages): authentication, the "carlegid" agent turn seen as plain text, the import of the
client's history into a CarlEgid chat, and the call of a local model with the client's tools.

Every compatible route follows the same security rules (integrations.openai_api in settings.yaml):
  - without an api_key only requests from this computer are accepted;
  - with an api_key it must be sent as "Authorization: Bearer <key>" (or "x-api-key: <key>" where the
    client protocol uses it, e.g. Anthropic clients);
  - the actions of the agent that would need permission are denied (no window to approve them)
    unless auto_approve: true.
Per-user API keys ("gk_...", engine/security/auth/api_keys.py) are accepted too, from this computer and from the local
network: the turn then runs as the key's user (a network user's key gets that user's restricted turns) within the
key's scope (chat only, no tools, read-only, one project, one collection). The api_key of settings.yaml keeps
acting as the owner at this computer, exactly as before.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import secrets
from typing import TYPE_CHECKING, AsyncIterator

from fastapi import HTTPException, Request

from engine.security.auth.access_policy import is_local_request, proof_missing
from engine.security.auth.api_keys import (
    SCOPE_CHAT,
    SCOPE_COLLECTION,
    SCOPE_NO_TOOLS,
    SCOPE_PROJECT,
    SCOPE_READ_ONLY,
    SCOPE_TRIGGER,
    ApiCaller,
    looks_like_key,
)
from engine.core.i18n import msg
from engine.core.ids import is_valid_id, new_id
from engine.core.service_views import ChatMemory, ConversationStorage, ModelAccess, PermissionsSandbox, SettingsView
from engine.llm.context import request_kind

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest

AGENT_MODEL_ID = "carlegid"
CONVERSATION_HEADER = "x-carlegid-conversation"
EFFORT_HEADER = "x-carlegid-effort"
TOOL_NOTE_PREFIX = "\n> 🔧 "
EFFORTS = ("auto", "fast", "normal", "deep", "heavy")
DEFAULT_MAX_TOKENS = 4096


# ---------------------------------------------------------------------------
# Authentication and settings
# ---------------------------------------------------------------------------

def integration_settings(services: SettingsView) -> dict:
    return services.settings.integrations.get("openai_api", {}) or {}


def check_browser_request(request: Request, allow_form: bool = False) -> None:
    """
    The /v1 APIs are for programs, not web pages. A page can send a "simple" cross-site POST (text/plain, form)
    without a CORS preflight, and without an api_key every local request is trusted: such requests are refused.
    allow_form (an upload route: /v1/audio/transcriptions, /v1/images/edits): multipart/form-data too, only without
    an Origin header (a browser sends one with every POST, programs do not).
    """
    if request.headers.get("sec-fetch-site") == "cross-site" or request.headers.get("origin") == "null":
        raise HTTPException(status_code=403, detail=msg("Requests from web pages are not accepted by this API"))
    if (getattr(request, "scope", None) or {}).get("type") == "websocket":    # a page's WebSocket always names its Origin, a program's never
        if request.headers.get("origin") is not None:
            raise HTTPException(status_code=403, detail=msg("Requests from web pages are not accepted by this API"))
        return
    # A DELETE has no body to type (DELETE /v1/videos/{id}); a page never sends one cross-site without a preflight
    if request.method not in ("GET", "HEAD", "OPTIONS", "DELETE"):
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if allow_form and content_type == "multipart/form-data":
            if request.headers.get("origin") is not None:
                raise HTTPException(status_code=403, detail=msg("Requests from web pages are not accepted by this API"))
            return
        if content_type != "application/json" and not content_type.endswith("+json"):
            raise HTTPException(status_code=415,
                                detail=msg("Send the request body as JSON (Content-Type: application/json)"))


def _same_secret(given: str, expected: str) -> bool:
    """Constant-time comparison of bytes (a str compare raises on non-ASCII header values)."""
    return secrets.compare_digest(given.encode("utf-8", "surrogateescape"), expected.encode("utf-8", "surrogateescape"))


def presented_key(request: Request, allow_x_api_key: bool = False) -> str:
    """The key the client sent: "Authorization: Bearer <key>" (or "x-api-key: <key>" where the protocol uses it)."""
    header = request.headers.get("authorization", "")
    if header[:7].lower() == "bearer ":
        return header[7:].strip()
    return request.headers.get("x-api-key", "").strip() if allow_x_api_key else ""


def api_caller(request: Request) -> ApiCaller | None:
    """The per-user key of the request (set by check_api_key); None = the settings key or a local client without one."""
    return getattr(request.state, "api_caller", None)


def check_api_key(request: Request, services: ConversationStorage, allow_x_api_key: bool = False,
                  allow_trigger: bool = False, allow_form: bool = False) -> ApiCaller | None:
    """
    Same rule for every /v1 route: local only without a key, otherwise the key is required. Never from web pages.
    Returns the caller of a per-user key (also stored in request.state.api_caller), None for the settings key and
    for local clients without a key (unchanged behaviour). A "trigger" key opens only the trigger route.
    """
    check_browser_request(request, allow_form)
    request.state.api_caller = None
    from engine.integrations.openai_api_key import effective_api_key

    expected = effective_api_key(services.settings)
    if expected and not allow_trigger and (_same_secret(request.headers.get("authorization", ""), f"Bearer {expected}")
                     or (allow_x_api_key and _same_secret(request.headers.get("x-api-key", ""), str(expected)))):
        return None
    given = presented_key(request, allow_x_api_key)
    store = getattr(services, "api_keys", None)
    if looks_like_key(given) and store is not None:
        caller = store.verify(given)
        if caller is None:                          # unknown, revoked, expired, or its user was deleted
            raise HTTPException(status_code=401, detail=msg("Invalid API key"))
        if (caller.scope == SCOPE_TRIGGER) != allow_trigger:
            raise HTTPException(status_code=403, detail=msg("This API key is not valid for this request"))
        request.state.api_caller = caller
        return caller
    if allow_trigger:                               # the trigger route accepts only its own scoped key
        raise HTTPException(status_code=401, detail=msg("Invalid API key"))
    if not expected and not is_local_request(request):
        if proof_missing(request):                  # SEC-16b: this computer, server.local_owner_proof asked, none given
            raise HTTPException(status_code=401, detail=msg(
                "This request comes from this computer but without the local owner proof: send the "
                "X-CarlEgid-Local-Proof header (or Authorization: Bearer) with the key of data/run/local_owner.key, "
                "or an account's API key"))
        raise HTTPException(status_code=401, detail=msg("To use the API from the network set integrations.openai_api.api_key"))
    if not expected:
        return None
    raise HTTPException(status_code=401, detail=msg("Invalid API key"))


async def json_object_body(request: Request) -> dict:
    """The JSON object of the request; 400 when the body is not valid JSON or not an object."""
    try:
        body = await request.json()
    except ValueError as exc:                       # also UnicodeDecodeError
        raise HTTPException(status_code=400, detail=msg("Malformed request body")) from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail=msg("Malformed request body"))
    return body


MALFORMED_ERRORS = (AttributeError, TypeError, ValueError, KeyError, IndexError)


def requested_effort(request: Request, fallback: str = "normal") -> str:
    """Effort of the agent turn: the x-carlegid-effort header wins over what the client protocol suggests."""
    from engine.agents.strategy.effort_names import normalize_effort

    header = normalize_effort(request.headers.get(EFFORT_HEADER))   # Claude's names (low ... max) too
    return header if header in EFFORTS else fallback


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

def message_text(message: dict) -> str:
    """Text of a message (content as a string or as a list of parts, OpenAI or Anthropic style)."""
    content = message.get("content")
    if isinstance(content, list):
        return "\n".join(part.get("text", "") for part in content
                         if isinstance(part, dict) and part.get("type") in {"text", "input_text", "output_text"})
    return content or ""


def session_key(messages: list[dict], salt: str = "") -> str:
    """
    Identifies a session of the client by its first user message (the following requests repeat it).
    salt: the per-user key's id, so two keys (two users) with the same first message never share a chat.
    """
    first_user = next((message_text(m) for m in messages if m.get("role") == "user"), "")
    return hashlib.sha256((salt + first_user).encode()).hexdigest()[:24]


def _import_history(store, conversation_id: str, messages: list[dict]) -> None:
    """History before the last message (the client's system message included as user context)."""
    for message in messages[:-1]:
        role = message.get("role")
        text = message_text(message)
        if not text:
            continue
        if role == "system":
            store.add_message(conversation_id, "user", f"[Instructions of the external client]\n{text}")
        elif role in {"user", "assistant"}:
            store.add_message(conversation_id, role, text)


def _new_chat_title(messages: list[dict]) -> str:
    return "VS Code: " + (message_text(next((m for m in messages if m.get("role") == "user"), {})) or "session")[:40]


def _prepare_key_conversation(services: ConversationStorage, messages: list[dict], explicit_id: str | None,
                              caller: ApiCaller) -> str:
    """
    The chat of a per-user key: the key's user owns it; a project key works only in chats of its project, a
    collection key only in chats searching its collection. Anything else (another user's chat, a chat outside the
    scope) is never reused: the session gets its own chat.
    """
    store = services.conversations
    user_id = caller.user_id

    def usable(conversation: dict | None) -> bool:
        if not conversation or not store.belongs_to(conversation, user_id):
            return False
        if caller.scope == SCOPE_PROJECT:
            return conversation.get("project_id") == caller.target
        if caller.scope == SCOPE_COLLECTION:
            return conversation.get("knowledge_collection") == caller.target
        return True

    derived = f"vscode{session_key(messages, salt=caller.key_id + chr(10))}"
    for candidate in (explicit_id if is_valid_id(explicit_id) else None, derived):
        if candidate and usable(_get(services, candidate)):
            return candidate
    conversation_id = derived if _get(services, derived) is None else new_id()
    store.create_conversation(title=_new_chat_title(messages), user_id=user_id, conversation_id=conversation_id,
                              project_id=caller.target if caller.scope == SCOPE_PROJECT else None)
    _import_history(store, conversation_id, messages)
    return conversation_id


def _get(services: ConversationStorage, conversation_id: str) -> dict | None:
    return services.conversations.get_conversation(conversation_id)


def prepare_conversation(services: ConversationStorage, messages: list[dict], explicit_id: str | None,
                         caller: ApiCaller | None = None) -> str:
    """
    Reuses the conversation of the session or creates one importing the history sent by the client.
    messages: [{"role": "system" | "user" | "assistant", "content": str | parts}], the last one is the new request.
    caller: the per-user key of the request (None = the settings key or a local client: the guest's chats, as before).
    """
    if caller is not None:
        return _prepare_key_conversation(services, messages, explicit_id, caller)
    store = services.conversations
    conversation_id = explicit_id if is_valid_id(explicit_id) else f"vscode{session_key(messages)}"
    existing = _get(services, conversation_id)
    if existing and existing.get("user_id") is not None:
        # The chats of registered users are not reachable from the external API (which works as a guest)
        conversation_id = f"vscode{session_key(messages)}"
        existing = _get(services, conversation_id)
    if existing:
        return conversation_id
    store.create_conversation(title=_new_chat_title(messages), conversation_id=conversation_id)
    _import_history(store, conversation_id, messages)
    return conversation_id


# Scopes bound to one project / collection: the key opens only the "carlegid" agent inside that object, never the raw
# local models (no_tools and read_only keep them: nothing of the user's data is involved there)
AGENT_ONLY_SCOPES = (SCOPE_PROJECT, SCOPE_COLLECTION)


def check_raw_model_access(request: Request) -> None:
    """403 when the request's per-user key is scoped to a project or a collection (agent only)."""
    caller = api_caller(request)
    if caller is not None and caller.scope in AGENT_ONLY_SCOPES:
        raise HTTPException(status_code=403,
                            detail=msg("This API key allows only the CarlEgid agent (model \"carlegid\"), not the local models"))


def raw_models_visible(request: Request) -> bool:
    """Whether /v1/models lists the local models for this request (not for an agent-only key)."""
    caller = api_caller(request)
    return caller is None or caller.scope not in AGENT_ONLY_SCOPES


def _scope_refused() -> HTTPException:
    return HTTPException(status_code=403, detail=msg("This API key is not valid for this request"))


def key_turn_options(services: ChatMemory, caller: ApiCaller) -> dict:
    """
    The options of an agent turn run with a per-user key: the key's user (restricted when it is a network user) and
    the limits of its scope. Raises 403 when the scope does not allow the agent or its object is no longer reachable.
    """
    integration = integration_settings(services)
    if caller.scope == SCOPE_CHAT:
        raise HTTPException(status_code=403, detail=msg("This API key allows only the local models, not the CarlEgid agent"))
    owner = caller.owner
    options: dict = {
        "user_id": caller.user_id, "user_display_name": (caller.user or {}).get("display_name"),
        "restricted": not owner,
        "computer_access": bool(integration.get("computer_access", True)) and owner,
        "full_access": bool(integration.get("auto_approve", False)) and owner,
    }
    if caller.scope == SCOPE_NO_TOOLS:
        options["fixed_tools"] = []
    elif caller.scope == SCOPE_READ_ONLY:
        options["read_only"] = True
    elif caller.scope == SCOPE_PROJECT:
        if not services.projects.can_use(services.projects.get(caller.target), caller.user_id):
            raise _scope_refused()                  # deleted, or the user is no longer a member
        options["project_id"] = caller.target
    elif caller.scope == SCOPE_COLLECTION:
        knowledge = getattr(services, "knowledge", None)
        if knowledge is None or not knowledge.get_collection(caller.target, caller.user_id):
            raise _scope_refused()
        # Only that collection: no tools (search_documents could name another one), no memories of the user
        options.update(fixed_tools=[], knowledge_collection=caller.target, documents_only=True, use_memory=False)
    return options


def agent_turn(services: ChatMemory, request: Request, messages: list[dict], effort: str = "normal") -> "ChatTurnRequest":
    """The turn of the "carlegid" agent for the last (user) message of a client conversation."""
    from engine.agents.chat.runner import ChatTurnRequest

    integration = integration_settings(services)
    caller = api_caller(request)
    if caller is not None:
        options = key_turn_options(services, caller)
    else:
        options = {"computer_access": bool(integration.get("computer_access", True)),
                   "full_access": bool(integration.get("auto_approve", False))}
    conversation_id = prepare_conversation(services, messages, request.headers.get(CONVERSATION_HEADER), caller)
    return ChatTurnRequest(
        conversation_id=conversation_id,
        message=message_text(messages[-1]),
        model=integration.get("agent_model") or "auto",
        effort=effort if effort in EFFORTS else "normal",
        remote=not is_local_request(request),    # a client on another host (personality.presence_awareness)
        **options,
    )


def validate_turn(runner: "ChatRunner", turn: "ChatTurnRequest") -> None:
    from engine.agents.chat.runner import ChatAccessError

    try:
        runner.validate(turn)
    except ChatAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message, headers=exc.headers) from exc


async def agent_text_events(services: PermissionsSandbox, runner: "ChatRunner", turn: "ChatTurnRequest",
                            observe=None) -> AsyncIterator[str]:
    """
    Engine events of an agent turn turned into text (answer + notes about the tools used).
    A turn can stream several assistant messages (steps, a restart after a failed call, a nudge): the tokens of each
    message are held until its message_end and only then sent, because a segment closed with an empty message_end
    (restart, nothing saved) must not reach the client and sent text cannot be taken back. Streaming clients thus get
    the text one message at a time; back-to-back messages are separated by a blank line. Tokens outside a
    message_start/message_end pair are sent at once; a message cut without its message_end is sent as it is.
    observe: called with each user_interjection event (a WebSocket stream acknowledges its steers with it).
    """
    pending: list[str] | None = None                # tokens of the open message (None = no message open)
    after_text = False                              # the last output was message text (a separator is needed)

    def message_text_out(text: str) -> str:
        nonlocal after_text
        separator = "\n\n" if after_text else ""
        after_text = True
        return separator + text

    async for sse in runner.stream_turn(turn, detach_on_disconnect=False):   # API client disconnected = turn stopped
        event = json.loads(sse[len("data: "):])
        kind = event["type"]
        if kind == "message_start":
            if pending:                             # previous message never closed: deliver what it had
                yield message_text_out("".join(pending))
            pending = []
            continue
        if kind == "message_end":
            message = event.get("message") or {}
            text = message["content"] if isinstance(message.get("content"), str) else "".join(pending or [])
            pending = None
            if text:                                # empty content: a restarted segment, nothing saved
                yield message_text_out(text)
            continue
        if kind == "token":
            if pending is not None:
                pending.append(event["text"])
            else:
                after_text = False
                yield event["text"]
            continue
        if kind == "user_interjection" and observe is not None:
            observe(event)
        if kind == "error" and pending:             # the turn failed inside a message: what it had, then the error
            yield message_text_out("".join(pending))
            pending = None
        if kind in ("tool_call", "attachment", "error"):
            after_text = False
        if kind == "tool_call":
            agent = f" (agent {event['agent']})" if event.get("agent") else ""
            yield f"{TOOL_NOTE_PREFIX}{event['name']}{agent}\n"
        elif kind == "permission_request":
            # No interface to approve from here: the request is denied (unless auto_approve)
            services.permissions.resolve(event["request_id"], "deny")
        elif kind == "attachment":
            # A network user's key never learns where the engine keeps the files on this computer: the name only
            shown = event['file'].get('name') if getattr(turn, 'restricted', False) else event['file'].get('path')
            yield f"\n> 📎 {shown or event['file'].get('name', '')}\n"
        elif kind == "error":
            yield f"\n[Error: {event['text']}]\n"
    if pending:                                     # the stream ended inside a message
        yield message_text_out("".join(pending))


# ---------------------------------------------------------------------------
# Local models called with the client's tools (Anthropic / Responses forwarding)
# ---------------------------------------------------------------------------

def resolve_forward_model(services: SettingsView, requested: str, available: set[str]) -> str | None:
    """
    Installed model for a requested name: the name itself, or the first matching entry of
    integrations.openai_api.model_aliases ({"claude-*": "qwen3-coder:30b"}), None when nothing matches.
    """
    if requested in available:
        return requested
    for pattern, target in (integration_settings(services).get("model_aliases") or {}).items():
        if fnmatch.fnmatch(requested, str(pattern)) and target in available:
            return target
    return None


def function_tool(name: str, description: str, input_schema: dict | None) -> dict:
    """A client's tool (OpenAI / Anthropic request) in the backend's function-calling format, via the canonical model."""
    from engine.tools.framework.definition import ToolDefinition, function_tool as wire_tool

    schema = dict(input_schema or {})
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    return wire_tool(ToolDefinition(name=name, description=description or "", input_schema=schema))


def tool_arguments(raw) -> dict:
    """Arguments of an Ollama tool call (a dict, or a JSON string from some templates)."""
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {"input": raw}
    return value if isinstance(value, dict) else {"input": value}


def estimate_request_tokens(messages: list[dict], tools: list[dict] | None) -> int:
    from engine.llm.context.context_builder import estimate_tokens

    return sum(estimate_tokens(m) for m in messages) + len(json.dumps(tools or [], ensure_ascii=False)) // 3


def model_context_maximum(model) -> int:
    """The model's largest context: the native maximum, or the YaRN-extended one when llama-server serves it (0 = unknown)."""
    from engine.llm.context.context_builder import extended_context

    return max(getattr(model, "context_length", None) or 0, extended_context(model.name))


def check_fits_model(services: ModelAccess, model, messages: list[dict], tools: list[dict] | None) -> None:
    """
    HTTP 400 (the client's error format: invalid request, "Prompt is too long...") when the client's messages + tools
    cannot fit the model's largest context with room for an answer (engine/llm/context/call_context.py). Nothing is trimmed:
    the client owns its history and decides what to drop. No check when the guard is off or the maximum is unknown.
    """
    from engine.llm.context import call_context
    from engine.llm.backends.ollama_client import ContextOverflowError

    if not getattr(services.ollama, "context_guard", False):
        return
    maximum = model_context_maximum(model) or None
    prompt = call_context.prompt_tokens(model.name, messages, tools)
    if call_context.overflows(prompt, maximum):
        raise HTTPException(status_code=400, detail=ContextOverflowError(model.name, prompt, maximum).text)


async def model_options(services: ModelAccess, model, messages: list[dict], tools: list[dict] | None,
                        max_tokens: int, sampling: dict) -> dict:
    """
    Ollama options for a forwarded request: the context comes from the memory planner (decided once per load),
    never smaller than prompt + tools + answer (otherwise Ollama would silently cut the beginning of the prompt).
    A request that cannot fit the model's largest context is refused with a 400 the client can show
    (check_fits_model), never forwarded to be cut at its start.
    """
    check_fits_model(services, model, messages, tools)
    maximum = model_context_maximum(model)
    if maximum:
        # A client's max_tokens far beyond the model (e.g. 1e9) must not ask for a context no machine can allocate:
        # the answer can never be longer than what the model's largest context leaves anyway
        max_tokens = max(1, min(int(max_tokens), maximum))
    needed = estimate_request_tokens(messages, tools) + max_tokens + 256
    if maximum:
        needed = min(needed, maximum)
    try:
        begin_turn = getattr(services.memory_planner, "begin_turn", None)
        if begin_turn is not None:              # each forwarded request is a safe point for a measured re-decision
            await begin_turn(model)
        options = await services.memory_planner.options_for(model, services.context_builder.context_window(model),
                                                            min_ctx=needed)
    except Exception:                       # planner unavailable: the context the request needs
        options = {"num_ctx": max(needed, services.settings.ollama.num_ctx)}
    options.update({k: v for k, v in sampling.items() if v is not None})
    options["num_predict"] = max_tokens
    return options


async def stream_local_model(services: ModelAccess, model_name: str, messages: list[dict], tools: list[dict] | None,
                             think: bool | None, options: dict) -> AsyncIterator[dict]:
    """
    Normalised fragments of a local model's answer:
      {"thinking": str} | {"text": str} | {"tool_call": {"name", "arguments"}} | {"done": {...counts...}}
    With the client's tools (a coding harness: Codex through /v1/responses, a /v1/messages client) the request is of
    kind CODE for llama-server's drafter choice (request_kind.tell_api_request); without, of no kind.
    """
    request_kind.tell_api_request(tools)
    async for chunk in services.ollama.chat_stream(model_name, messages, tools=tools or None, think=think, options=options):
        message = chunk.get("message") or {}
        if message.get("thinking"):
            yield {"thinking": message["thinking"]}
        if message.get("content"):
            yield {"text": message["content"]}
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            if function.get("name"):
                yield {"tool_call": {"name": function["name"], "arguments": tool_arguments(function.get("arguments"))}}
        if chunk.get("done"):
            yield {"done": {"input_tokens": chunk.get("prompt_eval_count") or 0, "output_tokens": chunk.get("eval_count") or 0,
                            "done_reason": chunk.get("done_reason") or "stop"}}


def sse_event(event: str, payload: dict) -> str:
    """Server-sent event with a name (Anthropic and Responses streaming format)."""
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
