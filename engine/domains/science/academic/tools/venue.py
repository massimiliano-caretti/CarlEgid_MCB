"""The AcademicVenueTool tool."""

from __future__ import annotations


from engine.domains.science.academic import venues
from engine.domains.framework import dependencies, online
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.science.academic.tools.common import _finish, _output, _services, _session, action_specs
from engine.domains.science.academic.tools import common as _common_module   # patched names: read at call time


# --------------------------------------------------------------------------- #
# Venues and deadlines
# --------------------------------------------------------------------------- #

class AcademicVenueTool(DomainTool):
    name = "academic_venue"
    group = "documents"
    description = (
        "Venue rules, submission checklists, deadlines and calls for papers. action 'rules': the template rules "
        "CarlEgid knows for a venue (document class, paper size, minimum figure dpi, required parts, forbidden "
        "options) and whether its class is installed in TeX; page / abstract limits and dates come from the call. "
        "'checklist': the submission checklist. 'deadlines': each deadline (date, time, zone) converted to UTC and to "
        "this computer's time, with the days left, and a NEW .ics calendar (alarms 7 days and 1 day before) in the "
        "outputs folder. 'cfp': calls for papers matching a query, read online from WikiCFP (only the query is "
        "sent; the dates are WikiCFP's: confirm them on the venue page). To check a paper against a venue use "
        "academic_latex_check action 'venue'."
    )
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["rules", "checklist", "deadlines", "cfp"], "description": "What to do"},
        "venue": {"type": "string", "enum": list(venues.VENUES), "default": "arxiv",
                  "description": "rules / checklist: the venue"},
        "name": {"type": "string", "default": "Submission",
                 "description": "deadlines: the event's name (calendar titles and file name)"},
        "items": {"type": "array", "description": "deadlines: the deadlines", "items": {
            "type": "object", "properties": {
                "label": {"type": "string", "default": "deadline", "description": "e.g. 'abstract', 'full paper'"},
                "date": {"type": "string", "format": "date", "description": "YYYY-MM-DD"},
                "time": {"type": "string", "default": "23:59", "description": "HH:MM (24 h)"},
                "zone": {"type": "string", "default": "AoE",
                         "description": "AoE, UTC, GMT, CET, CEST, PST, PDT, EST, EDT, BST, JST, KST, IST, AEST, or "
                                        "an offset such as UTC+2 / -05:30"}},
            "required": ["date"]}},
        "query": {"type": "string", "description": "cfp: topic or acronym (up to 120 characters)"}},
        "required": ["action"]}
    operation_key = "action"
    operations = action_specs(input_schema, {
        "rules": ("The venue's template rules and whether its class is installed", ("venue",), ()),
        "checklist": ("The submission checklist", ("venue",), ()),
        "deadlines": ("Deadlines converted to UTC / local time with an .ics calendar", ("name", "items"), ("items",)),
        "cfp": ("Calls for papers from WikiCFP (online)", ("query",), ("query",))})
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        try:
            if action in ("rules", "checklist"):
                rules = venues.venue(str(arguments.get("venue") or "arxiv"))
                if action == "checklist":
                    lines = [f"Submission checklist ({rules.label}):"] + [f"- [ ] {item}" for item in venues.CHECKLIST]
                    lines += [f"- [ ] {note}" for note in rules.notes]
                    return _finish(context, "\n".join(lines))
                installed = _common_module._class_installed(rules.document_class)
                lines = [f"{rules.label}: class {rules.document_class or 'any'}"
                         + {True: " (installed)", False: " (NOT installed)", None: ""}[installed],
                         f"paper size: {rules.paper or 'A4 or Letter'}; figures at {rules.min_dpi} dpi or more"
                         + ("; no Type 3 fonts" if rules.no_type3 else "")]
                lines += [f"- required ({severity}): {message}" for _, severity, message in rules.required]
                lines += [f"- forbidden class option: {o}" for o in rules.forbidden_options]
                lines += [f"- {note}" for note in rules.notes]
                if installed is False:
                    lines.append("Install (ask the user first): " + rules.install.get(dependencies.current_os(), ""))
                lines.append("Page and abstract limits, anonymity and dates come from the call: check it.")
                return _finish(context, "\n".join(lines))
            if action == "deadlines":
                return self._deadlines(arguments, context)
            if action == "cfp":
                return await self._cfp(arguments, context)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.failure("action: rules, checklist, deadlines or cfp")

    def _deadlines(self, arguments: dict, context: ToolContext) -> ToolResult:
        name = str(arguments.get("name") or "Submission")
        items = [i for i in (arguments.get("items") or []) if isinstance(i, dict)]
        if not items:
            return ToolResult.failure("give items [{label, date, time, zone}]")
        events, lines = [], [f"Deadlines of {name}:"]
        for item in items:
            label = str(item.get("label") or "deadline")
            converted = venues.deadline(str(item.get("date") or ""), str(item.get("time") or "23:59"),
                                        str(item.get("zone") or "AoE"))
            left = converted["days_left"]
            lines.append(f"- {label}: {item.get('date')} {item.get('time') or '23:59'} {converted['zone']} = "
                         f"{converted['utc']:%Y-%m-%d %H:%M} UTC = {converted['local']:%Y-%m-%d %H:%M} local; "
                         + (f"{left} days left" if left >= 0 else f"passed {-left} days ago"))
            events.append({"title": f"{name}: {label}", "utc": converted["utc"],
                           "description": f"{label} {item.get('date')} {item.get('time') or '23:59'} "
                                          f"{converted['zone']}"})
        out = _output(context, f"deadlines_{name}", ".ics", venues.ics(events))
        lines.append(f"Calendar file (two alarms each: 7 days and 1 day before): {out}. calendar_add_event can also "
                     "put them in CarlEgid's calendar.")
        return _finish(context, "\n".join(lines), [out])

    async def _cfp(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations.science_databases.client import ScienceDbError

        query = " ".join(str(arguments.get("query") or "").split())[:120]
        if not query:
            return ToolResult.failure("give a query (topic or acronym)")
        refusal = await online.ensure_online(context, _services()["wikicfp"], f"calls for papers: {query}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            fetched = await _session(context, self.name).get("wikicfp", venues.WIKICFP_SEARCH,
                                                             params={"q": query, "year": "t"})
        except ScienceDbError as exc:
            return ToolResult.failure(str(exc))
        calls = venues.parse_wikicfp(fetched.text)
        if not calls:
            return _finish(context, f"WikiCFP: no call found for {query!r} (or the page format changed): look at "
                                    "the venue's own page.")
        lines = [f"WikiCFP calls for {query!r} (dates as WikiCFP shows them: confirm them on the venue page):"]
        lines += [f"- {c['acronym']}: {c['name']} | when {c['when']} | where {c['where']} | deadline {c['deadline']} | "
                  f"{c['url']}" for c in calls[:20]]
        return _finish(context, "\n".join(lines))
