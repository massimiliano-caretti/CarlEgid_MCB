"""
OpenAI Responses-compatible API (POST /v1/responses) for clients that speak the Responses protocol,
first of all Codex CLI with a custom provider (wire_api = "responses"; see docs/CLIENTS.md).

The route is STATELESS by default: the client sends the whole conversation every time (as Codex does with
store = false). previous_response_id and conversation are refused with 400: nothing is stored here.
With integrations.openai_api.stored_responses (off by default) "store": true keeps the response under an
opaque id, previous_response_id continues it, "background": true runs it as a task, and
GET /v1/responses/{id} and POST /v1/responses/{id}/cancel read and stop it (engine/api/compat/responses_state.py).
With integrations.openai_api.responses_websocket (off by default) the same responses also run multiplexed on a
WebSocket (engine/api/compat/responses_streams.py): respond() below is shared, only the delivery differs.

  model "carlegid"  runs the CarlEgid agent (its own tools; the conversation appears in the history)
  other models      a local Ollama model answers with the CLIENT's tools: function tools, and "custom"
                    (freeform) tools mapped to a function with a single "input" string
                    (+ with integrations.openai_api.python_sessions, off by default, a "code_interpreter" tool
                    run here in a sandboxed Python session of the caller: engine/api/compat/responses_python.py)

Input items: message (roles user / assistant / system / developer, content string or input_text /
output_text / input_image parts), function_call, function_call_output, custom_tool_call(_output),
reasoning (its summary becomes the reasoning of the following assistant message).
Streaming events: response.created, response.in_progress, response.output_item.added / .done,
response.content_part.added / .done, response.output_text.delta / .done,
response.reasoning_summary_text.delta / .done, response.function_call_arguments.delta / .done,
response.completed (or response.failed).

Security: the same rules as the other /v1 routes (engine/api/compat/common.py).
"""

from __future__ import annotations
from engine.api.disconnect import answer_unless_disconnected

import json
import logging
import time
from typing import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from engine.agents.chat.runner import ChatRunner
from engine.api.compat import responses_audio
from engine.api.compat.common import (
    AGENT_MODEL_ID,
    DEFAULT_MAX_TOKENS,
    MALFORMED_ERRORS,
    agent_text_events,
    agent_turn,
    check_api_key,
    check_raw_model_access,
    function_tool,
    model_options,
    requested_effort,
    resolve_forward_model,
    sse_event,
    stream_local_model,
    validate_turn,
)
from engine.api.dependencies import get_chat_runner, get_services
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.llm.catalogue.model_registry import runs_locally
from engine.llm.context.context_builder import CHARS_PER_TOKEN, estimate_text_tokens
from engine.core.service_views import CompatApi, CompatStored
from engine.api.compat import responses_compaction, responses_python, responses_state
from engine.api.compat.responses_store import StoreSettings, store_for, store_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["OpenAI Responses compatibility"])

CUSTOM_TOOL_INPUT = "input"
STATEFUL_FIELDS = ("previous_response_id", "conversation")


def error_response(status: int, message: str, param: str | None = None, code: str | None = None) -> JSONResponse:
    kind = "authentication_error" if status == 401 else "invalid_request_error"
    return JSONResponse({"error": {"message": str(message), "type": kind, "param": param, "code": code}}, status_code=status)


# ---------------------------------------------------------------------------
# Request conversion: Responses -> Ollama
# ---------------------------------------------------------------------------

def content_text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text", "") for part in content or []
                     if isinstance(part, dict) and part.get("type") in ("input_text", "output_text", "text", "summary_text"))


def content_images(content) -> list[str]:
    """Base64 images of input_image parts given as data: URLs (remote URLs are not downloaded)."""
    images = []
    for part in content if isinstance(content, list) else []:
        url = part.get("image_url") if isinstance(part, dict) and part.get("type") == "input_image" else None
        if isinstance(url, str) and url.startswith("data:") and "," in url:
            images.append(url.split(",", 1)[1])
    return images


def input_items(body: dict) -> list[dict]:
    raw = body.get("input")
    if isinstance(raw, str):
        return [{"type": "message", "role": "user", "content": raw}]
    return [item for item in raw or [] if isinstance(item, dict)]


def output_text(output) -> str:
    if isinstance(output, list):
        return content_text(output)
    return "" if output is None else output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)


def to_ollama_messages(body: dict) -> list[dict]:
    """instructions + input items -> Ollama chat messages."""
    messages: list[dict] = []
    if body.get("instructions"):
        messages.append({"role": "system", "content": str(body["instructions"])})
    call_names: dict[str, str] = {}
    pending_reasoning = ""

    def assistant_message(for_text: bool = False) -> dict:
        """
        The assistant message the next calls/text attach to: a new one after a user or tool message
        (and, for text, after a message that already made calls: text after calls is a new message).
        """
        nonlocal pending_reasoning
        if not messages or messages[-1]["role"] != "assistant" or (for_text and messages[-1].get("tool_calls")):
            messages.append({"role": "assistant", "content": ""})
        if pending_reasoning:
            messages[-1]["thinking"] = messages[-1].get("thinking", "") + pending_reasoning
            pending_reasoning = ""
        return messages[-1]

    for item in input_items(body):
        kind = item.get("type") or ("message" if item.get("role") else "")
        if kind == "message":
            role = item.get("role")
            text = content_text(item.get("content"))
            if role == "assistant":
                target = assistant_message(for_text=True)
                target["content"] += text
            elif role in ("system", "developer"):
                messages.append({"role": "system", "content": text})
            else:
                converted = {"role": "user", "content": text}
                images = content_images(item.get("content"))
                if images:
                    converted["images"] = images
                messages.append(converted)
        elif kind in ("function_call", "custom_tool_call"):
            name = item.get("name", "")
            call_names[item.get("call_id", "")] = name
            if kind == "function_call":
                try:
                    arguments = json.loads(item.get("arguments") or "{}")
                except ValueError:
                    arguments = {CUSTOM_TOOL_INPUT: item.get("arguments")}
            else:
                arguments = {CUSTOM_TOOL_INPUT: item.get("input", "")}
            target = assistant_message()
            target.setdefault("tool_calls", []).append({"function": {"name": name, "arguments": arguments}})
        elif kind in ("function_call_output", "custom_tool_call_output"):
            messages.append({"role": "tool", "content": output_text(item.get("output")),
                             "tool_name": call_names.get(item.get("call_id", ""), "")})
        elif kind == "reasoning":
            pending_reasoning += content_text(item.get("summary")) or content_text(item.get("content"))
    return messages


def to_ollama_tools(body: dict) -> tuple[list[dict] | None, set[str]]:
    """Function tools as they are; custom (freeform) tools as a function with one "input" string. Returns (tools, custom names)."""
    if body.get("tool_choice") == "none":
        return None, set()
    tools, custom = [], set()
    for tool in body.get("tools") or []:
        if not isinstance(tool, dict) or not tool.get("name"):
            continue                           # built-in tools of OpenAI (web_search, file_search...) do not exist here
        if tool.get("type") == "function":
            tools.append(function_tool(tool["name"], tool.get("description", ""), tool.get("parameters")))
        elif tool.get("type") == "custom":
            custom.add(tool["name"])
            tools.append(function_tool(tool["name"], tool.get("description", ""), {
                "type": "object", "required": [CUSTOM_TOOL_INPUT],
                "properties": {CUSTOM_TOOL_INPUT: {"type": "string", "description": "Raw input of the tool"}}}))
    return tools or None, custom


def thinking_flag(body: dict, model) -> bool | None:
    if not model.has_thinking:
        return None
    effort = ((body.get("reasoning") or {}).get("effort") or "medium").lower()
    return effort not in ("none", "minimal")


# ---------------------------------------------------------------------------
# Response objects
# ---------------------------------------------------------------------------

def response_object(response_id: str, model: str, created: int, status: str, output: list[dict], body: dict,
                    use: dict | None, extra: dict | None = None) -> dict:
    """extra: the fields of a stored response (store, previous_response_id, background); None = stateless."""
    answer = {
        "id": response_id, "object": "response", "created_at": created, "status": status, "model": model,
        "output": output, "parallel_tool_calls": bool(body.get("parallel_tool_calls", True)),
        "tool_choice": body.get("tool_choice", "auto"), "tools": body.get("tools") or [],
        "temperature": body.get("temperature"), "top_p": body.get("top_p"),
        "max_output_tokens": body.get("max_output_tokens"), "previous_response_id": None, "store": False,
        "instructions": body.get("instructions"), "error": None, "incomplete_details": None,
        "reasoning": body.get("reasoning") or {"effort": None, "summary": None}, "metadata": body.get("metadata") or {},
        "text": {"format": {"type": "text"}}, "usage": use,
    }
    return {**answer, **extra} if extra else answer


def usage(input_tokens: int, output_tokens: int, reasoning_tokens: int = 0) -> dict:
    return {"input_tokens": input_tokens, "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": output_tokens, "output_tokens_details": {"reasoning_tokens": reasoning_tokens},
            "total_tokens": input_tokens + output_tokens}


def message_item(item_id: str, text: str, status: str = "completed") -> dict:
    return {"type": "message", "id": item_id, "status": status, "role": "assistant",
            "content": [{"type": "output_text", "text": text, "annotations": []}] if status == "completed" else []}


def reasoning_item(item_id: str, text: str) -> dict:
    return {"type": "reasoning", "id": item_id, "summary": [{"type": "summary_text", "text": text}] if text else []}


def call_item(item_id: str, call_id: str, name: str, arguments: dict, custom: bool, status: str = "completed") -> dict:
    if custom:
        return {"type": "custom_tool_call", "id": item_id, "call_id": call_id, "name": name, "status": status,
                "input": str(arguments.get(CUSTOM_TOOL_INPUT, "")) if status == "completed" else ""}
    return {"type": "function_call", "id": item_id, "call_id": call_id, "name": name, "status": status,
            "arguments": json.dumps(arguments, ensure_ascii=False) if status == "completed" else ""}


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------

@router.post("/responses")
async def create_response(request: Request, services: CompatStored = Depends(get_services),
                          runner: ChatRunner = Depends(get_chat_runner)):
    try:
        check_api_key(request, services)
    except HTTPException as exc:
        return error_response(exc.status_code, exc.detail)
    try:
        body = await request.json()
    except ValueError:
        return error_response(400, "invalid JSON body")
    if not isinstance(body, dict):
        return error_response(400, "invalid request body")
    return await respond(request, services, runner, body)


async def respond(request: Request, services: CompatStored, runner: ChatRunner, body: dict, stream=None):
    """A parsed request body to its response. stream: a WebSocket stream (responses_streams.Stream) that delivers
    the events itself, None for the HTTP route."""
    if responses_compaction.compaction_on(services) and responses_compaction.has_item(body):
        try:
            items = input_items(body)
            if items[0].get("type") != responses_compaction.ITEM_TYPE:
                raise responses_compaction.CompactionError("compaction item: only at the head of input",
                                                           "compaction_position")
            body = {**body, "input": responses_compaction.expand(services, responses_state.request_caller(request)
                                                                 .account, body, items)}
        except responses_compaction.CompactionError as exc:
            return error_response(exc.status, exc.message, param=exc.param, code=exc.code)
    state = store_settings(services)
    if state.enabled:
        return await stateful_response(request, services, runner, body, state, stream)
    for name in STATEFUL_FIELDS:
        if body.get(name):
            return error_response(400, f"{name} is not supported: this server is stateless, send the full input "
                                       "every time (e.g. store = false)", param=name, code="unsupported_parameter")
    try:
        items = input_items(body)
    except MALFORMED_ERRORS:
        items = []
    if not items:
        return error_response(400, "input: at least one item is required", param="input")
    if stream is not None:
        stream.attach_stored(None, items)
    return await answer(request, services, runner, body, stream)


async def answer(request: Request, services: CompatApi, runner: ChatRunner, body: dict,
                 run: responses_state.StatefulRun | None = None):
    try:
        if body.get("model") == AGENT_MODEL_ID:
            made = run_agent(body, request, services, runner, run)
        else:
            check_raw_model_access(request)
            made = forward_to_model(body, services, run, request)
        return await made if run is not None and run.background else await answer_unless_disconnected(request, made)
    except HTTPException as exc:
        return error_response(exc.status_code, exc.detail, param="model" if exc.status_code == 404 else None)
    except MALFORMED_ERRORS as exc:                  # fields of the wrong type: the client's mistake, not a 500
        logger.warning("Malformed /v1/responses request: %s", exc, exc_info=True)
        return error_response(400, f"malformed request: {exc}")


async def stateful_response(request: Request, services: CompatStored, runner: ChatRunner, body: dict,
                            state: StoreSettings, stream=None):
    """The route with stored responses on: previous_response_id, store, background, Idempotency-Key."""
    try:
        new_items = input_items(body)
    except MALFORMED_ERRORS:
        new_items = []
    if not new_items:
        return error_response(400, "input: at least one item is required", param="input")
    try:
        body, run, duplicate = responses_state.prepare(request, services, services.turn_journal, body, state, new_items)
    except responses_state.StatefulError as exc:
        return error_response(exc.status, exc.message, param=exc.param, code=exc.code)
    if duplicate is not None:
        return JSONResponse(duplicate)
    if run is not None:
        run.conversation_in = input_items(body)
    if stream is not None:                           # the WebSocket stream delivers, the stored run records
        stream.attach_stored(run, input_items(body))
        run = stream
    return await answer(request, services, runner, body, run)


@router.post("/responses/compact")
async def compact_response(request: Request, services: CompatStored = Depends(get_services)):
    """A63-06: one opaque compaction item for the input (404 with integrations.openai_api.compaction off)."""
    try:
        check_api_key(request, services)
    except HTTPException as exc:
        return error_response(exc.status_code, exc.detail)
    if not responses_compaction.compaction_on(services):
        return error_response(404, "Not found: context compaction is off on this server.", code="not_found")
    try:
        body = await request.json()
        caller = responses_state.request_caller(request)
        if not isinstance(body, dict):
            raise ValueError("invalid request body")
        items = input_items(body)
        if body.get("previous_response_id") and store_settings(services).enabled:
            record = responses_state.visible(store_for(services), caller, str(body["previous_response_id"]))
            if record is None:
                return error_response(404, "Previous response not found.", param="previous_response_id",
                                      code="previous_response_not_found")
            items = list(record.get("conversation") or []) + items
        return JSONResponse(await responses_compaction.compact(services, caller.account, body, items))
    except responses_compaction.CompactionError as exc:
        return error_response(exc.status, exc.message, param=exc.param, code=exc.code)
    except MALFORMED_ERRORS as exc:
        return error_response(400, f"malformed request: {exc}")


@router.get("/responses/{response_id}")
async def get_response(response_id: str, request: Request, services: CompatStored = Depends(get_services)):
    """A stored response of the caller (404 for anything else, also with stored responses off)."""
    return stored_call(request, services, response_id, responses_state.retrieve)


@router.post("/responses/{response_id}/cancel")
async def cancel_response(response_id: str, request: Request, services: CompatStored = Depends(get_services)):
    """Stops a background response of the caller; idempotent (a cancelled response is returned as it is)."""
    return stored_call(request, services, response_id, responses_state.cancel)


def stored_call(request: Request, services: CompatStored, response_id: str, action):
    try:
        check_api_key(request, services)
    except HTTPException as exc:
        return error_response(exc.status_code, exc.detail)
    if not store_settings(services).enabled:
        return error_response(404, f"Response with id '{response_id}' not found.", code="not_found")
    try:
        return JSONResponse(action(request, services, services.turn_journal, response_id))
    except responses_state.StatefulError as exc:
        return error_response(exc.status, exc.message, param=exc.param, code=exc.code)


async def deliver(builder: "ResponseBuilder", fragments, body: dict, run: responses_state.StatefulRun | None):
    if run is not None:
        return await run.deliver(builder, fragments, bool(body.get("stream")))
    if body.get("stream"):
        return StreamingResponse(builder.stream(fragments), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
    async for _ in builder.stream(fragments):
        pass
    return builder.final()


async def forward_to_model(body: dict, services: CompatApi, run: responses_state.StatefulRun | None = None,
                           request: Request | None = None):
    requested = str(body.get("model") or "")
    available = {m.name for m in await services.models.list_models() if runs_locally(m)}
    model_name = resolve_forward_model(services, requested, available)
    model = await services.models.get(model_name) if model_name else None
    if model is None:
        raise HTTPException(status_code=404, detail=msg("Model not available: {model}. Import it or choose another one.",
                                                         model=requested))
    try:                                             # A63-10 code_interpreter (python_sessions off: None, as before)
        python = responses_python.prepare(request, services, body) if request is not None and model.has_tools else None
    except responses_python.PythonToolError as exc:
        return error_response(exc.status, exc.message, param=exc.param, code=exc.code)
    messages = to_ollama_messages(responses_python.replayed_body(body) if python else body)
    try:                                             # A63-11 input_audio parts (audio.native_input off: ignored)
        await responses_audio.attach(body, messages, services.settings.audio, model)
    except responses_audio.AudioInputError as exc:
        return error_response(400, str(exc), param="input", code="audio_input_unavailable")
    tools, custom = to_ollama_tools(body) if model.has_tools else (None, set())
    max_tokens = int(body.get("max_output_tokens") or DEFAULT_MAX_TOKENS)
    sampling = {"temperature": body.get("temperature"), "top_p": body.get("top_p")}
    options = await model_options(services, model, messages, python.with_tool(tools) if python else tools, max_tokens,
                                  sampling)
    fragments = (python.fragments(model.name, messages, tools, thinking_flag(body, model), options) if python else
                 stream_local_model(services, model.name, messages, tools, thinking_flag(body, model), options))
    builder = ResponseBuilder(run.response_id if run else f"resp_{new_id()}", requested, body, custom,
                              run.extra() if run else None)
    return await deliver(builder, fragments, body, run)


class ResponseBuilder:
    """Builds the output items from the model fragments, as streaming events and as the final response object."""

    def __init__(self, response_id: str, model: str, body: dict, custom_tools: set[str] | None = None,
                 extra: dict | None = None):
        self.response_id = response_id
        self.extra = extra
        self.model = model
        self.body = body
        self.custom = custom_tools or set()
        self.created = int(time.time())
        self.output: list[dict] = []
        self.usage = usage(0, 0)
        self.status = "in_progress"
        self._sequence = 0
        self._open: dict | None = None          # item being streamed: {"kind", "id", "index", "parts"} (joined at close)
        self.encode = sse_event                  # a WebSocket stream takes the event objects themselves

    def _event(self, kind: str, **payload) -> str:
        event = {"type": kind, "sequence_number": self._sequence, **payload}
        self._sequence += 1
        return self.encode(kind, event)

    def final(self) -> dict:
        return response_object(self.response_id, self.model, self.created, self.status, self.output, self.body, self.usage,
                               self.extra)

    def _start(self, kind: str) -> list[str]:
        item_id = f"{'rs' if kind == 'reasoning' else 'msg'}_{new_id()}"
        self._open = {"kind": kind, "id": item_id, "index": len(self.output), "parts": []}
        self.output.append({})                                       # placeholder, filled when the item is done
        item = reasoning_item(item_id, "") if kind == "reasoning" else message_item(item_id, "", "in_progress")
        events = [self._event("response.output_item.added", output_index=self._open["index"], item=item)]
        if kind == "reasoning":
            events.append(self._event("response.reasoning_summary_part.added", item_id=item_id, output_index=self._open["index"],
                                      summary_index=0, part={"type": "summary_text", "text": ""}))
        else:
            events.append(self._event("response.content_part.added", item_id=item_id, output_index=self._open["index"],
                                      content_index=0, part={"type": "output_text", "text": "", "annotations": []}))
        return events

    def _delta(self, text: str) -> str:
        current = self._open
        current["parts"].append(text)                                # joined once at close (I218 P1-4)
        if current["kind"] == "reasoning":
            return self._event("response.reasoning_summary_text.delta", item_id=current["id"], output_index=current["index"],
                               summary_index=0, delta=text)
        return self._event("response.output_text.delta", item_id=current["id"], output_index=current["index"],
                           content_index=0, delta=text)

    def _close(self) -> list[str]:
        current = self._open
        if not current:
            return []
        self._open = None
        index, item_id, text = current["index"], current["id"], "".join(current["parts"])
        if current["kind"] == "reasoning":
            item = reasoning_item(item_id, text)
            events = [self._event("response.reasoning_summary_text.done", item_id=item_id, output_index=index, summary_index=0, text=text),
                      self._event("response.reasoning_summary_part.done", item_id=item_id, output_index=index, summary_index=0,
                                  part={"type": "summary_text", "text": text})]
        else:
            item = message_item(item_id, text)
            part = item["content"][0]
            events = [self._event("response.output_text.done", item_id=item_id, output_index=index, content_index=0, text=text),
                      self._event("response.content_part.done", item_id=item_id, output_index=index, content_index=0, part=part)]
        self.output[index] = item
        events.append(self._event("response.output_item.done", output_index=index, item=item))
        return events

    def _tool_call(self, call: dict) -> list[str]:
        custom = call["name"] in self.custom
        item_id, call_id, index = f"fc_{new_id()}", f"call_{new_id()}", len(self.output)
        item = call_item(item_id, call_id, call["name"], call["arguments"], custom)
        self.output.append(item)
        events = [self._event("response.output_item.added", output_index=index,
                              item=call_item(item_id, call_id, call["name"], {}, custom, "in_progress"))]
        if custom:
            events += [self._event("response.custom_tool_call_input.delta", item_id=item_id, output_index=index, delta=item["input"]),
                       self._event("response.custom_tool_call_input.done", item_id=item_id, output_index=index, input=item["input"])]
        else:
            events += [self._event("response.function_call_arguments.delta", item_id=item_id, output_index=index, delta=item["arguments"]),
                       self._event("response.function_call_arguments.done", item_id=item_id, output_index=index,
                                   arguments=item["arguments"])]
        events.append(self._event("response.output_item.done", output_index=index, item=item))
        return events

    async def stream(self, fragments: AsyncIterator[dict]) -> AsyncIterator[str]:
        yield self._event("response.created", response=self.final())
        yield self._event("response.in_progress", response=self.final())
        reasoning_chars = 0
        try:
            async for fragment in fragments:
                if "done" in fragment:
                    done = fragment["done"]
                    reasoning = int(reasoning_chars / CHARS_PER_TOKEN)
                    self.usage = usage(done.get("input_tokens", 0), done.get("output_tokens", 0),
                                       min(reasoning, done.get("output_tokens", 0) or reasoning))
                    continue
                if "tool_call" in fragment:
                    for event in self._close() + self._tool_call(fragment["tool_call"]):
                        yield event
                    continue
                if "hosted_item" in fragment:              # A63-10: a code_interpreter run (responses_python.py)
                    for event in self._close() + fragment["hosted_item"].events(self):
                        yield event
                    continue
                kind = "reasoning" if "thinking" in fragment else "message"
                text = fragment.get("thinking") or fragment.get("text") or ""
                if kind == "reasoning":
                    reasoning_chars += len(text)
                if not self._open or self._open["kind"] != kind:
                    for event in self._close() + self._start(kind):
                        yield event
                yield self._delta(text)
        except Exception as exc:
            logger.warning("Responses-compatible stream failed: %s", exc)
            self._close()
            self.output = [item for item in self.output if item]
            self.status = "failed"
            failed = self.final()
            failed["error"] = {"code": "server_error", "message": f"{type(exc).__name__}: {exc}"}
            yield self._event("response.failed", response=failed)
            return
        for event in self._close():
            yield event
        self.output = [item for item in self.output if item]
        self.status = "completed"
        yield self._event("response.completed", response=self.final())


# ---------------------------------------------------------------------------
# CarlEgid agent
# ---------------------------------------------------------------------------

def plain_history(body: dict) -> list[dict]:
    history = []
    if body.get("instructions"):
        history.append({"role": "system", "content": str(body["instructions"])})
    for item in input_items(body):
        if (item.get("type") or ("message" if item.get("role") else "")) == "message":
            role = "system" if item.get("role") == "developer" else item.get("role")
            history.append({"role": role, "content": content_text(item.get("content"))})
    return history


async def run_agent(body: dict, request: Request, services: CompatApi, runner: ChatRunner,
                    run: responses_state.StatefulRun | None = None):
    history = plain_history(body)
    last = input_items(body)[-1]
    if not history or history[-1].get("role") != "user" or (last.get("type") or "message") != "message" or not history[-1]["content"]:
        raise HTTPException(status_code=400, detail=msg("The last message must be from the user"))
    effort = ((body.get("reasoning") or {}).get("effort") or "").lower()
    suggested = {"high": "deep", "minimal": "fast", "low": "fast"}.get(effort, "normal")
    turn = agent_turn(services, request, history, requested_effort(request, suggested))
    validate_turn(runner, turn)
    if run is not None:
        run.conversation_id = turn.conversation_id
    input_tokens = estimate_text_tokens(history[-1]["content"])

    async def fragments():
        written = 0
        async for piece in agent_text_events(services, runner, turn, observe=getattr(run, "observe", None)):
            written += len(piece)
            yield {"text": piece}
        yield {"done": {"input_tokens": input_tokens, "output_tokens": int(written / CHARS_PER_TOKEN)}}

    builder = ResponseBuilder(run.response_id if run else f"resp_{new_id()}", AGENT_MODEL_ID, body, None,
                              run.extra() if run else None)
    return await deliver(builder, fragments(), body, run)
