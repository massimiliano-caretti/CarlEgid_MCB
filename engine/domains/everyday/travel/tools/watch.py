"""The TravelWatchTool tool."""

from __future__ import annotations

from datetime import datetime

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish
from engine.domains.everyday.travel import prices
from engine.domains.everyday.travel.tool_schemas import (
    WATCH_ANNOTATIONS, WATCH_DESCRIPTION, WATCH_OPERATIONS,
    WATCH_PROPERTIES)

from engine.domains.everyday.travel.tools.common import _TravelTool, _store


class TravelWatchTool(_TravelTool):
    name = "travel_watch"
    description = WATCH_DESCRIPTION
    input_schema = {"type": "object", "properties": WATCH_PROPERTIES, "required": ["action"]}
    operation_key = "action"
    operations = WATCH_OPERATIONS
    annotations = WATCH_ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        return msg("Travel: price watch — {action}", action=str(arguments.get("action") or ""))

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        store = _store(context)
        if action == "list":
            watches = store.watches()
            if not watches:
                return finish(context, "No price watch yet.")
            return finish(context, "\n".join(_watch_line(w) for w in watches))
        if action == "add":
            watch = store.add_watch(str(a.get("label") or ""), str(a.get("url") or ""), str(a.get("target") or ""),
                                    str(a.get("currency") or ""))
            return finish(context, f"Price watch {watch['id']} added: {_watch_line(watch)}")
        watch_id = int(a.get("id") or 0)
        watch = next((w for w in store.watches() if int(w["id"]) == watch_id), None)
        if watch is None:
            raise ValueError(f"no active price watch {watch_id} (travel_watch list)")
        if action == "archive":
            store.update_watch(watch_id, archived=True)
            return finish(context, f"Price watch {watch_id} archived (kept, no longer listed).")
        if action == "record":
            currency = str(a.get("currency") or watch.get("currency") or "")
            check = prices.verify(context.conversation_id, {"url": watch["url"], "price": a.get("price"),
                                                            "currency": currency})
            if not check.get("confirmed"):
                return ToolResult.failure(f"price NOT recorded: {check['reason']}. Open {watch['url']} in the browser "
                                          "and read the price written there.")
            amount = prices.to_amount(str(a.get("price")))
            entry = {"time": datetime.now().isoformat(timespec="minutes"), "price": str(amount),
                     "currency": check.get("currency") or currency, "url": check.get("url")}
            watch = store.update_watch(watch_id, add_history=entry)
            return finish(context, _watch_report(watch))
        raise ValueError("unknown action: list, add, record, archive")


def _watch_line(watch: dict) -> str:
    last = (watch.get("history") or [{}])[-1]
    seen = f", last {last.get('price')} {last.get('currency')} on {last.get('time')}" if last else ""
    target = f", target {watch['target']} {watch.get('currency') or ''}".rstrip() if watch.get("target") else ""
    return f"[{watch['id']}] {watch['label']} — {watch['url']}{target}{seen}"


def _watch_report(watch: dict) -> str:
    history = watch.get("history") or []
    amounts = [prices.to_amount(h["price"]) for h in history]
    last, first = amounts[-1], amounts[0]
    lines = [f"Recorded {history[-1]['price']} {history[-1]['currency']} at {history[-1]['time']} (confirmed on the "
             f"page) for {watch['label']}.",
             f"History: {len(history)} price(s); lowest {min(amounts)}, highest {max(amounts)}; change since the "
             f"first {last - first:+} ({((last - first) / first * 100 if first else 0):+.1f}%)."]
    target = prices.to_amount(str(watch.get("target") or ""))
    if target is not None:
        lines.append(f"Target {target}: " + ("REACHED." if last <= target else f"not yet ({last - target} above)."))
    return "\n".join(lines)
