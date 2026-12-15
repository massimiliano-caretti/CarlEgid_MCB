"""
API context compaction of /v1/responses (A63-06), on only with integrations.openai_api.compaction (off by default).

  POST /v1/responses/compact  {"model", "input" (or "previous_response_id" with stored responses on), "tools"}
      runs the existing chat compactor ONCE (engine/memory/short_term_memory.py summarize_messages: the summary
      prompt keeps the user's goals, the decisions taken, important facts and files produced, and its text is checked
      against its source) and answers with one opaque item {"type": "compaction", "encrypted_content": ...}.
      Kept by rule, verbatim, outside the summary: every tool call that has no output yet (an unresolved check or a
      pending permission: the client still owes its result) and the last user message.
  POST /v1/responses with that item at the HEAD of "input"
      the item is verified, then replaced by one system message (the summary) and the kept items, before the new
      input. Refused with 400 and a code: compaction_invalid (tampered, unreadable, another format version),
      compaction_foreign (another account), compaction_model_mismatch, compaction_tools_mismatch,
      compaction_expired. An item anywhere else than the head is refused (compaction_position).

The item: "cec1." + base64url(JSON payload) + "." + base64url(HMAC-SHA256). The payload holds the format version,
a hash of the caller's account (owner_key of the caller access, as the stored responses), the model, a hash of the
tool list, the expiry, the summary and the kept items. It is integrity-protected, not encrypted: it carries only the
caller's own conversation. The key is data/v1_compaction.key (32 random bytes, 0600, made on first use); a client
can never pass its own text as a summary, since an item without the server's signature is refused.

Byte-stable prefix: the only trim point is the compaction item. The same item always expands to the same bytes (the
summary and the kept items are frozen in it), so every continuation from it sends the model the same prefix.

An ordinary request (no compaction item at the head), with the switch on or off, never reaches this module's
compactor and is unchanged byte for byte. With the switch off nothing here runs and the item is not recognised.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from engine.core.service_views import MemoryKnowledge, SettingsView

FORMAT = "cec1"
VERSION = 1
KEY_FILE = "v1_compaction.key"
LIFETIME_S = 7 * 24 * 3600
ITEM_TYPE = "compaction"
SUMMARY_HEADER = "Summary of the earlier conversation (compacted by the server):\n"


class CompactionError(Exception):
    def __init__(self, message: str, code: str, status: int = 400, param: str = "input"):
        super().__init__(message)
        self.status, self.message, self.param, self.code = status, message, param, code


def compaction_on(services: SettingsView) -> bool:
    raw = services.settings.integrations.get("openai_api", {}) or {}
    return raw.get("compaction") is True


def _key(services: SettingsView) -> bytes:
    path = Path(services.settings.paths.data_dir) / KEY_FILE
    try:
        key = path.read_bytes()
        if len(key) == 32:
            return key
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    temporary = path.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(key)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    return key


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def tools_hash(body: dict) -> str:
    return _hash(body.get("tools") or [])


def account_hash(account: str) -> str:
    return _hash(["account", account])


def seal(services: SettingsView, payload: dict) -> str:
    body = f"{FORMAT}.{_b64(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode())}"
    signature = hmac.new(_key(services), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64(signature)}"


def unseal(services: SettingsView, token: Any) -> dict:
    invalid = CompactionError("compaction item: not a valid item of this server", "compaction_invalid")
    if not isinstance(token, str) or token.count(".") != 2:
        raise invalid
    prefix, payload, signature = token.split(".")
    if prefix != FORMAT:
        raise invalid
    expected = hmac.new(_key(services), f"{prefix}.{payload}".encode("ascii"), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(expected, _unb64(signature)):
            raise invalid
        data = json.loads(_unb64(payload))
    except (ValueError, TypeError):
        raise invalid from None
    if not isinstance(data, dict) or data.get("v") != VERSION:
        raise invalid
    return data


def pending_calls(items: list[dict]) -> list[dict]:
    """Tool calls without an output yet (unresolved checks, pending permissions), in their order."""
    answered = {item.get("call_id") for item in items
                if item.get("type") in ("function_call_output", "custom_tool_call_output")}
    return [item for item in items if item.get("type") in ("function_call", "custom_tool_call")
            and item.get("call_id") not in answered]


async def compact(services: MemoryKnowledge, account: str, body: dict, items: list[dict]) -> dict:
    """Runs the compactor once on `items` and returns the sealed compaction item."""
    from engine.api.compat.responses import to_ollama_messages

    model = str(body.get("model") or "")
    if not model:
        raise CompactionError("model is required", "missing_required_parameter", param="model")
    if items and items[0].get("type") == ITEM_TYPE:        # compacting again: start from the earlier item's content
        items = expand(services, account, body, items)
    messages = to_ollama_messages({"input": items})
    if not messages:
        raise CompactionError("input: at least one item is required", "missing_required_parameter")
    summary = (await services.short_term_memory.summarize_messages(messages)).strip()
    if not summary:
        raise CompactionError("the compactor wrote no summary: nothing was compacted", "compaction_failed", 503)
    users = [item for item in items if item.get("role") == "user" or (item.get("type") == "message"
                                                                       and item.get("role") == "user")]
    kept = ([users[-1]] if users else []) + pending_calls(items)
    payload = {"v": VERSION, "account": account_hash(account), "model": model, "tools": tools_hash(body),
               "exp": int(time.time()) + LIFETIME_S, "summary": summary, "kept": kept}
    return {"type": ITEM_TYPE, "id": f"cmp_{secrets.token_urlsafe(18)}",
            "encrypted_content": seal(services, payload)}


def expand(services: SettingsView, account: str, body: dict, items: list[dict]) -> list[dict]:
    """The input with its head compaction item verified and replaced by the summary and the kept items."""
    if any(item.get("type") == ITEM_TYPE for item in items[1:]):
        raise CompactionError("compaction item: only at the head of input", "compaction_position")
    data = unseal(services, items[0].get("encrypted_content"))
    if data.get("account") != account_hash(account):
        raise CompactionError("compaction item: made for another account", "compaction_foreign")
    if data.get("model") != str(body.get("model") or ""):
        raise CompactionError("compaction item: made for another model", "compaction_model_mismatch", param="model")
    if data.get("tools") != tools_hash(body):
        raise CompactionError("compaction item: made for another tool list", "compaction_tools_mismatch",
                              param="tools")
    if not isinstance(data.get("exp"), int) or data["exp"] < time.time():
        raise CompactionError("compaction item: expired, compact the conversation again", "compaction_expired")
    head = {"type": "message", "role": "system", "content": SUMMARY_HEADER + str(data.get("summary") or "")}
    return [head, *[item for item in data.get("kept") or [] if isinstance(item, dict)], *items[1:]]


def has_item(body: dict) -> bool:
    raw = body.get("input")
    return isinstance(raw, list) and any(isinstance(item, dict) and item.get("type") == ITEM_TYPE for item in raw)
