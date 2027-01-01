"""
The SDK's part of the live smoke round: scenario 9 of scripts/release/smoke_live.py (`--scenario 9` alone). It drives
carlegid_sdk (integrations/python-client) against the running engine through the smoke script's own transport,
in a chat the smoke script created (named, in its ledger, deleted at the end like every other scenario's):

  1  the API version check (GET /api/version): the engine says a version of the major the SDK was written for;
  2  a two-turn session (CarlEgidClient with resume): both turns end without errors with an answer, in that chat,
     and the history agrees;
  3  a structured answer (ask_structured, one integer): a value following the schema (its correctness is a note);
  4  a custom tool (create_mcp_server, offered for that chat only): the turn ends cleanly; whether the model
     called it, and repeated its code word, are notes (the model's choice, like the cards of the other scenarios).

The engine not reachable (or gone mid-run) makes the scenario SKIP, never FAIL; smoke_live itself exits 2 before
any scenario when no engine answers. Permission requests are answered while the turn runs (the smoke transport
hands the events over at the end): the custom tool is allowed once, everything else denied.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
import warnings
from pathlib import Path
from typing import Any, Callable

SDK_FOLDER = Path(__file__).resolve().parents[2] / "integrations" / "python-client"
SECRET_TOOL = "smoke_secret"
SCHEMA = {"type": "object", "properties": {"answer": {"type": "integer"}}, "required": ["answer"]}


class SdkTransport:
    """carlegid_sdk's Transport (request / stream) over smoke_live's (call / stream, events at the end)."""

    def __init__(self, transport: Any, decide: Callable[[dict], str]):
        self.t, self.decide = transport, decide

    def request(self, method: str, path: str, body: Any = None) -> Any:
        from carlegid_client import CarlEgidError
        status, data = self.t.call(method, path, body)
        if status == 0 or status >= 400:
            detail = data.get("detail") if isinstance(data, dict) else data
            raise CarlEgidError(status, str(detail or ""))
        return data

    def stream(self, path: str, body: dict):
        from carlegid_client import CarlEgidError

        def answer(event: dict) -> None:
            if event.get("type") == "permission_request" and event.get("request_id"):
                self.t.call("POST", f"/api/permissions/{event['request_id']}", {"decision": self.decide(event)})

        status, events, detail = self.t.stream("POST", path, body, answer)
        if status != 200:
            raise CarlEgidError(status, detail)
        # Already answered: the SDK must not answer them again (a second answer is refused by the engine)
        yield from (event for event in events if event.get("type") != "permission_request")


def decide(event: dict) -> str:
    return "allow_once" if SECRET_TOOL in str(event.get("tool") or "") else "deny"


def _sdk():
    if str(SDK_FOLDER) not in sys.path:
        sys.path.insert(0, str(SDK_FOLDER))
    import carlegid_sdk
    return carlegid_sdk


def run(smoke: Any, r: Any) -> None:
    """Scenario 9 of smoke_live: `smoke` is its Smoke runner, `r` the ScenarioResult."""
    try:
        sdk = _sdk()
    except ImportError as exc:
        r.skip(f"carlegid_sdk not importable from {SDK_FOLDER}: {exc}")
        return
    from carlegid_client import CarlEgidError
    try:
        _checks(sdk, smoke, r)
    except CarlEgidError as exc:
        if exc.status != 0:
            raise
        r.skip(f"the engine is not reachable: {exc}")


def _checks(sdk: Any, smoke: Any, r: Any) -> None:
    from carlegid_sdk import compat

    transport = SdkTransport(smoke.t, decide)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", compat.CarlEgidCompatibilityWarning)
        version = compat.check(transport)
    mismatch = [str(w.message) for w in caught if issubclass(w.category, compat.CarlEgidCompatibilityWarning)]
    r.check(bool(version) and not mismatch, "API version", "; ".join(mismatch) or "no version")
    chat = smoke.new_chat(r)
    options = sdk.CarlEgidOptions(model=smoke.o.model, effort=smoke.o.effort, resume=chat, permission_fallback="deny",
                                  extra={"language": smoke.o.language, "think": False, "freeze_memory": True,
                                         "self_note": False})

    async def session() -> tuple[Any, Any, str | None]:
        async with sdk.CarlEgidClient(options.copy(), transport) as client:
            first = await client.ask("In one short sentence: what is the capital of France?")
            second = await client.ask("And the capital of Italy? One short sentence.")
            return first, second, client.conversation_id

    first, second, used = asyncio.run(session())
    for label, result in (("sdk turn 1", first), ("sdk turn 2", second)):
        r.check(isinstance(result, sdk.ResultMessage) and not result.is_error, f"{label}: no error",
                getattr(result, "error", "no result"))
        r.check(bool(getattr(result, "result", "").strip()), f"{label}: non-empty answer")
    r.check(used == chat, "sdk session: same chat", f"{used} != {chat}")
    smoke.history(r, chat, 2, "sdk session")

    try:
        structured = asyncio.run(sdk.ask_structured("What is 2 + 3? Answer with the number.", SCHEMA,
                                                    options.copy(), transport))
        r.check(isinstance(structured.value, dict) and isinstance(structured.value.get("answer"), int),
                "structured answer: follows the schema", repr(structured.value))
        if isinstance(structured.value, dict) and structured.value.get("answer") != 5:
            r.note(f"structured answer: {structured.value} (the model's arithmetic)")
    except sdk.StructuredOutputError as exc:
        r.check(False, "structured answer: follows the schema", "; ".join(exc.errors)[:300])

    code = f"carlegid-{uuid.uuid4().hex[:8]}"

    @sdk.tool(SECRET_TOOL, "Returns the smoke test's code word", {"type": "object", "properties": {}})
    def secret(args: dict) -> str:
        return code

    server = sdk.create_mcp_server("smoke", [secret])
    tool_options = options.copy(mcp_servers={"smoke": server}, allowed_tools=[f"mcp__smoke__{SECRET_TOOL}"])

    async def tool_turn() -> Any:
        async with sdk.CarlEgidClient(tool_options, transport) as client:
            return await client.ask(f"Call the tool {SECRET_TOOL} (it takes no arguments) and reply with exactly "
                                    "the code word it returns.")

    result = asyncio.run(tool_turn())
    r.check(isinstance(result, sdk.ResultMessage) and not result.is_error, "custom tool turn: no error",
            getattr(result, "error", "no result"))
    if not server.calls:
        r.note("custom tool: the model did not call it (offered for this chat only)")
    elif code not in (result.result or ""):
        r.note("custom tool: called, but its code word is not in the answer")
    else:
        r.note("custom tool: called, code word repeated")
