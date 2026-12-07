"""
Deep research tool: report with cited sources, saved in Markdown and Word.

UNS-14: the sites of the user (engine/agents/specialists/research_plan.py effective_rules) apply to every run; with
agent.research_review_plan on, a call of an interactive web turn stops at the plan card instead of running
(engine/agents/specialists/research_turn.py runs it once the user approves it). The schema never changes. The plan
and the site rules are imported at the first run, not at start.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import TYPE_CHECKING

from engine.agents.specialists.deep_research import DeepResearcher, depth_for
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.web.web import page_markdown, save_page_markdown
from engine.core.service_views import ModelAccess, SettingsView, ToolCatalogue, ToolTurn

if TYPE_CHECKING:
    from engine.tools.web.site_rules import SiteRules

logger = logging.getLogger(__name__)

REVIEW_CLIENTS = ("", "web")          # interfaces that draw the plan card (the web interface)


async def research_model(context: ToolContext) -> str:
    """The agent model when it is installed (never a missing one), else the turn's model."""
    services: ModelAccess = context.services
    if services.router and await services.models.get(services.router.agent_model) is not None:
        return services.router.agent_model
    return context.model_name


def make_researcher(context: ToolContext, model: str, depth: str, rules: SiteRules) -> DeepResearcher:
    services: ToolTurn = context.services

    def save_page(url: str, title: str, text: str):
        # Every page read is kept whole in the files of the chat (untrusted when read again with read_file)
        return save_page_markdown(services, context.conversation_id, url, page_markdown(url, title, text))

    return DeepResearcher(services.ollama, model, public_web_only=context.restricted, page_saver=save_page,
                          depth=depth, sites=rules)


async def run_research(context: ToolContext, question: str, depth: str, rules: SiteRules,
                       plan: dict | None = None) -> tuple[ToolResult, DeepResearcher, str]:
    """
    One research: (tool result, researcher, report). plan = a plan the user reviewed ({queries, edited, source}): its
    searches run as given. A trace file is written next to the report only with a plan or site rules.
    """
    services: ToolCatalogue = context.services
    researcher = make_researcher(context, await research_model(context), depth, rules)
    report, sources = await researcher.run(question, context.status, queries=(plan or {}).get("queries"))
    traced = plan is not None or not rules.empty
    if rules.dropped_count:
        logger.info("Deep research: %s results outside the sites dropped (%s)", rules.dropped_count,
                    ", ".join(sorted({item["reason"] for item in rules.dropped}))[:300])
    stem = re.sub(r"[^\w]+", "_", question.lower())[:50].strip("_") or "research"
    stem = f"research_{stem}_{datetime.now():%Y%m%d_%H%M}"
    trace = None
    if traced:
        from engine.agents.specialists import research_plan

        trace = research_plan.write_trace(
            context.workspace / "outputs" / f"{stem}.trace.json", question=question, depth=researcher.depth,
            plan=plan or {"source": "model", "edited": False}, searches=researcher.queries_run, rules=rules,
            sources=sources)
    dropped = (f"\n\n{rules.dropped_count} results outside the research's sites were dropped"
               + (f" (trace: {trace})" if trace else "") + ".") if rules.dropped_count else ""
    if not report:
        return ToolResult.failure("no useful source found: rephrase the question" + dropped), researcher, ""
    markdown_path = context.workspace / "outputs" / f"{stem}.md"
    markdown_path.write_text(report, encoding="utf-8")
    files = [markdown_path]
    document = await services.tools.get("create_document").run(
        {"markdown": report, "filename": stem, "formats": ["docx"], "title": question[:100]}, context,
    )
    files += document.files + ([trace] if trace else [])
    pages = ""
    if researcher.saved_pages:
        pages = ("\n\nFull text of the pages read (read them with read_file if you need details):\n"
                 + "\n".join(f"- {url} -> {path}" for url, path in researcher.saved_pages))
    result = ToolResult(
        f"Report completed with {len(sources)} sources. Files: {', '.join(str(f) for f in files)}{pages}{dropped}\n\n"
        f"{truncate(report, services.settings.agent.max_tool_output_chars)}",
        files=files,
    )
    return result, researcher, report + dropped


class DeepResearchTool(Tool):
    name = "deep_research"
    group = "web"
    description = (
        "DEEP RESEARCH: several searches, up to 12 sources (deep: 24), a structured report with numbered citations "
        "saved in outputs/. Takes minutes. For analyses across sources (comparisons, state of the art, market, "
        "history); a quick lookup: web_search."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "Complete and precise research question"},
            "depth": {"type": "string",
                      "description": "normal or deep (slower, more sources); others: by the turn's effort"},
        },
        "required": ["question"],
    }
    annotations = ToolAnnotations(idempotent_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        question = str(arguments.get("question", "")).strip()
        if not question:
            return ToolResult.failure("empty question")
        services: SettingsView = context.services
        settings = services.settings
        depth = depth_for(getattr(context, "effort", "normal"), arguments.get("depth"))
        from engine.agents.specialists import research_plan          # at the first run: nothing at start

        rules = research_plan.effective_rules(settings, getattr(context, "user_id", None))   # none: as before
        if (research_plan.review_enabled(settings) and getattr(context, "interactive", False)
                and getattr(context, "client", "") in REVIEW_CLIENTS and not getattr(context, "delegation_depth", 0)):
            return await self._plan_card(question, depth, rules, context)
        result, _, _ = await run_research(context, question, depth, rules)
        return result

    async def _plan_card(self, question: str, depth: str, rules: SiteRules, context: ToolContext) -> ToolResult:
        """agent.research_review_plan: the plan goes to the user first; the turn ends on the card."""
        from engine.agents.specialists import research_plan

        researcher = make_researcher(context, await research_model(context), depth, rules)
        queries = await researcher.plan(question)
        services: SettingsView = context.services
        card = research_plan.plan_card(question, queries, researcher.depth, rules, services.settings)
        return ToolResult(research_plan.plan_text(question, queries), cards=[card], end_turn=True,
                          end_text=f"🔎 {question}")
