"""The TravelPricesTool tool."""

from __future__ import annotations

from datetime import datetime

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish
from engine.domains.everyday.travel import prices
from engine.domains.everyday.travel.tool_schemas import (
    PRICES_ANNOTATIONS,
    PRICES_DESCRIPTION, PRICES_OPERATIONS, PRICES_PROPERTIES)

from engine.domains.everyday.travel.tools.common import _TravelTool


# --------------------------------------------------------------------------- #
# Prices and watches
# --------------------------------------------------------------------------- #

class TravelPricesTool(_TravelTool):
    name = "travel_prices"
    read_only = True
    description = PRICES_DESCRIPTION
    input_schema = {"type": "object", "properties": PRICES_PROPERTIES, "required": ["action"]}
    operation_key = "action"
    operations = PRICES_OPERATIONS
    annotations = PRICES_ANNOTATIONS

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        if action == "pages":
            pages = prices.PAGE_LOG.pages(context.conversation_id)
            if not pages:
                return finish(context, "No page was shown by the browser in this chat yet.")
            lines = []
            for page in pages[-15:]:
                shown = ", ".join(p.raw for p in page.prices[:12]) or "no price written"
                lines.append(f"- {page.seen_at:%Y-%m-%d %H:%M} {page.title or '(no title)'} — {page.url}\n  prices: "
                             f"{shown}")
            return finish(context, "\n".join(lines))
        if action == "compare":
            offers = list(a.get("offers") or [])
            if not offers:
                raise ValueError("give the offers to compare")
            result = prices.compare(context.conversation_id, offers)
            return finish(context, prices.describe_comparison(result)
                           + f"\nCompared at {datetime.now():%Y-%m-%d %H:%M}. Prices change: quote them with their "
                             "source and time.")
        raise ValueError("unknown action: pages, compare")
