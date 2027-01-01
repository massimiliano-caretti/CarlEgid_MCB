"""The TeachDueTool tool."""

from __future__ import annotations

from datetime import date

from engine.domains.humanities.teacher import courses, srs
from engine.domains.humanities.teacher import tool_schemas as schemas
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool, to_json

from engine.domains.humanities.teacher.tools.common import _store


# --------------------------------------------------------------------------- #
# Main loop: what is due today
# --------------------------------------------------------------------------- #

class TeachDueTool(DomainTool):
    name = "teach_due"
    group = "learning"
    read_only = True
    owner_only = True
    description = schemas.DUE_DESCRIPTION
    input_schema = schemas.DUE_SCHEMA
    annotations = schemas.DUE_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        store = _store(context)
        today = date.today()
        decks = []
        for key in store.names("decks"):
            deck = store.read("decks", f"{key}.json") or {}
            states = [srs.CardState.from_dict(c.get("state")) for c in deck.get("cards", [])]
            due = sum(1 for s in states if s.reviews and srs.is_due(s, today))
            new = sum(1 for s in states if not s.reviews)
            if due or new:
                decks.append({"deck": deck.get("name", key), "due": due, "new": new})
        reviews = []
        for key in store.names("courses"):
            course = store.read("courses", f"{key}.json") or {}
            if course.get("modules"):
                p = courses.progress(course, today)
                if p["reviews_due"] or p["next"]:
                    reviews.append({"course": course.get("title"), "next_lesson": p["next"],
                                    "reviews_due": len(p["reviews_due"])})
        if not decks and not reviews:
            return ToolResult("Nothing due today (no flashcards or course reviews).")
        return ToolResult(to_json({"flashcards": decks, "courses": reviews,
                                 "hint": "the teacher agent runs the review session (@teacher)"}))
