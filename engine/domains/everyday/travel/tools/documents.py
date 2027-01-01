"""The TravelDocumentsTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish
from engine.domains.everyday.travel import documents
from engine.domains.everyday.travel.tool_schemas import (
    DOCUMENTS_ANNOTATIONS, DOCUMENTS_DESCRIPTION, DOCUMENTS_OPERATIONS, DOCUMENTS_PROPERTIES)

from engine.domains.everyday.travel.tools.common import _TravelTool, _date


# --------------------------------------------------------------------------- #
# Documents and packing
# --------------------------------------------------------------------------- #

class TravelDocumentsTool(_TravelTool):
    name = "travel_documents"
    read_only = True
    description = DOCUMENTS_DESCRIPTION
    input_schema = {"type": "object", "properties": DOCUMENTS_PROPERTIES, "required": ["action"]}
    operation_key = "action"
    operations = DOCUMENTS_OPERATIONS
    annotations = DOCUMENTS_ANNOTATIONS

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        if action == "sources":
            lines = ["Official pages (requirements change: read the page before answering, and link it):"]
            lines += [f"- {label}: {url}" for label, url in documents.OFFICIAL_SOURCES.values()]
            return finish(context, "\n".join(lines))
        if action == "passport":
            result = documents.passport_check(
                _date(a.get("expiry"), "expiry"), _date(a.get("entry"), "entry"),
                _date(a.get("departure") or a.get("entry"), "departure"), str(a.get("rule") or "schengen"),
                a.get("months"), str(a.get("anchor") or ""),
                _date(a.get("issued"), "issued") if a.get("issued") else None)
            state = {True: "OK", False: "NOT OK", None: "UNKNOWN (data missing)"}[result["ok"]]
            lines = [f"Passport check: {state}", f"Rule: {result['rule_text']}",
                     f"Must be valid until at least {result['valid_until_needed']}; it expires {result['expiry']} "
                     f"(margin {result['margin_days']} days)."]
            if result.get("issued_after_needed"):
                lines.append(f"Issued {result['issued']}; it must be issued after {result['issued_after_needed']}.")
            lines += [f"- {problem}" for problem in result["problems"]]
            lines.append("The rule must come from the destination's official page (travel_documents sources); "
                         "airlines may apply stricter checks.")
            return finish(context, "\n".join(lines))
        if action == "packing":
            result = documents.packing_list(
                int(a.get("days") or 0), a.get("min_temp_c"), a.get("max_temp_c"), int(a.get("rain_days") or 0),
                list(a.get("activities") or []), str(a.get("luggage") or "checked"), bool(a.get("laundry")),
                bool(a.get("abroad", True)), bool(a.get("flight", True)), bool(a.get("car_rental")),
                bool(a.get("eu_trip")))
            lines = ["Packing list (" + "; ".join(result["rules"]) + "):"]
            for group, items in result["groups"].items():
                lines.append(f"{group.capitalize()}:")
                lines += [f"- [ ] {item}" for item in items]
            return finish(context, "\n".join(lines))
        raise ValueError("unknown action: passport, sources, packing")
