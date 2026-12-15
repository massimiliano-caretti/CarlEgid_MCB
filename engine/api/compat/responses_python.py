"""
The code_interpreter tool of /v1/responses (A63-10): a local model runs Python in a sandboxed session of the caller's
account (python_session_store.py), on only with integrations.openai_api.python_sessions. Off, or without the tool in
the request, nothing here runs and the request goes to the model exactly as before (the tool has no name, so
to_ollama_tools skips it as it skips every built-in tool of OpenAI).

    tools: [{"type": "code_interpreter", "container": <session id> | {"type": "auto"} | absent}]

  container   a session id of the caller (POST /v1/python_sessions; another account's, or an expired one: 404);
              "auto" or absent: the session of the latest code_interpreter_call in the input when it is still the
              caller's, else a new one made at the first run
  the model   is offered one function, "code_interpreter" {code}; each call it makes runs in the session's kernel and
              its result goes back to the model, at most MAX_RUNS runs per response; a call of a client's own tool
              ends the response as before (the client answers it)
  output      one item per run: {"type": "code_interpreter_call", "id", "status": completed | failed, "code",
              "container_id", "outputs": [{"type": "logs", "logs"}, {"type": "image", "url"}...], "files": [...]}:
              the logs are the kernel's words only (output, last value, error, a timeout said by the manager); "files"
              lists what the run wrote in the working folder, each downloadable at its "url"
  input       a code_interpreter_call item sent back (a stored conversation, or a client sending the full input) is
              replayed to the model as the call and its logs

The "carlegid" agent model has its own python_session and ignores this tool.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from fastapi import Request

from engine.api.compat import python_session_store as sessions
from engine.api.compat.common import function_tool, stream_local_model
from engine.api.compat.responses_store import Caller
from engine.core.ids import new_id
from engine.core.service_views import CompatApi

logger = logging.getLogger(__name__)

TOOL_TYPE = "code_interpreter"
ITEM_TYPE = "code_interpreter_call"
TOOL_NAME = "code_interpreter"
MAX_RUNS = 8
MAX_RESULT_CHARS = 20_000
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
DESCRIPTION = ("Runs Python code in a persistent sandboxed session: variables, imports and files stay for the next "
               "calls (lost after a timeout or a long pause). Returns the output, the last value and errors; files "
               "written in the working folder go back to the user, matplotlib figures are saved there. No network.")
PARAMETERS = {"type": "object", "required": ["code"],
              "properties": {"code": {"type": "string", "description": "Python code to run in the session"}}}


class PythonToolError(Exception):
    def __init__(self, status: int, message: str, code: str | None = None, param: str = "tools"):
        super().__init__(message)
        self.status, self.message, self.code, self.param = status, message, code, param


def requested_tool(body: dict) -> dict | None:
    return next((tool for tool in body.get("tools") or [] if isinstance(tool, dict) and tool.get("type") == TOOL_TYPE),
                None)


def prepare(request: Request, services: CompatApi, body: dict) -> "HostedPython | None":
    """The session behind the request's code_interpreter tool, None when the switch is off or the tool not asked."""
    tool = requested_tool(body)
    if tool is None or body.get("tool_choice") == "none" or not sessions.sessions_on(services):
        return None
    from engine.api.compat.gpu_admission import caller_access
    from engine.api.compat.responses_state import request_caller

    if any(isinstance(t, dict) and t.get("name") == TOOL_NAME for t in body.get("tools") or []):
        raise PythonToolError(400, f"a client tool may not be named {TOOL_NAME!r} together with the code_interpreter "
                                   "tool", code="tool_name_conflict")
    store, settings, caller = sessions.store_for(services), sessions.session_settings(services), request_caller(request)
    container = tool.get("container")
    record = None
    if isinstance(container, str):
        record = store.get(caller, container, settings)
        if record is None:
            raise PythonToolError(404, f"No such Python session: {container}", code="python_session_not_found")
    elif container is None or (isinstance(container, dict) and container.get("type") == "auto"):
        for item in reversed(_items(body)):
            if item.get("type") == ITEM_TYPE and isinstance(item.get("container_id"), str):
                record = store.get(caller, item["container_id"], settings)
                break
    else:
        raise PythonToolError(400, "code_interpreter container: a session id or {\"type\": \"auto\"}",
                              code="invalid_value")
    return HostedPython(services, store, caller, caller_access(request).user_id, record)


def _items(body: dict) -> list[dict]:
    raw = body.get("input")
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def replayed_body(body: dict) -> dict:
    """The request with every code_interpreter_call item of its input as the function call and output the model made
    and read (what to_ollama_messages turns into its messages)."""
    if not any(item.get("type") == ITEM_TYPE for item in _items(body)):
        return body
    replayed: list = []
    for item in body["input"]:
        if not isinstance(item, dict) or item.get("type") != ITEM_TYPE:
            replayed.append(item)
            continue
        call_id = str(item.get("id") or f"ci_{new_id()}")
        replayed.append({"type": "function_call", "call_id": call_id, "name": TOOL_NAME,
                         "arguments": json.dumps({"code": str(item.get("code") or "")}, ensure_ascii=False)})
        logs = "\n".join(str(out.get("logs") or "") for out in item.get("outputs") or []
                         if isinstance(out, dict) and out.get("type") == "logs")
        replayed.append({"type": "function_call_output", "call_id": call_id, "output": logs or "(no output)"})
    return {**body, "input": replayed}


# --------------------------------------------------------------------------- #
# One run as a response item
# --------------------------------------------------------------------------- #

def logs_of(reply: dict) -> str:
    """The kernel's reply as python_session shows it: notice, output, last value, error."""
    parts = [f"[{reply['notice']}]"] if reply.get("notice") else []
    if reply.get("stdout"):
        parts.append(str(reply["stdout"]).rstrip())
    if reply.get("result") is not None:
        parts.append(str(reply["result"]))
    if reply.get("error"):
        parts.append(str(reply["error"]).rstrip())
    return "\n".join(parts)


@dataclass
class HostedCall:
    """A code_interpreter_call item while it runs and once done: the fragment the ResponseBuilder turns into events."""
    item: dict
    done: bool = False
    index: int = -1

    def events(self, builder: Any) -> list[str]:
        event = builder._event
        if not self.done:
            self.index = len(builder.output)
            builder.output.append(self.item)
            where = {"output_index": self.index, "item_id": self.item["id"]}
            return [event("response.output_item.added", output_index=self.index, item=self.item),
                    event("response.code_interpreter_call.in_progress", **where),
                    event("response.code_interpreter_call_code.delta", **where, delta=self.item["code"]),
                    event("response.code_interpreter_call_code.done", **where, code=self.item["code"]),
                    event("response.code_interpreter_call.interpreting", **where)]
        builder.output[self.index] = self.item
        return [event("response.code_interpreter_call.completed", output_index=self.index, item_id=self.item["id"]),
                event("response.output_item.done", output_index=self.index, item=self.item)]


@dataclass
class HostedPython:
    services: CompatApi
    store: sessions.SessionStore
    caller: Caller
    user_id: str | None
    record: dict | None = None
    runs: int = field(default=0)

    def with_tool(self, tools: list[dict] | None) -> list[dict]:
        return [*(tools or []), function_tool(TOOL_NAME, DESCRIPTION, PARAMETERS)]

    async def run(self, code: str) -> tuple[dict, str]:
        """(the finished item, the text the model reads). A session that cannot start or run says so: no output is
        ever made up."""
        item_id = f"ci_{new_id()}"
        try:
            if self.record is None:
                self.record = self.store.create(self.caller, sessions.session_settings(self.services))
            reply, written = await sessions.run_code(self.services, self.store, self.record, code, self.user_id)
        except sessions.SessionError as exc:
            handle = self.record["id"] if self.record else None
            return self._item(item_id, code, handle, "failed", exc.message, []), f"The session did not run: {exc.message}"
        logs = logs_of(reply)
        files = [sessions.file_object(self.record, entry) for entry in written]
        item = self._item(item_id, code, self.record["id"], "completed" if reply.get("ok") else "failed", logs, files)
        text = logs or "(executed, no output)"
        if files:
            text += "\nFiles written: " + ", ".join(f"{f['filename']} ({f['bytes']} bytes)" for f in files)
        return item, text[:MAX_RESULT_CHARS]

    @staticmethod
    def _item(item_id: str, code: str, handle: str | None, status: str, logs: str, files: list[dict]) -> dict:
        outputs = [{"type": "logs", "logs": logs}] if logs else []
        outputs += [{"type": "image", "url": f["url"]} for f in files if f["filename"].lower().endswith(IMAGE_SUFFIXES)]
        return {"type": ITEM_TYPE, "id": item_id, "status": status, "code": code, "container_id": handle,
                "outputs": outputs, "files": files}

    async def fragments(self, model_name: str, messages: list[dict], tools: list[dict] | None, think: bool | None,
                        options: dict) -> AsyncIterator[dict]:
        """The model's fragments, with each code_interpreter call run here and given back to the model, until it
        answers without one (or calls a client's tool, or MAX_RUNS runs are made)."""
        messages, used = list(messages), {"input_tokens": 0, "output_tokens": 0, "done_reason": "stop"}
        offered, final = self.with_tool(tools), False
        while True:
            calls, client_call, text = [], False, []
            async for fragment in stream_local_model(self.services, model_name, messages, offered, think, options):
                if "done" in fragment:
                    used["input_tokens"] += fragment["done"].get("input_tokens", 0)
                    used["output_tokens"] += fragment["done"].get("output_tokens", 0)
                    used["done_reason"] = fragment["done"].get("done_reason", "stop")
                    continue
                call = fragment.get("tool_call")
                if call is not None and call.get("name") == TOOL_NAME:
                    calls.append(call)
                    continue
                client_call = client_call or call is not None
                if "text" in fragment:
                    text.append(fragment["text"])
                yield fragment
            if not calls or final:                      # the last answer, made without the tool: nothing more runs
                break
            asked, answers = [], []
            for call in calls:
                arguments = call.get("arguments") or {}
                code = str(arguments.get("code") or arguments.get("input") or "")
                if not code.strip():
                    result = "Not run: the code is empty."
                elif self.runs >= MAX_RUNS:
                    result = f"Not run: at most {MAX_RUNS} runs per response."
                else:
                    self.runs += 1
                    running = HostedCall(self._item(f"ci_{new_id()}", code, self.record and self.record["id"],
                                                    "in_progress", "", []))
                    yield {"hosted_item": running}
                    finished, result = await self.run(code)
                    running.item, running.done = {**finished, "id": running.item["id"]}, True
                    yield {"hosted_item": running}
                asked.append({"function": {"name": TOOL_NAME, "arguments": {"code": code}}})
                answers.append({"role": "tool", "content": result, "tool_name": TOOL_NAME})
            messages += [{"role": "assistant", "content": "".join(text), "tool_calls": asked}, *answers]
            if client_call:                             # the client answers its own tool: the response ends
                break
            if self.runs >= MAX_RUNS:
                offered, final = tools, True
        yield {"done": used}
