"""
The real connection check of a coding client (STR-3, 2026-12-09; like `strata connect <app> --check`): beside the
/v1/models question of client_configs.probe(), ONE short prompt and ONE tool call sent to this engine the way that
client sends them (the same URL, Authorization header, protocol and streaming), each one timed.

  client                         protocol                  what is sent
  continue, cline, opencode,     OpenAI Chat Completions   POST /v1/chat/completions, streamed; the tool call with a
  aider                                                    "tools" array of one function
  codex                          OpenAI Responses          POST /v1/responses, streamed: input items, a flat
                                                           function tool, max_output_tokens
  claude_code                    Anthropic Messages        POST /v1/messages, streamed: anthropic-version, a tool with
                                                           its input_schema
  zed, jetbrains                 ACP over stdio            nothing over HTTP: the step says how the editor starts
                                                           `carlegid acp`

Every step says ok, watch, bad or skipped with a code (the interface and the CLI put it in words), its latency in ms
(and the first streamed event's), and for the tool call whether it came back well formed: the tool's name, an id, and
arguments that parse as a JSON object with the "path" string the tool requires. With the "carlegid" agent the
client's own tools are never called back (the agent runs its own): the tool step says so without sending anything,
and the prompt is a turn of the agent, kept in the chat history like any client's (always the same chat: its first
message is the same). Small max_tokens; it runs a model, so it runs only on the owner's click (POST
/api/system/client-configs/check) or `carlegid connect <client> --check`.
"""

from __future__ import annotations

import json
import ssl
import time
from typing import Any, AsyncIterator

from engine.integrations.client_configs import AGENT_MODEL, NO_KEY, acp_command, authority_trust, engine_base_url, probe

PROTOCOLS = {"continue": "chat", "cline": "chat", "opencode": "chat", "aider": "chat", "codex": "responses",
             "claude_code": "messages", "zed": "acp", "jetbrains": "acp"}
PATHS = {"chat": "/v1/chat/completions", "responses": "/v1/responses", "messages": "/v1/messages"}
PROMPT = "Connection check from CarlEgid: reply with the single word OK."
TOOL_PROMPT = "Connection check from CarlEgid: call the read_file tool to read README.md. Do not answer with text."
TOOL_NAME = "read_file"
TOOL_DESCRIPTION = "Reads a text file of the project."
TOOL_SCHEMA = {"type": "object", "properties": {"path": {"type": "string", "description": "the file's path"}},
               "required": ["path"]}
PROMPT_MAX_TOKENS = 64
TOOL_MAX_TOKENS = 256
STEP_TIMEOUT_S = 180.0                            # a model that is not loaded yet loads first
ANTHROPIC_VERSION = "2023-06-01"
STATES = ("ok", "watch", "bad")                   # worst last; "skipped" never decides


# --------------------------------------------------------------------------- #
# The requests, as each client sends them
# --------------------------------------------------------------------------- #

def request_body(protocol: str, model: str, tool: bool) -> dict[str, Any]:
    text, limit = (TOOL_PROMPT, TOOL_MAX_TOKENS) if tool else (PROMPT, PROMPT_MAX_TOKENS)
    if protocol == "responses":
        body: dict[str, Any] = {"model": model, "stream": True, "store": False, "max_output_tokens": limit,
                                "input": [{"type": "message", "role": "user",
                                           "content": [{"type": "input_text", "text": text}]}]}
        if tool:
            body.update(tools=[{"type": "function", "name": TOOL_NAME, "description": TOOL_DESCRIPTION,
                                "parameters": TOOL_SCHEMA, "strict": False}],
                        tool_choice="auto", parallel_tool_calls=False)
        return body
    if protocol == "messages":
        body = {"model": model, "stream": True, "max_tokens": limit, "messages": [{"role": "user", "content": text}]}
        if tool:
            body["tools"] = [{"name": TOOL_NAME, "description": TOOL_DESCRIPTION, "input_schema": TOOL_SCHEMA}]
        return body
    body = {"model": model, "stream": True, "max_tokens": limit, "stream_options": {"include_usage": True},
            "messages": [{"role": "user", "content": text}]}
    if tool:
        body.update(tools=[{"type": "function", "function": {"name": TOOL_NAME, "description": TOOL_DESCRIPTION,
                                                             "parameters": TOOL_SCHEMA}}], tool_choice="auto")
    return body


def request_headers(protocol: str, key: str) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {key}", "Accept": "text/event-stream"}
    if protocol == "messages":
        headers["anthropic-version"] = ANTHROPIC_VERSION
    return headers


# --------------------------------------------------------------------------- #
# Reading the streamed answer
# --------------------------------------------------------------------------- #

async def sse_events(lines: AsyncIterator[str]) -> AsyncIterator[tuple[str, Any]]:
    """(event name, JSON data) of a server-sent event stream; "[DONE]" ends it."""
    name, data = "", []
    async for line in lines:
        if not line.strip():
            if data:
                text = "\n".join(data)
                if text.strip() == "[DONE]":
                    return
                try:
                    yield name, json.loads(text)
                except ValueError:
                    yield name, {"unparsed": text[:200]}
            name, data = "", []
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data and "\n".join(data).strip() != "[DONE]":
        try:
            yield name, json.loads("\n".join(data))
        except ValueError:
            pass


class Answer:
    """What came back: the text, the tool calls ({id, name, arguments as text}), why it stopped, an error."""

    def __init__(self):
        self.text = ""
        self.calls: dict[Any, dict[str, str]] = {}
        self.finish = ""
        self.error = ""

    def call(self, key: Any) -> dict[str, str]:
        return self.calls.setdefault(key, {"id": "", "name": "", "arguments": ""})

    def read(self, protocol: str, name: str, data: Any) -> None:
        if not isinstance(data, dict):
            return
        if data.get("error"):
            error = data["error"]
            self.error = str(error.get("message") if isinstance(error, dict) else error)[:300]
            return
        {"chat": self._chat, "responses": self._responses, "messages": self._messages}[protocol](name, data)

    def _chat(self, _name: str, data: dict) -> None:
        for choice in data.get("choices") or []:
            delta = choice.get("delta") or choice.get("message") or {}
            self.text += str(delta.get("content") or "")
            for position, part in enumerate(delta.get("tool_calls") or []):
                call = self.call(part.get("index", position))
                function = part.get("function") or {}
                call["id"] = call["id"] or str(part.get("id") or "")
                call["name"] = call["name"] or str(function.get("name") or "")
                arguments = function.get("arguments")
                call["arguments"] += arguments if isinstance(arguments, str) else json.dumps(arguments or {})
            self.finish = str(choice.get("finish_reason") or self.finish)

    def _responses(self, name: str, data: dict) -> None:
        kind = str(data.get("type") or name)
        if kind == "response.output_text.delta":
            self.text += str(data.get("delta") or "")
        elif kind == "response.output_item.done" and (data.get("item") or {}).get("type") == "function_call":
            item = data["item"]
            call = self.call(item.get("id") or item.get("call_id"))
            call.update(id=str(item.get("call_id") or item.get("id") or ""), name=str(item.get("name") or ""),
                        arguments=str(item.get("arguments") or ""))
        elif kind in ("response.completed", "response.incomplete", "response.failed"):
            response = data.get("response") or {}
            reason = (response.get("incomplete_details") or {}).get("reason")
            self.finish = str(reason or response.get("status") or kind.rsplit(".", 1)[-1])
            if kind == "response.failed":
                self.error = str((response.get("error") or {}).get("message") or "the response failed")[:300]

    def _messages(self, name: str, data: dict) -> None:
        kind = str(data.get("type") or name)
        if kind == "content_block_start" and (data.get("content_block") or {}).get("type") == "tool_use":
            block = data["content_block"]
            call = self.call(data.get("index"))
            call.update(id=str(block.get("id") or ""), name=str(block.get("name") or ""))
            if block.get("input"):
                call["arguments"] = json.dumps(block["input"])
        elif kind == "content_block_delta":
            delta = data.get("delta") or {}
            if delta.get("type") == "text_delta":
                self.text += str(delta.get("text") or "")
            elif delta.get("type") == "input_json_delta":
                call = self.call(data.get("index"))
                call["arguments"] = ("" if call["arguments"] == "{}" else call["arguments"]) + str(
                    delta.get("partial_json") or "")
        elif kind == "message_delta":
            self.finish = str((data.get("delta") or {}).get("stop_reason") or self.finish)


def well_formed(call: dict[str, str]) -> tuple[bool, str]:
    """(well formed, why not): the tool's own name, an id, arguments that are a JSON object with a "path" string."""
    if call.get("name") != TOOL_NAME:
        return False, f"the call names {call.get('name') or 'no tool'}, not {TOOL_NAME}"
    if not call.get("id"):
        return False, "the call has no id (the client cannot send the result back)"
    try:
        arguments = json.loads(call.get("arguments") or "{}")
    except ValueError:
        return False, "its arguments are not valid JSON"
    if not isinstance(arguments, dict) or not isinstance(arguments.get("path"), str) or not arguments["path"]:
        return False, "its arguments lack the required path"
    return True, ""


CUT = ("length", "max_tokens", "max_output_tokens", "incomplete")


# --------------------------------------------------------------------------- #
# The check
# --------------------------------------------------------------------------- #

async def _send(client, base: str, protocol: str, key: str, model: str, tool: bool) -> tuple[Answer, dict]:
    """One request, streamed and read to the end; the timing ({latency_ms, first_ms, status})."""
    started = time.monotonic()
    answer, timing = Answer(), {"status": 0, "first_ms": None}
    async with client.stream("POST", f"{base}{PATHS[protocol]}", json=request_body(protocol, model, tool),
                             headers=request_headers(protocol, key)) as response:
        timing["status"] = response.status_code
        if response.status_code != 200:
            text = (await response.aread()).decode(errors="replace")
            try:
                found = json.loads(text)
                detail = found.get("detail") or found.get("error") or text
                answer.error = str(detail.get("message") if isinstance(detail, dict) else detail)[:300]
            except ValueError:
                answer.error = text[:300] or f"HTTP {response.status_code}"
        elif "json" in response.headers.get("content-type", ""):     # a server that does not stream: one body
            timing["first_ms"] = int((time.monotonic() - started) * 1000)
            answer.read(protocol, "", json.loads(await response.aread()))
        else:
            async for name, data in sse_events(response.aiter_lines()):
                if timing["first_ms"] is None:
                    timing["first_ms"] = int((time.monotonic() - started) * 1000)
                answer.read(protocol, name, data)
    timing["latency_ms"] = int((time.monotonic() - started) * 1000)
    return answer, timing


def _step(step: str, state: str, code: str, **values: Any) -> dict[str, Any]:
    return {"step": step, "state": state, "code": code, "answered": False, "latency_ms": None, "detail": "",
            **values}


async def _prompt_step(client, base, protocol, key, model) -> dict[str, Any]:
    import httpx

    try:
        answer, timing = await _send(client, base, protocol, key, model, tool=False)
    except (httpx.HTTPError, ValueError) as exc:
        return _step("prompt", "bad", "unreachable", detail=f"{type(exc).__name__}: {exc}"[:300])
    common = {"latency_ms": timing["latency_ms"], "first_token_ms": timing["first_ms"], "status": timing["status"]}
    if answer.error or timing["status"] != 200:
        return _step("prompt", "bad", "error", detail=answer.error or f"HTTP {timing['status']}", **common)
    if not answer.text.strip():
        return _step("prompt", "watch", "empty", answered=True, finish=answer.finish, detail=answer.finish, **common)
    return _step("prompt", "ok", "answered", answered=True, text=answer.text.strip()[:200], finish=answer.finish,
                 **common)


async def _tool_step(client, base, protocol, key, model) -> dict[str, Any]:
    import httpx

    if model == AGENT_MODEL:
        return _step("tool", "watch", "agent")
    try:
        answer, timing = await _send(client, base, protocol, key, model, tool=True)
    except (httpx.HTTPError, ValueError) as exc:
        return _step("tool", "bad", "unreachable", detail=f"{type(exc).__name__}: {exc}"[:300])
    common = {"latency_ms": timing["latency_ms"], "first_token_ms": timing["first_ms"], "status": timing["status"],
              "well_formed": False}
    if answer.error or timing["status"] != 200:
        return _step("tool", "bad", "error", detail=answer.error or f"HTTP {timing['status']}", **common)
    calls = [call for call in answer.calls.values() if call["name"] or call["arguments"]]
    if not calls:
        cut = answer.finish in CUT
        return _step("tool", "watch", "cut" if cut else "no_call", answered=True, finish=answer.finish,
                     detail=answer.text.strip()[:200], **common)
    good, why = well_formed(calls[0])
    try:
        arguments = json.loads(calls[0]["arguments"] or "{}")
    except ValueError:
        arguments = calls[0]["arguments"][:200]
    return _step("tool", "ok" if good else "bad", "well_formed" if good else "malformed", answered=True,
                 **{**common, "well_formed": good}, tool=calls[0]["name"], arguments=arguments, detail=why,
                 finish=answer.finish)


def _models_step(found: dict[str, Any]) -> dict[str, Any]:
    timing = {"latency_ms": found.get("elapsed_ms"), "status": found.get("status", 0)}
    if found.get("ok"):
        return _step("models", "ok", "listed", answered=True, models=found.get("models"), **timing)
    status = int(found.get("status") or 0)
    code = "unreachable" if status == 0 else "key_refused" if status in (401, 403) else \
        "not_listed" if status == 200 else "error"
    return _step("models", "bad", code, answered=status == 200, detail=str(found.get("detail") or ""), **timing)


def verdict(steps: list[dict[str, Any]]) -> str:
    states = [step["state"] for step in steps if step["state"] in STATES]
    return max(states, key=STATES.index) if states else "watch"


async def check(settings, client_id: str, model: str = "", transport=None) -> dict[str, Any]:
    """Every step of the check of one client ({client, protocol, model, url, state, ok, steps}); ValueError for a
    client that is not one of PROTOCOLS."""

    from engine.integrations.openai_api_key import effective_api_key

    if client_id not in PROTOCOLS:
        raise ValueError(f"unknown client: {client_id}")
    protocol = PROTOCOLS[client_id]
    model = (model or "").strip() or AGENT_MODEL
    base = engine_base_url(settings)
    report: dict[str, Any] = {"client": client_id, "protocol": protocol, "model": model, "url": base}
    if protocol == "acp":
        launcher = acp_command()
        steps = [_step("launcher", "ok" if launcher["installed"] else "watch",
                       "found" if launcher["installed"] else "not_installed", answered=launcher["installed"],
                       detail=" ".join([launcher["command"], *launcher["args"]]))]
        return {**report, "steps": steps, "state": verdict(steps), "ok": verdict(steps) == "ok"}
    steps = [_models_step(await probe(settings, model, transport=transport))]
    if steps[0]["state"] == "bad":
        steps += [_step("prompt", "skipped", "skipped"), _step("tool", "skipped", "skipped")]
    else:
        key = effective_api_key(settings) or NO_KEY
        authority = authority_trust(settings).get("authority")
        verify = ssl.create_default_context(cafile=authority) if authority else False
        from engine.core.platform.http_client import LOCAL, make_client

        async with make_client(LOCAL, timeout=STEP_TIMEOUT_S, verify=verify, transport=transport) as client:
            steps.append(await _prompt_step(client, base, protocol, key, model))
            steps.append(await _tool_step(client, base, protocol, key, model))
    state = verdict(steps)
    return {**report, "steps": steps, "state": state, "ok": state == "ok"}


__all__ = ["PROTOCOLS", "Answer", "check", "request_body", "sse_events", "verdict", "well_formed"]
